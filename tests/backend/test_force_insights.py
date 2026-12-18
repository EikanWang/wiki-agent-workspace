"""Task force insights (`studio/force_insights.py`): aggregate counts over the mission history with their samples,
per-template and per-role performance, suggestions only above a minimum sample and backed by evidence, and lessons
the owner curates from a mission and switches on for later launches (bounded, never mission output by itself)."""
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_insights as fi, force_schedule as fs, service
from studio_support import Studio

TABLES = (
    "CREATE TABLE IF NOT EXISTS force_mission(mission_id TEXT PRIMARY KEY, project_id TEXT, status TEXT, "
    "created REAL, updated REAL, body TEXT)",
    "CREATE TABLE IF NOT EXISTS force_lesson(lesson_id TEXT PRIMARY KEY, project_id TEXT, mission_id TEXT, "
    "body TEXT, enabled INTEGER, created REAL)",
)


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Forces")
    for t in TABLES:
        s.w(lambda db, t=t: db.execute(t))
    yield s
    s.close()


def attempt(aid, status, template="dev", note=None, error=None, started=100.0, ended=160.0, phase="work"):
    a = {"id": aid, "worker": "devs:1", "template": template, "status": status, "started": started, "phase": phase}
    if ended is not None:
        a["ended"] = ended
    if note:
        a["revisionNote"] = note
    if error:
        a["error"] = error
    return a


def task(tid, status, attempts, pool="devs"):
    return {"id": tid, "title": f"Task {tid}", "pool": pool, "dependsOn": [], "criteria": "", "status": status,
            "attempts": attempts}


SNAPSHOT = {"force": {"id": "f1", "name": "Team", "version": 1, "manager": "boss", "maxAttempts": 2,
                      "pools": [{"id": "devs", "template": "dev"}, {"id": "docs", "template": "dev"}]},
            "templates": [{"id": "dev", "name": "Developer", "role": "role-rev", "workflow": "wf-rev"},
                          {"id": "boss", "name": "Lead", "role": "role-lead", "workflow": "wf-rev"}],
            "roleNames": {"role-rev": "Engineer", "role-lead": "Lead"}}


def mission(st, mid, status, tasks, manager=(), created=1000.0, updated=1600.0, **extra):
    m = {"id": mid, "project": st.project, "objective": f"Objective {mid}", "snapshot": SNAPSHOT, "status": status,
         "created": created, "updated": updated, "tasks": tasks, "manager": list(manager), "events": [], **extra}
    st.w(lambda db: db.execute("INSERT INTO force_mission VALUES(?,?,?,?,?,?)",
                               (mid, st.project, status, created, updated, json.dumps(m))))
    return m


def lesson(st, body, **extra):
    return st.w(fi.update, st.actor, st.project, {"requestId": st.key("l"), "action": "add", "body": body, **extra})


def code_of(st, fn, *args):
    with pytest.raises(ApiError) as e:
        st.w(fn, *args)
    return e.value.code


def test_empty_history_has_no_numbers_to_invent(st):
    view = st.r(fi.insights, st.actor, st.project)
    assert view["scope"]["missions"] == 0 and view["scope"]["analyzed"] == 0
    assert view["templates"] == [] and view["forces"] == [] and view["suggestions"] == []
    assert view["lessons"] == [] and view["history"] == [] and st.r(fi.context, st.actor, st.project) == []


def test_counts_rates_and_suggestions_with_evidence(st):
    for i in range(3):
        mission(st, f"m{i}", "failed" if i < 2 else "completed", [
            task("a", "accepted", [attempt("a1", "completed")]),
            task("b", "failed", [attempt("b1", "failed", error=f"tests broke {i}"),
                                 attempt("b2", "failed", error="timeout")]),
            task("c", "accepted", [attempt("c1", "completed", note="add docs"), attempt("c2", "completed")]),
        ], manager=[attempt("p1", "completed", template="boss", phase="plan")], error="gave up" if i < 2 else None,
            updated=1600.0 + i)
    mission(st, "live", "running", [task("x", "running", [attempt("x1", "running", ended=None)])], updated=2000.0)
    mission(st, "plain", "planning", [], updated=1.0)
    st.w(lambda db: db.execute("INSERT INTO force_mission VALUES('bad',?,'failed',0,0,'[1]')", (st.project,)))

    view = st.r(fi.insights, st.actor, st.project)
    assert view["scope"] == {"missions": 6, "analyzed": 5, "unreadable": 1, "limit": fi.SCAN, "since": 1000.0,
                             "until": 2000.0}
    assert view["statuses"] == {"failed": 2, "completed": 1, "running": 1, "planning": 1}
    t = view["totals"]
    assert (t["tasks"], t["accepted"], t["failedTasks"], t["attempts"]) == (10, 6, 3, 16)
    assert (t["completedAttempts"], t["failedAttempts"], t["revisions"], t["managerTurns"]) == (9, 6, 3, 3)

    dev = next(x for x in view["templates"] if x["id"] == "dev")
    assert dev["name"] == "Developer" and dev["roleName"] == "Engineer" and dev["missions"] == 4
    assert (dev["attempts"], dev["completed"], dev["failed"], dev["open"]) == (16, 9, 6, 1)
    assert dev["failureRate"] == round(6 / 15, 4) and dev["revisionRate"] == round(3 / 9, 4)
    assert dev["accepted"] == 6 and dev["firstPassRate"] == 0.5 and dev["medianSeconds"] == 60.0
    boss = next(x for x in view["templates"] if x["id"] == "boss")
    assert boss["managerTurns"] == 3 and boss["attempts"] == 0 and boss["failureRate"] is None
    assert [r["name"] for r in view["roles"]] == ["Engineer"]  # a role with no work attempts has nothing to rate

    force = view["forces"][0]
    assert (force["missions"], force["failed"], force["completed"], force["active"]) == (5, 2, 1, 2)
    assert force["exhausted"] == 3 and force["failureRate"] == round(2 / 3, 4)

    ids = {s["id"]: s for s in view["suggestions"]}
    assert set(ids) == {"template-failures:dev", "template-revisions:dev", "force-failures:f1", "force-exhausted:f1",
                        "pool-unused:f1:docs"}
    fail = ids["template-failures:dev"]
    assert fail["severity"] == "warning" and fail["metric"]["sample"] == 15
    assert len(fail["evidence"]) == fi.EVIDENCE and fail["evidence"][0]["task"] == "b"
    assert ids["template-revisions:dev"]["evidence"][0]["text"] == "add docs"
    assert ids["pool-unused:f1:docs"]["severity"] == "info"
    assert [s["severity"] for s in view["suggestions"]][-1] == "info"

    hist = {h["id"]: h for h in view["history"]}
    assert list(hist)[0] == "live" and hist["m0"]["failedTasks"] == 1
    assert {s["kind"] for s in hist["m0"]["snippets"]} == {"feedback", "error"}


def test_small_samples_make_no_suggestion(st):
    mission(st, "m1", "failed", [task("b", "failed", [attempt("b1", "failed", error="x")])])
    view = st.r(fi.insights, st.actor, st.project)
    assert view["templates"][0]["failureRate"] == 1.0 and view["suggestions"] == []


def test_lessons_are_curated_bounded_and_only_enabled_reach_launches(st):
    mission(st, "m1", "completed", [])
    off = lesson(st, "  Draft only  ", mission="m1")
    assert off["lessons"][0]["enabled"] is False and off["lessons"][0]["body"] == "Draft only"
    assert off["lessons"][0]["missionObjective"] == "Objective m1"
    assert st.r(fi.context, st.actor, st.project) == []
    on = lesson(st, "Run the linter before submitting.", mission="m1", enabled=True)
    assert st.r(fi.context, st.actor, st.project) == ["Run the linter before submitting."]

    st.w(fi.update, st.actor, st.project, {"requestId": st.key(), "action": "edit", "lesson": off["lesson"],
                                           "body": "Keep changes small.", "enabled": True})
    assert st.r(fi.context, st.actor, st.project) == ["Keep changes small.", "Run the linter before submitting."]
    st.w(fi.update, st.actor, st.project, {"requestId": st.key(), "action": "remove", "lesson": on["lesson"]})
    assert st.r(fi.context, st.actor, st.project) == ["Keep changes small."]
    assert st.r(fi.insights, st.actor, st.project)["history"][0]["lessons"] == 1

    for i in range(fi.MAX_ENABLED - 1):
        lesson(st, f"note {i}", mission="m1", enabled=True)
    assert code_of(st, fi.update, st.actor, st.project, {"requestId": st.key(), "action": "add", "body": "one more",
                                                         "mission": "m1", "enabled": True}) == "too_many_lessons"
    assert len(st.r(fi.context, st.actor, st.project)) == fi.MAX_ENABLED


def test_included_lessons_are_bounded_in_size_on_add_enable_and_edit(st):
    mission(st, "m1", "completed", [])
    for _ in range(fi.CONTEXT_CHARS // fi.MAX_BODY):
        lesson(st, "x" * fi.MAX_BODY, mission="m1", enabled=True)
    upd = lambda body: code_of(st, fi.update, st.actor, st.project, {"requestId": st.key(), **body})  # noqa: E731
    assert upd({"action": "add", "body": "y", "mission": "m1", "enabled": True}) == "lessons_too_long"
    off = lesson(st, "y", mission="m1")["lesson"]
    assert upd({"action": "edit", "lesson": off, "enabled": True}) == "lessons_too_long"
    one = st.r(fi.insights, st.actor, st.project)["lessons"][-1]["id"]
    st.w(fi.update, st.actor, st.project, {"requestId": st.key(), "action": "edit", "lesson": one, "body": "short"})
    st.w(fi.update, st.actor, st.project, {"requestId": st.key(), "action": "edit", "lesson": off, "enabled": True})
    assert upd({"action": "edit", "lesson": one, "body": "z" * fi.MAX_BODY}) == "lessons_too_long"
    notes = st.r(fi.context, st.actor, st.project)
    assert sum(map(len, notes)) <= fi.CONTEXT_CHARS and len(notes) == fi.CONTEXT_CHARS // fi.MAX_BODY + 1


def store(st, m):
    st.w(lambda db: db.execute("INSERT OR REPLACE INTO force_mission VALUES(?,?,?,?,?,?)",
                               (m["id"], st.project, m["status"], m["created"], m["updated"], json.dumps(m))))


def real_snapshot(**force):
    f = {"id": "f", "name": "Force", "version": 1, "manager": "boss", "concurrency": 2, "budget": 50, "maxTasks": 10,
         "maxAttempts": 3, "review": True, "failFast": False,
         "pools": [{"id": "dev", "name": "Devs", "template": "coder", "min": 0, "max": 2, "concurrency": 1,
                    "overrides": {"2": "senior"}}], **force}
    templates = [{"id": i, "name": i.title(), "role": f"r-{i}", "workflow": "w", "instructions": "", "workspace": "scratch"}
                 for i in ("boss", "coder", "senior")]
    return {"force": f, "templates": templates, "roleNames": {f"r-{i}": f"Role {i}" for i in ("boss", "coder", "senior")}}


@pytest.mark.parametrize("report", [
    "I could not implement the fix. The test FAILED.",
    "Task verdict: FAIL\nThe output is wrong.",
    "Task verdict: BLOCKED\nThe input is unavailable.",
    "测试失败，未能完成修复。",
    "Task verdict: PASS\n14 passed, 1 failed.",
])
def test_completed_report_with_unmet_criteria_does_not_release_qa(st, report):
    from backend.app.studio import force_manager

    m = fs.create("check", st.project, "Ship it", real_snapshot(review=False), [
        {"id": "build", "title": "Implement", "pool": "dev", "criteria": "All tests pass"},
        {"id": "qa", "title": "Verify", "pool": "dev", "dependsOn": ["build"]},
    ])
    build, qa = m["tasks"]
    submission = build["attempts"][0]
    fs.finish(m, submission["id"], "completed", report)
    fs.advance(m)
    assert submission["status"] == "completed" and submission["output"] == report
    assert build["status"] == "submitted" and m["status"] == "attention"
    assert qa["status"] == "blocked" and not qa["attempts"]
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    assert view["totals"]["accepted"] == view["forces"][0]["firstPass"] == 0

    # An unrelated manager update cannot bypass the review, but the owner can ask for a fix.
    with pytest.raises(ApiError, match="user"):
        force_manager.apply(m, "update", '{"actions":[{"action":"accept","task":"build"}]}')
    fs.action(m, {"action": "revise", "task": "build", "note": "Fix the failing test",
                  "expectedAttempt": submission["id"]})
    fs.advance(m)
    fs.finish(m, build["attempts"][-1]["id"], "completed", "Task verdict: PASS\nAll tests passed.")
    fs.advance(m)
    assert build["status"] == "accepted" and qa["status"] == "running"
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    assert view["totals"]["accepted"] == 1 and view["forces"][0]["firstPass"] == 0


def test_owner_can_accept_a_flagged_report_without_recording_a_first_pass(st):
    m = fs.create("override", st.project, "Investigate", real_snapshot(review=False),
                  [{"id": "check", "title": "Find the regression", "pool": "dev"}])
    aid = m["tasks"][0]["attempts"][0]["id"]
    fs.finish(m, aid, "completed", "The test failed as expected on the old revision.")
    fs.advance(m)
    assert m["tasks"][0]["status"] == "submitted"
    fs.action(m, {"action": "accept", "task": "check", "expectedAttempt": aid})
    fs.advance(m)
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    assert view["totals"]["accepted"] == 1 and view["forces"][0]["firstPass"] == 0


def test_clean_report_retains_automatic_acceptance(st):
    m = fs.create("clean", st.project, "Ship it", real_snapshot(review=False),
                  [{"id": "build", "title": "Build", "pool": "dev"}])
    fs.finish(m, m["tasks"][0]["attempts"][0]["id"], "completed", "12 passed, 0 tests failed.")
    fs.advance(m)
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    assert view["totals"]["accepted"] == view["forces"][0]["firstPass"] == 1


def test_a_revision_counts_against_the_submission_it_judged(st):
    m = fs.create("rm", st.project, "Ship it", real_snapshot(),
                  [{"id": "a", "title": "Build", "pool": "dev", "dependsOn": [], "criteria": "works"}])
    first = m["tasks"][0]["attempts"][-1]
    assert first["template"] == "coder"
    fs.finish(m, first["id"], "completed", "v1")
    fs.advance(m)
    fs.action(m, {"action": "revise", "task": "a", "worker": "dev:2", "note": "Add tests"})
    fs.advance(m)
    second = m["tasks"][0]["attempts"][-1]
    assert second["template"] == "senior" and second.get("feedback") == "Add tests"  # carried, not a new decision
    fs.finish(m, second["id"], "completed", "v2")
    fs.advance(m)
    fs.action(m, {"action": "accept", "task": "a"})
    fs.advance(m)
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    tpl = {t["id"]: t for t in view["templates"]}
    assert (tpl["coder"]["revisions"], tpl["coder"]["revisionRate"]) == (1, 1.0)
    assert (tpl["senior"]["revisions"], tpl["senior"]["revisionRate"], tpl["senior"]["accepted"]) == (0, 0.0, 1)
    assert view["totals"]["revisions"] == 1
    assert {r["name"]: r["revisions"] for r in view["roles"]} == {"Role coder": 1, "Role senior": 0}
    assert all(r is None or 0 <= r <= 1 for t in view["templates"]
               for r in (t["failureRate"], t["revisionRate"], t["firstPassRate"]))
    assert [s["text"] for s in view["history"][0]["snippets"]] == ["Add tests"]


def test_a_rejected_manager_reply_counts_and_stays_in_history(st):
    m = fs.create("mm", st.project, "Plan it", real_snapshot())
    plan = m["manager"][-1]
    fs.finish(m, plan["id"], "completed", "this is not a plan")
    fs.advance(m)
    assert m["status"] == "attention" and m["error"] and plan["status"] == "rejected"
    fs.action(m, {"action": "replan", "note": "Reply with JSON only."})
    fs.advance(m)
    again = m["manager"][-1]
    fs.finish(m, again["id"], "completed", json.dumps({"tasks": [{"id": "a", "title": "Build", "pool": "dev",
                                                                  "dependsOn": [], "criteria": "works"}]}))
    fs.advance(m)
    assert m["status"] == "running" and "error" not in m and len(m["tasks"]) == 1  # recovered by the scheduler
    assert [a["status"] for a in m["manager"]] == ["rejected", "completed"]
    store(st, m)
    view = st.r(fi.insights, st.actor, st.project)
    assert (view["totals"]["managerTurns"], view["totals"]["managerFailures"]) == (2, 1)
    boss = next(t for t in view["templates"] if t["id"] == "boss")
    assert boss["managerFailures"] == 1
    assert any(s["kind"] == "manager" for s in view["history"][0]["snippets"])
    mission(st, "ok", "completed", [], manager=[attempt("p", "completed", template="boss", phase="plan")])
    sugg = {s["id"]: s for s in st.r(fi.insights, st.actor, st.project)["suggestions"]}
    assert sugg["manager-failures:boss"]["evidence"][0]["mission"] == "mm"


def test_roles_follow_each_missions_pins(st):
    for mid, role in (("r1", "role-a"), ("r2", "role-b")):
        snap = dict(SNAPSHOT, templates=[{"id": "dev", "name": "Developer", "role": role, "workflow": "w"}],
                    roleNames={role: role.upper()})
        mission(st, mid, "completed", [task("a", "accepted", [attempt("a1", "completed")])], snapshot=snap,
                updated=1600.0 + len(mid))
    view = st.r(fi.insights, st.actor, st.project)
    assert {r["name"]: r["attempts"] for r in view["roles"]} == {"ROLE-A": 1, "ROLE-B": 1}
    assert sorted(view["templates"][0]["roleNames"]) == ["ROLE-A", "ROLE-B"]


def test_lesson_requests_are_validated_and_idempotent(st):
    mission(st, "m1", "completed", [])
    upd = lambda body: code_of(st, fi.update, st.actor, st.project, {"requestId": st.key(), **body})  # noqa: E731
    assert upd({"action": "nope"}) == "bad_request"
    assert upd({"action": "add", "body": " ", "mission": "m1"}) == "bad_request"
    assert upd({"action": "add", "body": "x" * (fi.MAX_BODY + 1), "mission": "m1"}) == "bad_request"
    assert upd({"action": "add", "body": "ok"}) == "mission_not_found"
    assert upd({"action": "add", "body": "ok", "mission": "other"}) == "mission_not_found"
    assert upd({"action": "add", "body": "ok", "mission": "m1", "enabled": "yes"}) == "bad_request"
    assert upd({"action": "edit", "lesson": "missing", "enabled": True}) == "not_found"

    body = {"requestId": "same", "action": "add", "body": "Once", "mission": "m1"}
    first = st.w(fi.update, st.actor, st.project, body)
    again = st.w(fi.update, st.actor, st.project, body)
    assert again["replayed"] is True and again["lesson"] == first["lesson"] and len(again["lessons"]) == 1
    assert code_of(st, fi.update, st.actor, st.project, dict(body, body="Twice")) == "request_conflict"
    assert upd({"action": "edit", "lesson": first["lesson"]}) == "bad_request"


def test_other_projects_and_principals_see_nothing(st):
    mission(st, "m1", "completed", [])
    lesson(st, "Mine", mission="m1", enabled=True)
    other = st.w(service.create_project, st.actor, "Other", st.key("p"))["project"]
    for t in TABLES:
        st.w(lambda db, t=t: db.execute(t))
    assert st.r(fi.insights, st.actor, other)["lessons"] == [] and st.r(fi.context, st.actor, other) == []
    assert code_of(st, fi.update, st.actor, other, {"requestId": st.key(), "action": "add", "body": "x",
                                                    "mission": "m1"}) == "mission_not_found"
    with pytest.raises(ApiError) as e:
        st.r(fi.insights, "nobody", st.project)
    assert e.value.status == 404
