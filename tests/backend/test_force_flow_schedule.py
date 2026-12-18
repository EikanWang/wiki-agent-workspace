"""Team workflow missions in the scheduler (`studio/force_schedule.py` with `force_flow` and `force_stage`): the stage
plan is materialized (workflow) or planned once (hybrid) and then fixed, every completed attempt passes its stage gate
(output, evidence, approval), failures retry automatically within the stage's retries and then wait for the user, a
`REWORK:` line returns the work to its rework stage, attempts stay in the trace and the manager only plans and
summarizes. The manager is a stub: no workflow runs."""
import copy
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_flow
from backend.app.studio import force_schedule as fs


class StubManager:
    def __init__(self):
        self.prompts = []

    def prompt(self, m, phase):
        self.prompts.append(phase)
        return f"{phase} prompt"

    def apply(self, m, phase, output):
        if phase == "summary":
            m["result"] = output.strip()
            m["status"] = "completed"
            return
        body = json.loads(output)
        work = copy.deepcopy(m)
        if body.get("tasks"):
            fs.add_tasks(work, body["tasks"])
        for a in body.get("actions") or []:
            fs.action(work, a)
        m.clear()
        m.update(work)


@pytest.fixture
def mgr(monkeypatch):
    stub = StubManager()
    monkeypatch.setattr(fs, "_manager", lambda: stub)
    return stub


def stage(sid, pool="dev", deps=(), **kw):
    return {"id": sid, "title": f"Stage {sid}", "pool": pool, "dependsOn": list(deps), "criteria": f"{sid} done", **kw}


def snapshot(stages, mode="workflow", **force):
    f = {"id": "f", "name": "Force", "version": 1, "manager": "boss", "concurrency": 4, "budget": 100,
         "maxTasks": 10, "maxAttempts": 3, "review": False, "failFast": False,
         "pools": [{"id": "dev", "name": "Devs", "template": "coder", "min": 0, "max": 2, "concurrency": 2},
                   {"id": "qa", "name": "QA", "template": "tester", "min": 1, "max": 1, "concurrency": 1}],
         "orchestration": mode, "stages": stages}
    f.update(force)
    force_flow.validate(f, "force")
    templates = [{"id": i, "name": i, "role": f"r-{i}", "workflow": "w", "instructions": "", "workspace": "scratch"}
                 for i in ("boss", "coder", "tester")]
    return {"force": f, "templates": templates, "roleNames": {}}


def launch(stages, mode="workflow", tasks=None, **force):
    return fs.create("m1", "p", "Ship it", snapshot(stages, mode, **force), tasks)


def task(m, tid):
    return next(t for t in m["tasks"] if t["id"] == tid)


def latest(m, tid):
    return task(m, tid)["attempts"][-1]


def step(m, tid, status="completed", output="Done.", error=""):
    fs.finish(m, latest(m, tid)["id"], status, output, error)
    fs.advance(m)


def act(m, **body):
    fs.action(m, body)
    fs.advance(m)


def refused(m, code, **body):
    before = copy.deepcopy(m)
    with pytest.raises(ApiError) as e:
        fs.action(m, body)
    assert e.value.code == code
    assert m == before


# ====================================================================== plans
def test_workflow_launch_materializes_the_stages_without_a_manager_turn(mgr):
    m = launch([stage("spec"), stage("code", deps=["spec"]), stage("test", "qa", ["spec"]),
                stage("ship", deps=["code", "test"], worker="dev:2")])
    assert mgr.prompts == [] and m["manager"] == [] and not m["needsPlan"]
    assert [(t["id"], t["stage"], t["dependsOn"]) for t in m["tasks"]] == [
        ("spec", "spec", []), ("code", "code", ["spec"]), ("test", "test", ["spec"]), ("ship", "ship", ["code", "test"])]
    assert task(m, "ship")["worker"] == "dev:2"
    assert m["status"] == "running" and task(m, "spec")["status"] == "running"
    step(m, "spec")
    assert task(m, "code")["status"] == "running" and task(m, "test")["status"] == "running"  # roots of the rest
    assert task(m, "ship")["status"] == "blocked"


def test_workflow_accepts_only_its_exact_plan():
    stages = [stage("a"), stage("b", deps=["a"])]
    same = [{**force_flow.plan(snapshot(stages)["force"])[0]}, {"id": "b", "title": "Stage b", "pool": "dev",
                                                                 "dependsOn": ["a"], "criteria": "b done"}]
    m = launch(stages, tasks=same)
    assert [t["stage"] for t in m["tasks"]] == ["a", "b"]
    with pytest.raises(ApiError) as e:
        launch(stages, tasks=[{**same[0], "title": "Something else"}, same[1]])
    assert e.value.code == "plan_override"
    with pytest.raises(ApiError) as e:
        launch(stages, tasks=[same[0]])
    assert e.value.code == "plan_override"


def test_the_stage_plan_is_fixed_after_launch(mgr):
    m = launch([stage("a"), stage("b", deps=["a"])])
    refused(m, "structured_mission", action="add", tasks=[{"id": "x", "title": "x", "pool": "dev", "stage": "a"}])
    refused(m, "structured_mission", action="cancelTask", task="b")
    refused(m, "structured_mission", action="message", note="skip b")
    refused(m, "structured_mission", action="replan")
    with pytest.raises(ApiError) as e:
        fs.add_tasks(m, [{"id": "x", "title": "x", "pool": "dev", "stage": "a"}])
    assert e.value.code == "structured_mission"


def test_hybrid_launch_is_planned_once_by_the_manager(mgr):
    stages = [stage("build"), stage("check", "qa", ["build"])]
    m = launch(stages, mode="hybrid")
    assert m["status"] == "planning" and mgr.prompts == ["plan"]
    plan = {"tasks": [{"id": "ui", "title": "UI", "stage": "build"}, {"id": "api", "title": "API", "stage": "build"},
                      {"id": "qa1", "title": "Check", "stage": "check", "pool": "qa"}]}
    fs.finish(m, m["manager"][-1]["id"], "completed", json.dumps(plan))
    fs.advance(m)
    assert task(m, "qa1")["dependsOn"] == ["ui", "api"] and task(m, "ui")["stage"] == "build"
    assert task(m, "ui")["status"] == "running" and task(m, "api")["status"] == "running"
    refused(m, "structured_mission", action="add", tasks=[{"id": "z", "title": "z", "stage": "build"}])
    refused(m, "structured_mission", action="replan")


def test_hybrid_messages_wait_for_no_plan_in_progress(mgr):
    m = launch([stage("build"), stage("check", "qa", ["build"])], mode="hybrid")
    refused(m, "planning_in_progress", action="message", note="use two tasks")
    refused(m, "planning_in_progress", action="replan")
    act(m, action="pause")
    fs.finish(m, m["manager"][-1]["id"], "completed", "not a plan")
    fs.advance(m)
    refused(m, "planning_in_progress", action="replan", note="again")  # its reply waits, unapplied
    act(m, action="resume")
    assert m["halted"] == "plan" and m["status"] == "attention"
    act(m, action="message", note="one task per stage")
    assert m["notes"][-1] == "one task per stage" and m["manager"][-1]["status"] == "running"
    assert mgr.prompts == ["plan", "plan"] and not m["needsUpdate"]


def test_hybrid_rejects_an_incomplete_manager_plan_and_takes_a_hand_made_one(mgr):
    m = launch([stage("build"), stage("check", "qa", ["build"])], mode="hybrid")
    fs.finish(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": [{"id": "ui", "title": "UI",
                                                                              "stage": "build"}]}))
    fs.advance(m)
    assert m["tasks"] == [] and m["status"] == "attention" and m["halted"] == "plan"
    act(m, action="add", tasks=[{"id": "ui", "title": "UI", "stage": "build"},
                                {"id": "qa1", "title": "Check", "stage": "check"}])
    assert task(m, "qa1")["dependsOn"] == ["ui"] and m["status"] == "running"


# ====================================================================== gates
def test_evidence_gate_retries_automatically_then_waits_for_the_user(mgr):
    m = launch([stage("a", evidence="test log", retries=1)])
    step(m, "a", output="Implemented it.")
    first, second = task(m, "a")["attempts"]
    assert first["status"] == "failed" and first["gate"]["status"] == "failed" and first["autoRetry"]
    assert first["output"] == "Implemented it." and "Evidence" in first["error"]
    assert second["status"] == "running" and task(m, "a")["status"] == "running"
    step(m, "a", output="Still nothing.\nEvidence:   ")
    assert task(m, "a")["status"] == "failed" and len(task(m, "a")["attempts"]) == 2
    assert m["status"] == "attention" and not m["needsUpdate"] and m["manager"] == []
    refused(m, "bad_state", action="accept", task="a")
    act(m, action="retry", task="a")
    step(m, "a", output="Done.\n- **Evidence:** 12 tests pass")
    assert task(m, "a")["status"] == "accepted"
    assert latest(m, "a")["gate"] == {"status": "passed", "evidence": "12 tests pass"}
    assert len(task(m, "a")["attempts"]) == 3 and m["status"] == "summarizing"


@pytest.mark.parametrize("line", ["Evidence: \r\n", "Evidence:\r", "Evidence:\u00a0\u2003\r\n", "**Evidence:** \r\n",
                                  "Evidence: \u200b\ufeff\n", "- Evidence: ** **\r\n", "Evidence: __\r\n",
                                  "Evidence:\u2028", "> Evidence: old report\r\n", "  >Evidence: old report\n",
                                  "```\nEvidence: old report\n```\n", "~~~text\r\nEvidence: old\r\n~~~\r\n"])
def test_whitespace_only_evidence_never_passes(line):
    m = launch([stage("a", evidence="test log")])
    step(m, "a", output="Done.\r\n" + line + "More text.\r\n")
    assert task(m, "a")["status"] == "failed" and latest(m, "a")["gate"]["status"] == "failed"


def test_crlf_evidence_and_rework_lines_are_read_without_the_line_end():
    m = launch([stage("a", evidence="test log")])
    step(m, "a", output="Done.\r\nEvidence: 3 tests pass\r\n")
    assert latest(m, "a")["gate"] == {"status": "passed", "evidence": "3 tests pass"}
    m = launch(chain())
    step(m, "draft")
    step(m, "edit")
    step(m, "review", output="Bad.\r\nREWORK: the intro\r\n")
    assert task(m, "review")["attempts"][0]["gate"]["reason"] == "the intro"
    m = launch([stage("a", retries=0)])
    step(m, "a", output="REWORK:\u00a0\r\n")  # no reason: not a rework request
    assert task(m, "a")["status"] == "accepted"


def test_the_gate_reads_the_full_result_before_it_is_clipped():
    m = launch(chain())
    step(m, "draft")
    step(m, "edit")
    step(m, "review", output="x" * (fs.OUTPUT_LIMIT + 1) + "\nREWORK: redo\n")
    gate = task(m, "review")["attempts"][0]
    assert gate["gate"]["status"] == "rework" and len(gate["output"]) <= fs.OUTPUT_LIMIT
    assert task(m, "draft")["status"] == "running"
    m = launch([stage("a", evidence="log")])
    step(m, "a", output="y" * fs.OUTPUT_LIMIT + "\nEvidence: the log\n")
    assert task(m, "a")["status"] == "accepted" and latest(m, "a")["gate"]["evidence"] == "the log"


def test_quoted_or_fenced_rework_lines_are_not_requests():
    m = launch(chain())
    step(m, "draft")
    step(m, "edit")
    step(m, "review", output="> REWORK: an old note\n```\nREWORK: example\n```\nAll good.")
    assert task(m, "review")["status"] == "accepted"


def test_inline_backtick_spans_do_not_open_a_fence():
    m = launch(chain())
    step(m, "draft")
    step(m, "edit")
    step(m, "review", output="Ran ```make test``` here.\nREWORK: the tests fail\n")
    assert task(m, "review")["attempts"][0]["gate"]["status"] == "rework"


@pytest.mark.parametrize("example", [
    "````md\n```\nEvidence: copied from an old report\n```\n````\n",  # a shorter run does not close a longer fence
    "~~~~\n~~~\nEvidence: copied\n~~~~\n",
    "```\n~~~\nEvidence: copied\n```\n",  # the other character does not close it
    "   ```\nEvidence: copied\n   ```\n",  # indented up to three spaces is still a fence
])
def test_evidence_inside_a_fenced_example_does_not_count(example):
    m = launch([stage("a", evidence="log")])
    step(m, "a", output="Done.\n" + example + "That is all.")
    assert task(m, "a")["status"] == "failed"


def test_a_fence_closes_on_a_long_enough_run_of_its_character():
    m = launch([stage("a", evidence="log")])
    step(m, "a", output="````\n```\nEvidence: old\n`````\nEvidence: 5 tests pass\n")
    assert latest(m, "a")["gate"] == {"status": "passed", "evidence": "5 tests pass"}
    m = launch([stage("a", evidence="log")])
    step(m, "a", output="    ```\nEvidence: real\n")  # four spaces: indented code, not a fence opening
    assert task(m, "a")["status"] == "accepted"


def test_an_output_stage_fails_an_empty_result():
    m = launch([stage("a", output="the report")])
    step(m, "a", output="   \n")
    assert task(m, "a")["status"] == "failed" and "result" in latest(m, "a")["error"]


def test_evidence_does_not_override_a_failed_report(mgr):
    m = launch([stage("a", evidence="Test log"), stage("b", deps=["a"])])
    step(m, "a", output="Task verdict: FAIL\nEvidence: see test.log")
    assert latest(m, "a")["gate"]["evidence"] == "see test.log"
    assert latest(m, "a")["reviewRequired"] and task(m, "a")["status"] == "submitted"
    assert task(m, "b")["status"] == "blocked" and not task(m, "b")["attempts"]


def test_approval_forces_review_and_the_manager_cannot_accept(mgr):
    m = launch([stage("a", approval=True), stage("b", deps=["a"])])
    step(m, "a")
    assert task(m, "a")["status"] == "submitted" and m["status"] == "attention"
    assert task(m, "b")["status"] == "blocked" and m["manager"] == []
    act(m, action="accept", task="a")
    assert task(m, "b")["status"] == "running"
    step(m, "b")
    assert task(m, "b")["status"] == "accepted"  # review is off and b needs no approval


def test_fail_fast_ends_the_mission_only_after_the_retries():
    m = launch([stage("a", retries=1), stage("b")], failFast=True)
    step(m, "a", "failed", "", "boom")
    assert m["status"] == "running" and task(m, "a")["status"] == "running"
    step(m, "a", "failed", "", "boom again")
    assert m["status"] == "failed" and task(m, "b")["status"] == "cancelled"


def test_cancelled_runs_wait_for_the_user_without_retries():
    m = launch([stage("a", retries=2)])
    step(m, "a", "cancelled")
    assert task(m, "a")["status"] == "failed" and len(task(m, "a")["attempts"]) == 1 and m["status"] == "attention"


# ====================================================================== rework
def chain(**gate):
    return [stage("draft"), stage("edit", deps=["draft"]), stage("review", "qa", ["edit"], rework="draft", **gate),
            stage("publish", deps=["review"])]


def test_rework_returns_the_work_and_runs_the_segment_again(mgr):
    m = launch(chain())
    step(m, "draft", output="v1")
    step(m, "edit", output="v1 edited")
    step(m, "review", output="Not good.\nREWORK: the intro is wrong\n")
    gate = latest(m, "review")
    assert gate["status"] == "completed"
    assert gate["gate"] == {"status": "rework", "reason": "the intro is wrong", "stage": "draft",
                            "tasks": ["draft", "edit", "review"]}
    assert task(m, "draft")["status"] == "running" and len(task(m, "draft")["attempts"]) == 2
    assert task(m, "draft")["attempts"][0]["reworkedBy"] == gate["id"]
    assert "the intro is wrong" in latest(m, "draft")["feedback"]
    assert task(m, "edit")["status"] == "blocked" and task(m, "edit")["attempts"][0]["reworkedBy"] == gate["id"]
    assert task(m, "publish")["status"] == "blocked" and not task(m, "publish")["attempts"]
    step(m, "draft", output="v2")
    step(m, "edit", output="v2 edited")
    step(m, "review", output="Fine now.")
    step(m, "publish")
    assert [len(task(m, t)["attempts"]) for t in ("draft", "edit", "review", "publish")] == [2, 2, 2, 1]
    assert m["status"] == "summarizing" and any("returned the work" in e["message"] for e in m["events"])


def test_rework_beyond_the_attempts_waits_for_the_user():
    m = launch(chain(), maxAttempts=2)
    for _ in range(2):
        step(m, "draft")
        step(m, "edit")
        step(m, "review", output="REWORK: again")
    assert task(m, "review")["status"] == "failed" and latest(m, "review")["gate"]["status"] == "failed"
    assert "attempts" in latest(m, "review")["error"] and m["status"] == "attention"
    assert task(m, "draft")["status"] == "accepted"
    with pytest.raises(ApiError) as e:
        fs.action(m, {"action": "retry", "task": "review"})
    assert e.value.code == "attempts_exhausted" and "add a new task" not in e.value.message


def test_rework_without_a_rework_stage_fails_without_retries():
    m = launch([stage("a", retries=2)])
    step(m, "a", output="REWORK: cannot do it")
    assert task(m, "a")["status"] == "failed" and len(task(m, "a")["attempts"]) == 1
    assert "rework" in latest(m, "a")["error"].lower()


def test_hybrid_rework_runs_the_single_tasks_of_the_segment(mgr):
    stages = [stage("draft"), stage("review", "qa", ["draft"], rework="draft")]
    plan = [{"id": "d", "title": "Draft", "stage": "draft"}, {"id": "r", "title": "Review", "stage": "review"}]
    m = launch(stages, mode="hybrid", tasks=plan)
    step(m, "d")
    step(m, "r", output="REWORK: too short")
    assert task(m, "d")["status"] == "running" and task(m, "r")["status"] == "blocked"


# ====================================================================== user decisions
def test_retry_keeps_the_pinned_worker_and_the_stage_pool():
    m = launch([stage("a", worker="dev:2"), stage("b")])
    step(m, "a", "failed", "", "boom")
    step(m, "b", "failed", "", "boom")
    refused(m, "pinned_worker", action="retry", task="a", worker="dev:1")
    refused(m, "pinned_worker", action="retry", task="a", worker="")
    refused(m, "stage_pool", action="retry", task="b", worker="qa:1")
    act(m, action="retry", task="a", worker="dev:2")
    act(m, action="retry", task="b", worker="dev:2")
    assert latest(m, "a")["worker"] == "dev:2" and task(m, "b")["worker"] == "dev:2"
    assert task(m, "b")["status"] == "ready" and len(task(m, "b")["attempts"]) == 1  # dev:2 is busy with a


def test_revise_is_refused_once_a_successor_started():
    m = launch([stage("a"), stage("b", deps=["a"])])
    step(m, "a")
    refused(m, "bad_state", action="revise", task="a", note="change it")
    step(m, "b", "failed", "", "boom")
    refused(m, "bad_state", action="revise", task="a", note="change it")


def test_summary_only_when_every_stage_is_accepted(mgr):
    m = launch([stage("a"), stage("b")])
    step(m, "a")
    step(m, "b", "failed", "", "boom")
    with pytest.raises(ApiError) as e:
        fs.action(m, {"action": "summarize"})
    assert "accepted" in e.value.message
    act(m, action="retry", task="b")
    step(m, "b")
    assert m["status"] == "summarizing" and mgr.prompts == ["summary"]
    fs.finish(m, m["manager"][-1]["id"], "completed", "All done.")
    fs.advance(m)
    assert m["status"] == "completed" and m["result"] == "All done."


def test_pause_holds_automatic_retries_until_resume():
    m = launch([stage("a", retries=1)])
    act(m, action="pause")
    step(m, "a", "failed", "", "boom")
    assert task(m, "a")["status"] == "ready" and len(task(m, "a")["attempts"]) == 1
    act(m, action="resume")
    assert task(m, "a")["status"] == "running" and len(task(m, "a")["attempts"]) == 2


def test_manager_forces_are_unchanged(mgr):
    m = fs.create("m1", "p", "Ship it", snapshot([], mode="manager"),
                  [{"id": "a", "title": "A", "pool": "dev", "stage": "x"}])
    assert "stage" not in task(m, "a") and not fs.structured(m)
    step(m, "a", "failed", "", "boom")
    assert mgr.prompts == ["update"]
    act(m, action="add", tasks=[{"id": "b", "title": "B", "pool": "dev"}])
    assert task(m, "b")["status"] in ("ready", "running")
    act(m, action="cancelTask", task="b")
    assert task(m, "b")["status"] == "cancelled"
