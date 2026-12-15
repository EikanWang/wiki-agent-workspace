"""The Workflows view's own native semantics on the shared runtime: what a host that does not opt into Agent Studio's
runtime contract (`Engine.strict_deadline`, `revalidate_commits`, `consume_failed_events`, a detailed comparison)
keeps — the attempt limit, the event left pending by a failed resolution, the comparison's response — and the
commit of an answered attempt, which never dispatches it again in either mode. Synthetic data only."""

from __future__ import annotations

import dataclasses
import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfEvent, WfTransition
from backend.app.workflows.adapters import TransientError
from backend.app.workflows.engine import Engine, Fail
from backend.app.workflows.native import profile, service
from test_workflows_composition import approval_child, row, run_generic, store, trs
from test_workflows_native import model_calls, output

TOP = {"a", "b", "viewer", "pins", "bindings", "data", "firstDifference", "agentInputs"}
ENTRY = {"data", "same", "sha256", "a", "b", "changes"}


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def studio_like(eng: Engine) -> Engine:
    eng.strict_deadline = eng.revalidate_commits = eng.consume_failed_events = True
    return eng


def kinds(db: Database, rid: str, node: str) -> list[tuple[str, int]]:
    with db.read() as s:
        q = select(WfTransition).where(WfTransition.run_id == rid, WfTransition.node == node).order_by(WfTransition.seq)
        return [(t.kind, t.attempt) for t in s.scalars(q)]


@pytest.mark.parametrize("strict", [False, True], ids=["workflows", "studio"])
@pytest.mark.parametrize("exc", [TransientError("the store was busy"), RuntimeError("a defect in the commit")],
                         ids=["transient", "defect"])
async def test_an_error_raised_while_committing_an_answered_attempt_fails_the_run_without_asking_again(db, strict, exc):
    eng = Engine(db)
    if strict:
        studio_like(eng)
    raised = []

    def hook(s, run, transitions, *rest):
        if not raised and any(t.get("kind") == "node" and t.get("node") == "analyze" for t in transitions):
            raised.append(1)
            raise exc
    eng.on_commit = hook
    rid = await profile.run_row(eng, "A+initial")
    r = row(db, rid)
    assert raised and (r.status, r.exit_reason) == ("failed", "handler_error")
    assert model_calls(db, rid) == 1 and kinds(db, rid, "analyze") == [("fail", 1)]  # no retry, no node transition
    await eng.drive(rid)
    assert model_calls(db, rid) == 1


@pytest.mark.parametrize("took, strict, expect", [
    (60, False, ([("node", 1)], 1)),  # the Workflows view: the limit itself is in time
    (61, False, ([("retry", 1), ("node", 2)], 1)),  # over it: retried; the accepted reply is reused, not asked again
    (60, True, ([("retry", 1), ("node", 2)], 2)),  # Studio: the deadline is a lease, the late reply is not reused
], ids=["at-limit", "over-limit", "studio-at-lease"])
async def test_the_attempt_limit_is_exclusive_by_default_and_a_lease_when_the_host_opts_in(db, monkeypatch, took,
                                                                                          strict, expect):
    eng = studio_like(Engine(db)) if strict else Engine(db)
    real, slow = profile.ScriptedAnalyst.invoke, []

    async def invoke(self, request, tools):
        res = await real(self, request, tools)
        if not slow:
            slow.append(took)
            self.world.clock.advance(took)
        return res
    monkeypatch.setattr(profile.ScriptedAnalyst, "invoke", invoke)
    rid = await profile.run_row(eng, "A+initial")
    assert row(db, rid).status == "completed" and output(db, rid)["outputs"] == profile.expected("A")["terminalOutput"]
    got = kinds(db, rid, "analyze")
    assert (got, model_calls(db, rid)) == expect
    if got[0][0] == "retry":
        decision = json.loads(next(t for t in trs(db, rid) if t.kind == "retry").decision_json)
        assert ("timeout" in decision) is strict


@pytest.mark.parametrize("strict", [False, True], ids=["workflows", "studio"])
async def test_an_event_whose_resolution_fails_the_run_stays_pending_unless_the_host_opts_in(db, monkeypatch, strict):
    eng = studio_like(Engine(db)) if strict else Engine(db)
    store(eng, approval_child())
    reg = eng.releases[approval_child()["registry"]]

    def refuse(ctx, values, payload):
        raise Fail("access_denied", "the approver may not approve this ticket")
    monkeypatch.setitem(reg.handlers, "demo.hold", dataclasses.replace(reg.handlers["demo.hold"], resolve=refuse))
    rid = await run_generic(eng, approval_child(), {"latencyUs": 5, "ticket": "T-1"})
    assert row(db, rid).status == "waiting"
    await eng.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, eng.load(rid).channel)
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("failed", "access_denied")
    with db.read() as s:
        ev = s.scalars(select(WfEvent).where(WfEvent.type == "demo.approved")).one()
    assert ev.status == ("consumed" if strict else "pending")


async def test_the_workflows_comparison_keeps_its_response_and_the_detail_is_opt_in(db):
    eng = Engine(db)
    a = await profile.run_row(eng, "A+initial")
    b = await profile.run_row(eng, "B+initial")  # refused at the projection: no view, comment or result
    plain = service.compare_runs(eng, a, b, "author")
    assert set(plain) == TOP
    gone = {e["data"]: e for e in plain["data"] if not e["same"]}
    assert {"visible", "comment", "result"} <= set(gone)
    for e in plain["data"]:
        assert set(e) <= ENTRY
    for d in ("visible", "comment", "result"):
        assert gone[d]["changes"] == [{"path": "", "change": "removed"}]  # no value
    detail = service.compare_runs(eng, a, b, "author", detail=True)
    assert TOP < set(detail) and {"rounds", "work", "types", "projections", "status"} <= set(detail)
    assert next(e for e in detail["data"] if e["data"] == "visible")["changes"][0]["a"] is not None


async def test_the_workflows_compare_route_keeps_its_response(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"/api/v1/workflows/templates/{profile.WORKFLOW}")).status_code == 201
    wf = f"/api/v1/workflows/{profile.WORKFLOW}"
    a = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    b = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded"})).json()
    cmp = (await api.get(f"/api/v1/workflows/runs/{a['id']}/compare/{b['id']}")).json()
    assert set(cmp) == TOP
    assert all(set(e) <= ENTRY for e in cmp["data"])
    added = {"path": "counters[id=l2_hit]", "change": "added", "b": {"id": "l2_hit", "value": 87, "unit": "%"}}
    assert cmp["firstDifference"] == {"data": "source", **added}
    assert [e["changes"] for e in cmp["data"] if not e["same"]] == [[added]]
