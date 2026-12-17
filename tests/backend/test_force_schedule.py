"""Task force scheduler (`studio/force_schedule.py`): task graph validation, pooled staffing within the pool and force
concurrency, failure isolation with an immediate manager update, review and revisions, fail fast, stale events,
pause / resume / cancel, manager replies applied atomically (a bad one held for the user), bounded manager turns and
the final summary. The manager is a stub unless a test says otherwise: no workflow runs."""
import copy
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_schedule as fs
from backend.app.studio import service


class StubManager:
    def __init__(self):
        self.prompts = []

    def prompt(self, m, phase):
        self.prompts.append(phase)
        return f"{phase} prompt"

    def apply(self, m, phase, output):
        if phase == "summary":
            if not output.strip():
                raise service.bad("the summary is empty")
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


def snapshot(**force):
    f = {"id": "f", "name": "Force", "version": 1, "manager": "boss", "concurrency": 4, "budget": 100,
         "maxTasks": 10, "maxAttempts": 3, "review": False, "failFast": False,
         "pools": [{"id": "dev", "name": "Devs", "template": "coder", "min": 0, "max": 2, "concurrency": 2,
                    "overrides": {"2": "senior"}},
                   {"id": "qa", "name": "QA", "template": "tester", "min": 1, "max": 1, "concurrency": 1,
                    "reportsTo": "dev"}]}
    f.update(force)
    templates = [{"id": i, "name": i, "role": f"r-{i}", "workflow": "w", "instructions": "", "workspace": "scratch"}
                 for i in ("boss", "coder", "senior", "tester")]
    return {"force": f, "templates": templates, "roleNames": {}}


def spec(tid, pool="dev", deps=(), **kw):
    return {"id": tid, "title": f"Do {tid}", "pool": pool, "dependsOn": list(deps), "criteria": "done", **kw}


def task(m, tid):
    return next(t for t in m["tasks"] if t["id"] == tid)


def latest(m, tid):
    return task(m, tid)["attempts"][-1]


def step(m, aid, status, output="", error=""):
    fs.finish(m, aid, status, output, error)
    fs.advance(m)


def act(m, **body):
    fs.action(m, body)
    fs.advance(m)


def running(m):
    out = [a for t in m["tasks"] for a in t["attempts"][-1:] if a["status"] in fs.ACTIVE]
    return sorted(a["worker"] for a in out)


def launch(tasks, **force):
    return fs.create("mid", "proj", "Ship it", snapshot(**force), tasks)


# ====================================================================== task graph validation
@pytest.mark.parametrize("tasks, words", [
    ([spec("a b")], "letters"),
    ([spec("a"), spec("a")], "used twice"),
    ([spec("a", pool="ops")], "not a pool"),
    ([spec("a", deps=["zzz"])], "unknown task"),
    ([spec("a", deps=["a"])], "itself"),
    ([spec("a", deps=["b"]), spec("b", deps=["a"])], "cycle"),
    ([spec("a", worker="dev:3")], "not a worker"),
    ([spec("a", worker="qa:1")], "not in pool"),
    ([dict(spec("a"), title="  ")], "title"),
    ([spec(f"t{i}") for i in range(11)], "at most 10"),
    (["nope"], "task object"),
])
def test_invalid_task_graph_is_refused(mgr, tasks, words):
    with pytest.raises(ApiError) as e:
        launch(tasks)
    assert e.value.status == 400 and words in e.value.message


def test_add_validates_against_existing_tasks_and_keeps_mission_on_error(mgr):
    m = launch([spec("a")])
    before = copy.deepcopy(m)
    with pytest.raises(ApiError):
        fs.action(m, {"action": "add", "tasks": [spec("b", deps=["a"]), spec("a")]})
    assert m == before
    act(m, action="cancelTask", task="a")
    with pytest.raises(ApiError, match="cancelled task"):
        fs.action(m, {"action": "add", "tasks": [spec("b", deps=["a"])]})


# ====================================================================== planning and staffing
def test_manager_plans_then_workers_are_staffed_by_pool_and_dependency(mgr):
    m = launch(None)
    assert m["status"] == "planning" and len(m["manager"]) == 1
    plan = m["manager"][0]
    assert plan["phase"] == "plan" and plan["prompt"] == "plan prompt" and plan["worker"] == "manager"
    assert plan["template"] == "boss" and "run" not in plan
    fs.advance(m)
    fs.advance(m)
    assert len(m["manager"]) == 1  # idempotent
    reply = {"tasks": [spec("a"), spec("b"), spec("c"), spec("t", "qa", deps=["a", "b"])]}
    step(m, plan["id"], "completed", json.dumps(reply))
    assert m["status"] == "running" and "needsPlan" in m and not m["needsPlan"]
    assert running(m) == ["dev:1", "dev:2"]  # pool concurrency 2, c waits for a slot
    assert task(m, "c")["status"] == "ready" and task(m, "t")["status"] == "blocked"
    assert latest(m, "a")["template"] == "coder" and latest(m, "b")["template"] == "senior"  # slot override
    step(m, latest(m, "a")["id"], "completed", "A done")
    assert task(m, "a")["status"] == "accepted" and latest(m, "c")["worker"] == "dev:1"
    step(m, latest(m, "b")["id"], "completed", "B done")
    assert latest(m, "t")["worker"] == "qa:1" and latest(m, "t")["template"] == "tester"
    ids = [a["id"] for t in m["tasks"] for a in t["attempts"]] + [a["id"] for a in m["manager"]]
    assert len(set(ids)) == len(ids) and all(len(i) <= 40 for i in ids)
    json.dumps(m)


def test_force_concurrency_and_pinned_worker(mgr):
    m = launch([spec("a", worker="dev:2"), spec("b", worker="dev:2"), spec("c", "qa")], concurrency=1)
    assert running(m) == ["dev:2"]
    step(m, latest(m, "a")["id"], "completed", "x")
    assert running(m) == ["dev:2"] and task(m, "b")["status"] == "running"
    step(m, latest(m, "b")["id"], "completed", "x")
    assert running(m) == ["qa:1"]


def test_waiting_attempt_keeps_slot_busy_and_needs_attention(mgr):
    m = launch([spec("a", "qa"), spec("b", "qa")])
    a = latest(m, "a")
    step(m, a["id"], "waiting")
    assert task(m, "a")["status"] == "waiting" and m["status"] == "attention"
    assert task(m, "b")["status"] == "ready" and not task(m, "b")["attempts"]
    step(m, a["id"], "running")
    assert m["status"] == "running"
    step(m, a["id"], "completed", "ok")
    assert latest(m, "b")["worker"] == "qa:1"


# ====================================================================== failures
def test_failure_is_isolated_and_triggers_an_immediate_manager_update(mgr):
    m = launch([spec("a"), spec("b"), spec("c", deps=["a"])])
    step(m, latest(m, "a")["id"], "failed", error="boom")
    assert task(m, "a")["status"] == "failed" and task(m, "c")["status"] == "blocked"
    assert task(m, "b")["status"] == "running"  # sibling untouched
    update = m["manager"][-1]
    assert update["phase"] == "update" and update["status"] == "running" and not m["needsUpdate"]
    assert m["status"] == "running" and any("failed: boom" in e["message"] for e in m["events"])
    step(m, update["id"], "completed", json.dumps({"actions": [{"action": "retry", "task": "a", "worker": "dev:2",
                                                                "note": "try harder"}]}))
    # dev:2 is still busy with b: the retry waits for it
    assert task(m, "a")["status"] == "ready" and task(m, "a")["feedback"] == "try harder"
    step(m, latest(m, "b")["id"], "completed", "B")
    a2 = latest(m, "a")
    assert a2["worker"] == "dev:2" and a2["feedback"] == "try harder" and len(task(m, "a")["attempts"]) == 2
    step(m, a2["id"], "completed", "A")
    assert latest(m, "c")["status"] == "running"


def test_parallel_failures_and_a_failure_during_an_update(mgr):
    m = launch([spec("a"), spec("b"), spec("c", "qa")])
    step(m, latest(m, "a")["id"], "failed", error="x")
    first = m["manager"][-1]
    step(m, latest(m, "b")["id"], "failed", error="y")
    assert m["manager"][-1] is first and m["needsUpdate"]  # one update at a time, another queued
    step(m, first["id"], "completed", json.dumps({"tasks": []}))
    second = m["manager"][-1]
    assert second is not first and second["phase"] == "update"
    step(m, second["id"], "completed", json.dumps({"tasks": []}))
    assert m["status"] == "attention"  # failed tasks the manager left alone are the user's
    step(m, latest(m, "c")["id"], "completed", "C")  # independent work still completes
    assert task(m, "c")["status"] == "accepted" and m["status"] == "attention"
    act(m, action="cancelTask", task="a")
    act(m, action="cancelTask", task="b")
    assert m["status"] == "summarizing"


def test_external_cancellation_fails_the_task_without_manager(mgr):
    m = launch([spec("a")])
    step(m, latest(m, "a")["id"], "cancelled")
    assert task(m, "a")["status"] == "failed" and "cancelled" in latest(m, "a")["error"]
    assert not m["manager"] and m["status"] == "attention"


def test_fail_fast_stops_everything(mgr):
    m = launch([spec("a"), spec("b"), spec("c", deps=["a"])], failFast=True)
    b = latest(m, "b")
    step(m, latest(m, "a")["id"], "failed", error="bad")
    assert m["status"] == "failed" and "bad" in m["error"]
    assert b["status"] == "cancelled" and task(m, "c")["status"] == "cancelled" and not m["manager"]
    step(m, b["id"], "completed", "late")
    assert b["status"] == "cancelled" and "output" not in b
    with pytest.raises(ApiError, match="failed"):
        fs.action(m, {"action": "retry", "task": "a"})


def test_stale_and_unknown_events_are_ignored(mgr):
    m = launch([spec("a")])
    a1 = latest(m, "a")
    step(m, a1["id"], "failed", error="x")
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"actions": [{"action": "retry", "task": "a"}]}))
    before = copy.deepcopy(m)
    step(m, a1["id"], "completed", "stale")
    step(m, "nope", "completed", "?")
    step(m, m["manager"][-1]["id"], "completed", "again")
    assert m == before
    with pytest.raises(ApiError):
        fs.finish(m, latest(m, "a")["id"], "exploded")


# ====================================================================== review and revisions
def test_review_accept_and_revise(mgr):
    m = launch([spec("a"), spec("b", deps=["a"])], review=True, maxAttempts=2)
    step(m, latest(m, "a")["id"], "completed", "draft")
    assert task(m, "a")["status"] == "submitted" and m["status"] == "attention"
    with pytest.raises(ApiError, match="change"):
        fs.action(m, {"action": "revise", "task": "a"})
    act(m, action="revise", task="a", note="more detail")
    a2 = latest(m, "a")
    assert a2["status"] == "running" and a2["feedback"] == "more detail" and a2["worker"] == "dev:1"
    step(m, a2["id"], "completed", "final")
    with pytest.raises(ApiError, match="attempts"):
        fs.action(m, {"action": "revise", "task": "a", "note": "again"})
    act(m, action="accept", task="a")
    act(m, action="accept", task="a")  # repeated accept is harmless
    assert latest(m, "b")["status"] == "running"
    with pytest.raises(ApiError, match="already used by b"):
        fs.action(m, {"action": "revise", "task": "a", "note": "x"})


@pytest.mark.parametrize("body, words", [
    ({"action": "explode"}, "Unknown action"),
    ({"action": "retry", "task": "zzz"}, "no task"),
    ({"action": "retry", "task": "a"}, None),  # already running: no-op
    ({"action": "accept", "task": "a"}, "only a submitted"),
    ({"action": "message"}, "message"),
    ({"action": "message", "note": 5}, "note"),
    ({"action": "summarize"}, "outstanding tasks"),
    ({"action": "add", "tasks": "x"}, "at least one"),
])
def test_invalid_actions_are_refused_without_change(mgr, body, words):
    m = launch([spec("a")])
    before = copy.deepcopy(m)
    if words is None:
        fs.action(m, body)
    else:
        with pytest.raises(ApiError, match=words):
            fs.action(m, body)
    assert m["tasks"] == before["tasks"] and m["manager"] == before["manager"]
    with pytest.raises(ApiError):
        fs.action(m, "not an object")


def test_retry_reassigns_and_respects_attempt_limit(mgr):
    m = launch([spec("a")], maxAttempts=2)
    step(m, latest(m, "a")["id"], "failed", error="x")
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": []}))
    with pytest.raises(ApiError, match="not a worker"):
        fs.action(m, {"action": "retry", "task": "a", "worker": "dev:9"})
    act(m, action="retry", task="a", worker="qa:1")
    assert latest(m, "a")["worker"] == "qa:1" and task(m, "a")["pool"] == "qa"
    step(m, latest(m, "a")["id"], "failed", error="x")
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": []}))
    with pytest.raises(ApiError, match="all 2 attempts"):
        fs.action(m, {"action": "retry", "task": "a"})


# ====================================================================== pause, resume, cancel
def test_pause_records_results_but_starts_nothing(mgr):
    m = launch(None)
    act(m, action="pause")
    step(m, m["manager"][0]["id"], "completed", json.dumps({"tasks": [spec("a"), spec("b", deps=["a"])]}))
    assert m["status"] == "paused" and not m["tasks"] and m["pendingManager"]  # reply held until resume
    act(m, action="resume")
    assert m["status"] == "running" and running(m) == ["dev:1"]
    act(m, action="pause")
    step(m, latest(m, "a")["id"], "failed", error="x")
    assert task(m, "a")["status"] == "failed" and len(m["manager"]) == 1 and m["needsUpdate"]
    act(m, action="retry", task="a")  # user decisions are accepted while paused
    assert task(m, "a")["status"] == "ready" and len(task(m, "a")["attempts"]) == 1
    act(m, action="resume")
    assert m["manager"][-1]["phase"] == "update" and latest(m, "a")["status"] == "running"


def test_cancel_stops_active_attempts(mgr):
    m = launch([spec("a"), spec("b", "qa"), spec("c", deps=["a"])])
    step(m, latest(m, "b")["id"], "completed", "B")
    a = latest(m, "a")
    act(m, action="cancel")
    assert m["status"] == "cancelled" and a["status"] == "cancelled" and "ended" in a
    assert [t["status"] for t in m["tasks"]] == ["cancelled", "accepted", "cancelled"]
    act(m, action="cancel")
    with pytest.raises(ApiError, match="cancelled"):
        fs.action(m, {"action": "pause"})


def test_cancel_task_frees_its_worker(mgr):
    m = launch([spec("a", "qa"), spec("b", "qa")])
    a = latest(m, "a")
    act(m, action="cancelTask", task="a")
    assert a["status"] == "cancelled" and latest(m, "b")["worker"] == "qa:1"


# ====================================================================== manager replies and turns
def test_bad_plan_is_rejected_atomically_and_replanned(mgr):
    m = launch(None)
    step(m, m["manager"][0]["id"], "completed", json.dumps({"tasks": [spec("a"), spec("b", deps=["zzz"])]}))
    assert m["status"] == "attention" and not m["tasks"] and m["halted"] == "plan"
    assert m["manager"][0]["status"] == "rejected" and "zzz" in m["manager"][0]["error"]
    fs.advance(m)
    assert len(m["manager"]) == 1
    act(m, action="replan", note="use pool dev only")
    assert m["status"] == "planning" and m["manager"][-1]["phase"] == "plan" and m["notes"] == ["use pool dev only"]
    step(m, m["manager"][-1]["id"], "failed", error="model down")
    assert m["status"] == "attention" and "model down" in m["error"]
    act(m, action="add", tasks=[spec("a")])
    assert m["status"] == "running" and running(m) == ["dev:1"] and "halted" not in m


def test_hand_plan_replaces_a_running_plan(mgr):
    m = launch(None)
    plan = m["manager"][0]
    act(m, action="add", tasks=[spec("a")])
    assert plan["status"] == "cancelled" and running(m) == ["dev:1"]


def test_message_asks_for_an_update_and_turns_are_bounded(mgr):
    m = launch([spec("a")], maxTasks=1)
    limit = fs.manager_turns(snapshot(maxTasks=1)["force"])
    for i in range(limit):
        act(m, action="message", note=f"hint {i}")
        assert m["manager"][-1]["phase"] == "update"
        step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": []}))
    act(m, action="message", note="one more")
    assert len(m["manager"]) == limit and "turns" in m["error"]


def test_summary_completes_and_failed_summary_can_be_retried(mgr):
    m = launch([spec("a")])
    step(m, latest(m, "a")["id"], "completed", "A")
    assert m["status"] == "summarizing" and m["manager"][-1]["phase"] == "summary"
    step(m, m["manager"][-1]["id"], "completed", "   ")
    assert m["status"] == "attention" and m["halted"] == "summary" and "empty" in m["error"]
    fs.advance(m)
    assert len(m["manager"]) == 1
    act(m, action="summarize")
    assert m["status"] == "summarizing" and len(m["manager"]) == 2
    step(m, m["manager"][-1]["id"], "completed", "All shipped.")
    assert m["status"] == "completed" and m["result"] == "All shipped." and "error" not in m
    with pytest.raises(ApiError, match="completed"):
        fs.action(m, {"action": "retry", "task": "a"})


def test_reopening_work_stops_the_summary(mgr):
    m = launch([spec("a")])
    act(m, action="cancelTask", task="a")
    summary = m["manager"][-1]
    act(m, action="retry", task="a")
    assert summary["status"] == "cancelled" and m["status"] == "running" and latest(m, "a")["status"] == "running"


def test_with_the_real_manager(monkeypatch):
    from backend.app.studio import force_manager  # noqa: F401

    m = launch(None)
    assert m["manager"][0]["prompt"]
    reply = "```json\n" + json.dumps({"tasks": [spec("a")]}) + "\n```"
    step(m, m["manager"][0]["id"], "completed", reply)
    assert [t["id"] for t in m["tasks"]] == ["a"] and running(m) == ["dev:1"]
    step(m, latest(m, "a")["id"], "failed", error="x")
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": [], "actions": [{"action": "retry",
                                                                                        "task": "a"}]}))
    assert len(task(m, "a")["attempts"]) == 2 and latest(m, "a")["status"] == "running"
    step(m, latest(m, "a")["id"], "completed", "A")
    step(m, m["manager"][-1]["id"], "completed", "Done.")
    assert m["status"] == "completed" and m["result"] == "Done."


# ====================================================================== regressions
def test_summary_reply_held_while_paused_is_discarded_when_work_reopens(mgr):
    m = launch([spec("a")])
    step(m, latest(m, "a")["id"], "completed", "A")
    summary = m["manager"][-1]
    act(m, action="pause")
    step(m, summary["id"], "completed", "All done.")
    assert m["pendingManager"] == summary["id"]
    act(m, action="add", tasks=[spec("b")])
    act(m, action="resume")
    assert summary["status"] == "superseded" and "pendingManager" not in m and "result" not in m
    assert m["status"] == "running" and latest(m, "b")["status"] == "running"
    step(m, latest(m, "b")["id"], "completed", "B")
    assert m["manager"][-1]["phase"] == "summary" and m["manager"][-1] is not summary


def test_held_summary_is_rechecked_when_applied(mgr):
    m = launch([spec("a")])
    act(m, action="cancelTask", task="a")
    summary = m["manager"][-1]
    act(m, action="pause")
    step(m, summary["id"], "completed", "Nothing done.")
    task(m, "a")["status"] = "failed"  # any change that makes the summary ineligible
    act(m, action="resume")
    assert summary["status"] == "superseded" and m["status"] != "completed"


def test_update_records_the_board_it_reviewed(mgr):
    m = launch([spec("a"), spec("b", "qa")])
    a = latest(m, "a")
    step(m, a["id"], "failed", error="x")
    update = m["manager"][-1]
    assert update["reviewed"] == {"a": ["failed", a["id"], 0], "b": ["running", latest(m, "b")["id"], 0]}


@pytest.mark.parametrize("worker", ["dev:01", "dev:0", "dev:٢", "dev:1 ", " dev:1", "dev:" + "9" * 5000,
                                    "dév:1", ["dev:1"], 1, "dev"])
def test_worker_ids_must_be_canonical(mgr, worker):
    with pytest.raises(ApiError) as e:
        launch([spec("a", worker=worker)])
    assert len(e.value.message) < 300
    m = launch([spec("a")])
    step(m, latest(m, "a")["id"], "failed", error="x")
    with pytest.raises(ApiError):
        fs.action(m, {"action": "retry", "task": "a", "worker": worker})


@pytest.mark.parametrize("bad", [
    {"pool": ["dev"]}, {"pool": {"dev": 1}}, {"pool": None}, {"dependsOn": [1]}, {"dependsOn": ["x" * 5000]},
    {"dependsOn": "a"}, {"title": 5}, {"criteria": ["x"]}, {"id": "ä"}])
def test_malformed_task_fields_are_refused(mgr, bad):
    with pytest.raises(ApiError) as e:
        launch([spec("z"), dict(spec("a"), **bad)])
    assert len(e.value.message) < 300
    m = launch([spec("z")])
    with pytest.raises(ApiError, match="no task"):
        fs.action(m, {"action": "retry", "task": ["z"]})


def test_message_during_planning_is_queued_for_an_update(mgr):
    m = launch(None)
    act(m, action="message", note="prefer qa")
    act(m, action="replan", note="and keep it short")
    assert m["status"] == "planning" and len(m["manager"]) == 1 and m["needsUpdate"]
    step(m, m["manager"][0]["id"], "completed", json.dumps({"tasks": [spec("a")]}))
    assert m["manager"][-1]["phase"] == "update" and m["notes"] == ["prefer qa", "and keep it short"]


def test_message_before_a_retried_plan_goes_into_that_plan(mgr):
    m = launch(None)
    step(m, m["manager"][0]["id"], "failed", error="down")
    act(m, action="message", note="hint")
    assert m["manager"][-1]["phase"] == "plan" and not m["needsUpdate"]
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": [spec("a")]}))
    assert len(m["manager"]) == 2


@pytest.mark.parametrize("outcome", ["failed", "rejected"])
def test_failed_update_needs_the_user_before_the_summary(mgr, outcome):
    m = launch([spec("a"), spec("b", "qa")])
    act(m, action="message", note="check b")
    update = m["manager"][-1]
    if outcome == "failed":
        step(m, update["id"], "failed", error="down")
    else:
        step(m, update["id"], "completed", "not json")
        assert update["status"] == "rejected"
    assert m["halted"] == "update" and m["status"] == "attention"
    step(m, latest(m, "a")["id"], "completed", "A")  # work still progresses
    act(m, action="cancelTask", task="b")  # a manual decision
    assert m["status"] == "attention" and len(m["manager"]) == 1  # no summary yet
    act(m, action="message", note="try again")  # an explicit update
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": []}))
    assert "halted" not in m and m["status"] == "summarizing"


def test_summarize_after_a_failed_update(mgr):
    m = launch([spec("a")])
    act(m, action="message", note="x")
    step(m, m["manager"][-1]["id"], "failed", error="down")
    step(m, latest(m, "a")["id"], "completed", "A")
    assert m["status"] == "attention"
    act(m, action="summarize")
    assert m["status"] == "summarizing"


def test_revise_notes_the_revised_attempt(mgr):
    m = launch([spec("a")], review=True)
    first = latest(m, "a")
    step(m, first["id"], "completed", "draft")
    act(m, action="revise", task="a", note="  more detail ")
    assert first["revisionNote"] == "more detail" and "revisionNote" not in latest(m, "a")
    second = latest(m, "a")
    step(m, second["id"], "failed", error="x")
    step(m, m["manager"][-1]["id"], "completed", json.dumps({"tasks": []}))
    act(m, action="retry", task="a", note="again")
    assert "revisionNote" not in second and latest(m, "a")["feedback"] == "again"


def test_reviewed_board_tracks_decisions_without_a_new_attempt(mgr):
    m = launch([spec("a", "qa"), spec("b", "qa"), spec("c")])
    step(m, latest(m, "c")["id"], "failed", error="x")
    update = m["manager"][-1]
    assert update["reviewed"]["b"] == ["ready", None, 0]
    act(m, action="cancelTask", task="b")
    act(m, action="retry", task="b", worker="dev:2", note="new angle")
    b = task(m, "b")
    assert b["revision"] == 2 and b["feedback"] == "new angle"
    assert [b["status"], None, b["revision"]] != update["reviewed"]["b"]
    act(m, action="retry", task="b")  # no-op: not a decision
    assert task(m, "b")["revision"] == 2
    with pytest.raises(ApiError):
        fs.action(m, {"action": "accept", "task": "b"})  # a refused action changes nothing
    assert task(m, "b")["revision"] == 2


@pytest.mark.parametrize("deps", [None, 0, "", False, {}, "a", {"a": 1}])
def test_explicit_malformed_depends_on_is_refused(mgr, deps):
    with pytest.raises(ApiError, match="dependsOn"):
        launch([spec("z"), dict(spec("a"), dependsOn=deps)])
    m = launch([{"id": "a", "title": "Do a", "pool": "dev"}])  # absent means none
    assert task(m, "a")["dependsOn"] == [] and task(m, "a")["revision"] == 0


def test_update_queued_while_planning_sees_the_staffed_board(mgr):
    m = launch(None)
    act(m, action="message", note="hint")
    step(m, m["manager"][0]["id"], "completed", json.dumps({"tasks": [spec("a"), spec("b", "qa")]}))
    update = m["manager"][-1]
    assert update["phase"] == "update"
    assert update["reviewed"] == {"a": ["running", latest(m, "a")["id"], 0],
                                  "b": ["running", latest(m, "b")["id"], 0]}


def test_summary_waiting_for_input_needs_attention(mgr):
    m = launch([spec("a")])
    step(m, latest(m, "a")["id"], "completed", "A")
    summary = m["manager"][-1]
    step(m, summary["id"], "waiting")
    assert m["status"] == "attention"
    step(m, summary["id"], "running")
    assert m["status"] == "summarizing"


def test_decision_on_a_stale_attempt_is_refused(mgr):
    m = launch([spec("a")], review=True)
    first = latest(m, "a")
    step(m, first["id"], "completed", "draft")
    act(m, action="revise", task="a", note="more", expectedAttempt=first["id"])
    second = latest(m, "a")
    step(m, second["id"], "completed", "final")
    before = copy.deepcopy(m)
    for body in ({"action": "accept", "task": "a", "expectedAttempt": first["id"]},
                 {"action": "revise", "task": "a", "note": "x", "expectedAttempt": first["id"]},
                 {"action": "accept", "task": "a", "expectedAttempt": None}):
        with pytest.raises(ApiError) as e:
            fs.action(m, body)
        assert e.value.status == 409 and e.value.code == "stale_attempt"
    with pytest.raises(ApiError, match="attempt id"):
        fs.action(m, {"action": "accept", "task": "a", "expectedAttempt": 5})
    assert m == before
    act(m, action="accept", task="a", expectedAttempt=second["id"])
    assert task(m, "a")["status"] == "accepted"
