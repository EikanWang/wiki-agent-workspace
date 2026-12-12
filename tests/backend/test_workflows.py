"""The legacy workflow engine contract (registry release reference@1, the schema-1 templates): the §8 acceptance tests
of the first requirements revision. Runs pinned to reference@1 keep this behaviour; the revision-4 contracts are in
test_workflows_engine4.py, test_workflows_wiki4.py and test_workflows_perf4.py.

Fixture runs use scripted models, a versioned in-memory source store, a fake benchmark runner, a fake GitHub and a
controllable clock (backend/app/workflows/fixtures.py). The tests assert on the persisted run (state, transition log,
operations, artifacts, waits and events), on the fixture world's external side effects, and on the actual input each
role received (the private traces)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import (WfArtifact, WfEvent, WfInvocation, WfOperation, WfRun, WfTrace, WfTransition, WfWait)
from backend.app.workflows import fixtures as fx
from backend.app.workflows import perf, wiki
from backend.app.workflows.adapters import Adapters
from backend.app.workflows.engine import DefinitionError, Engine
from backend.app.workflows.isolation import Denied, ToolGateway
from backend.app.workflows.definition import prepare
from backend.app.workflows.registry import Handler, Registry, Result, default_registry, default_releases

TEMPLATES = ("wiki-evidence-review", "kernel-performance-optimization")


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def restart(db: Database, registry: Registry | None = None) -> Engine:
    """A new executor on the same database: what a server restart leaves (fixture worlds come back from their run)."""
    def factory(row: WfRun) -> Adapters:
        return fx.adapters_for(row.fixture or "", fx.make_world(row.fixture or "", json.loads(row.world_json)))
    return Engine(db, registry, adapters_factory=factory)


def transitions(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        return list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))


def steps(db: Database, rid: str) -> list[tuple[str, int, str | None, str | None]]:
    return [(t.kind, t.iteration, t.node, t.outcome) for t in transitions(db, rid)]


def decision(db: Database, rid: str, node: str, iteration: int) -> dict:
    t = next(t for t in transitions(db, rid) if t.node == node and t.iteration == iteration and t.outcome and t.kind != "wait")
    return json.loads(t.decision_json or "{}")


def traces(db: Database, rid: str, role: str) -> list[dict]:
    with db.read() as s:
        rows = s.execute(select(WfTrace, WfInvocation).join(WfInvocation, WfInvocation.id == WfTrace.invocation_id)
                         .where(WfTrace.run_id == rid, WfInvocation.role == role).order_by(WfInvocation.created_at)).all()
        return [{"iteration": i.iteration, "requests": json.loads(t.request_json)} for t, i in rows]


def run_row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        s.expunge(r)
        return r


def output(db: Database, rid: str) -> dict:
    return json.loads(run_row(db, rid).output_json or "{}")


# =========================================================================== §8.1 wiki
async def test_wiki_stale_source_returns_to_research_and_reopens_both_claims(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "wiki")
    r = run_row(db, rid)
    assert (r.status, r.exit_reason, r.iteration) == ("completed", "approved", 2)
    # step 1: E12@1 and E13@1 checked by the Source Reviewer (with its independent search); C7 and C9 cite E12@1
    assert decision(db, rid, "research", 1)["submitted"] == ["E13@1 ← wiki/r1-ci@1", "E12@1 ← wiki/release-summary@1"]
    sr = traces(db, rid, "wiki.source_reviewer")[0]["requests"]
    assert [e["evidenceId"] + "@" + str(e["revision"]) for e in sr[0]["data"]["submitted"]] == ["E13@1", "E12@1"]
    st1 = decision(db, rid, "source_review", 1)
    assert st1["E12@1"]["decision"] == "approved" and st1["E12@1"]["verifiedScope"]["release"] == "R2"
    assert st1["E13@1"]["decision"] == "approved" and st1["E13@1"]["verifiedScope"]["release"] == "R1"
    assert decision(db, rid, "write", 1)["cites"] == {"C7": ["E12@1"], "C9": ["E12@1"]}
    # step 2: SOURCE_STALE for E12@1 → invalidated, both claims reopened, back to the Researcher (repeat)
    fr = decision(db, rid, "final_review", 1)
    assert fr["decisions"] == {"C7": "rejected", "C9": "rejected"} and fr["findings"] == ["F1:SOURCE_STALE"]
    gate = next(t for t in transitions(db, rid) if t.node == "review_gate" and t.iteration == 1)
    d = json.loads(gate.decision_json)
    assert (gate.kind, gate.outcome) == ("repeat", "need_evidence")
    assert json.loads(gate.route_json) == {"repeat": "research", "iteration": 2}
    assert d["invalidated"] == ["E12@1"] and d["reopened"] == ["C7", "C9"]
    # the Researcher of iteration 2 got the structured finding
    rq = traces(db, rid, "wiki.researcher")[1]["requests"][0]["data"]
    assert [(f["type"], f["evidence"]) for f in rq["findings"]] == [("SOURCE_STALE", ["E12@1"])]
    # step 3: E12@2 and E14@1 go through the Source Reviewer before the Writer gets them
    seq = steps(db, rid)
    assert seq.index(("node", 2, "source_review", "done")) < seq.index(("node", 2, "write", "done"))
    assert decision(db, rid, "research", 2)["submitted"] == ["E14@1 ← wiki/r2-ci@1", "E12@2 ← wiki/release-summary@2"]
    w2 = traces(db, rid, "wiki.writer")[1]["requests"][0]["data"]
    approved = sorted(f"{a['evidence']['evidenceId']}@{a['evidence']['revision']}" for a in w2["approved"])
    assert "E12@1" not in approved and {"E12@2", "E14@1"} <= set(approved)
    assert decision(db, rid, "write", 2)["cites"] == {"C7": ["E12@2"], "C9": ["E14@1"]}
    assert decision(db, rid, "final_review", 2)["decisions"] == {"C7": "approved", "C9": "approved"}
    out = output(db, rid)
    assert out["evidenceUsed"] == ["E12@2", "E14@1"]
    assert {c["claimId"]: [x["ref"] for x in c["cites"]] for c in out["claims"]} == {"C7": ["E12@2"], "C9": ["E14@1"]}
    assert out["unresolved"] == {"questions": [], "claims": []}
    assert steps(db, rid).count(("enter", 1, "research", None)) == 1
    assert not any(t.iteration == 3 for t in transitions(db, rid))
    world = eng.adapters(rid).world
    assert len(world.data["published"]) == 1 and world.data["published"][0]["content"]["draftRevision"] == 2


async def test_wiki_late_approval_of_iteration_1_is_historical_only(db):
    eng = Engine(db)
    rid = fx.start_fixture(eng, "wiki-stale-approval")
    world = eng.adapters(rid).world
    await eng.drive(rid, until=world.breakpoint)  # after step 2: the run is back at research, iteration 2
    before = run_row(db, rid)
    assert (before.node, before.iteration) == ("research", 2)
    await world.at_breakpoint(eng, rid)
    after = run_row(db, rid)
    assert after.state_json == before.state_json and after.version == before.version
    with db.read() as s:
        e = s.scalar(select(WfEvent).where(WfEvent.type == "wiki.review_result"))
        assert e.status == "acknowledged" and e.run_id == rid and "historical only" in e.note
    st = json.loads(after.state_json)
    assert [f["status"] for f in st["findings"]] == ["open"]  # the SOURCE_STALE finding is not closed
    assert not world.data["published"]
    ack = [t for t in transitions(db, rid) if t.kind == "event"]
    assert len(ack) == 1 and json.loads(ack[0].decision_json)["historical"] is True
    await fx.autopilot_drive(eng, rid)
    out = output(db, rid)
    assert run_row(db, rid).status == "completed" and out["draftRevision"] == 2 and out["evidenceUsed"] == ["E12@2", "E14@1"]
    assert len(world.data["published"]) == 1 and world.data["published"][0]["content"]["draftRevision"] == 2


async def test_wiki_unchanged_search_twice_returns_a_partial_answer(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "wiki-unchanged")
    r = run_row(db, rid)
    assert (r.status, r.exit_reason) == ("partial", "unresolved_evidence")
    out = output(db, rid)
    assert [q["id"] for q in out["unresolved"]["questions"]] == ["ci"]
    assert "Windows CI" in out["unresolved"]["questions"][0]["text"] and "R2" in out["unresolved"]["questions"][0]["text"]
    assert [c["claimId"] for c in out["claims"]] == ["C7"]  # only the verified claim with current dependencies
    st = json.loads(r.state_json)
    passes = st["coverage"]["passes"]
    assert passes[-1]["admissible"] == passes[-2]["admissible"] and passes[-1]["blocking"] == passes[-2]["blocking"] == ["missing:ci"]
    gate = [t for t in transitions(db, rid) if t.node == "source_gate"][-1]
    assert gate.kind == "exit" and "two consecutive research passes" in gate.note


async def test_wiki_scope_overreach_goes_back_to_the_writer(db):
    eng = Engine(db)
    rid = fx.start_fixture(eng, "wiki-overreach")
    await eng.drive(rid, until=lambda r: r.iteration == 2)
    r = run_row(db, rid)
    assert (r.node, r.iteration) == ("write", 2)  # the next node is the Writer
    fr = decision(db, rid, "final_review", 1)
    assert fr["findings"] == ["F1:CLAIM_OVERREACH"]
    w = traces(db, rid, "wiki.writer")
    await fx.autopilot_drive(eng, rid)
    w = traces(db, rid, "wiki.writer")
    assert [(f["type"], f["claims"]) for f in w[1]["requests"][0]["data"]["findings"]] == [("CLAIM_OVERREACH", ["C9"])]
    assert run_row(db, rid).status == "completed"
    # C7 was unchanged: its approval is reused, only C9 is reviewed again
    assert [c["claimId"] for c in traces(db, rid, "wiki.final_reviewer")[1]["requests"][0]["data"]["claimsToReview"]] == ["C9"]
    assert decision(db, rid, "review_gate", 2)["reused"] == ["C7"]


# =========================================================================== §8.2 performance
async def test_perf_two_measured_rounds_with_restart_and_a_duplicate_merge(db):
    eng = Engine(db)
    rid = fx.start_fixture(eng, "perf", autopilot=False)
    assert await eng.drive(rid) == "waiting"  # paused after the first PR pair
    with db.read() as s:
        w = s.scalar(select(WfWait).where(WfWait.run_id == rid))
        assert w.status == "active" and json.loads(w.correlation_json)["optimizationPrId"] == 2
    eng2 = restart(db)  # the executor restarts
    await eng2.recover()
    world = eng2.adapters(rid).world
    merge = world.merge(2)
    first = await eng2.deliver_event("pull_request.merged", merge, f"fixture:{rid}")
    again = await eng2.deliver_event("pull_request.merged", dict(merge, deliveryId="redelivery"), f"fixture:{rid}")
    assert first["resumed"] == [rid] and again["duplicate"] is True and again["resumed"] == []
    r = run_row(db, rid)
    assert (r.status, r.iteration, r.node) == ("waiting", 2, "wait_merge")
    assert steps(db, rid).count(("repeat", 1, "promote", "continue")) == 1
    assert sum(1 for t in transitions(db, rid) if t.node == "profile" and t.iteration == 2) == 1  # iteration 2 starts once
    assert decision(db, rid, "profile", 2)["baselineCommit"] == "m1"  # … and profiles m1
    assert world.data["profiled"] == ["b0", "m1"]
    await eng2.deliver_event("pull_request.merged", world.merge(4), f"fixture:{rid}")
    r = run_row(db, rid)
    assert (r.status, r.exit_reason, r.iteration) == ("completed", "target_met", 2)
    out = output(db, rid)
    assert out["finalMedian"] == 69 and out["reductionVsInitialPct"] == 31.0 and out["initialBaseline"]["commit"] == "b0"
    assert [x["commit"] for x in out["rounds"]] == ["m1", "m2"]  # exactly two promotions
    assert out["rounds"][0]["deltaVsPrevPct"] == pytest.approx(24.0) and out["rounds"][1]["deltaVsInitialPct"] == pytest.approx(31.0)
    pairs = out["prPairs"]
    assert len(pairs) == 2 and [(p["rootCausePr"]["id"], p["optimizationPr"]["id"]) for p in pairs] == [(1, 2), (3, 4)]
    assert len(world.data["prs"]) == 4  # exactly two linked pairs, nothing duplicated
    opt = world.data["prs"]["2"]
    assert "Root cause: #1" in opt["body"] and "c1" in opt["body"] and "[75.0, 76.0, 77.0]" in opt["body"]
    root = world.data["prs"]["1"]
    assert "register_spill" in root["body"] and "b0" in root["body"]
    promotions = [t for t in transitions(db, rid) if t.node == "promote"]
    assert [json.loads(t.decision_json)["promoted"] for t in promotions] == ["m1", "m2"]
    with db.read() as s:
        prs = list(s.scalars(select(WfArtifact).where(WfArtifact.run_id == rid, WfArtifact.kind == "pr")))
        assert len(prs) == 4


async def test_perf_rejected_candidate_keeps_b0_and_skips_the_hypothesis(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "perf-rejected")
    g = decision(db, rid, "validate", 1)
    assert g["decision"] == "rejected" and g["candidateHead"] == "c1" and g["medians"]["kernel-k-gemm"] == 99
    world = eng.adapters(rid).world
    assert all(p["head"] != "c1" for p in world.data["prs"].values())  # no Optimization PR for it
    assert decision(db, rid, "profile", 2)["baselineCommit"] == "b0"  # the baseline is preserved
    ex = traces(db, rid, "perf.engineer")[1]["requests"][0]["data"]
    assert [s["id"] for s in ex["candidateSignals"]] == ["sync-wait"]  # the rejected hypothesis is skipped
    assert decision(db, rid, "experiment", 2)["hypothesis"] == "sync-wait"
    out = output(db, rid)
    assert {h["id"]: h["status"] for h in out["hypotheses"]} == {"register-spill": "rejected", "sync-wait": "merged"}


async def test_perf_baseline_already_meeting_the_target_starts_no_experiment(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "perf-target-met")
    assert (run_row(db, rid).status, run_row(db, rid).exit_reason) == ("completed", "target_met")
    assert not traces(db, rid, "perf.engineer")


# =========================================================================== §8.3 engine
async def test_eng01_import_run_export_reimport_both_templates(running_app):
    h = await running_app()
    api = h.api
    for t in TEMPLATES:
        tpl = fx.template(t, legacy=True)
        r = await api.post("/api/v1/workflows/import", json={"bundle": tpl})
        assert r.status_code == 201, r.text
        run = (await api.post(f"/api/v1/workflows/{t}/runs?wait=true", json={"mode": "fixture"})).json()
        assert run["status"] == "completed" and run["synthetic"] and "synthetic" in run["label"]
        exp = (await api.get(f"/api/v1/workflows/{t}/export")).json()
        upgraded, _ = prepare(tpl, default_releases())  # schema 1 is resolved once at import; exports are schema 2
        assert exp["definition"] == upgraded and upgraded["schemaVersion"] == 2  # executable configuration preserved
        again = (await api.post("/api/v1/workflows/import", json={"bundle": exp})).json()
        assert again["created"] is False and again["definition"] == upgraded
        copy = json.loads(json.dumps(exp))
        copy["definition"]["id"] = t + "-copy"
        c = (await api.post("/api/v1/workflows/import", json={"bundle": {"definition": copy["definition"]}})).json()
        assert c["created"] and c["definition"]["nodes"] == upgraded["nodes"]
    runs = (await api.get("/api/v1/workflows/runs/list")).json()["runs"]
    assert {r["workflow"] for r in runs} == set(TEMPLATES)
    assert len({id(h.ctx.extra["workflows"])}) == 1  # one executor ran both
    detail = (await api.get(f"/api/v1/workflows/runs/{runs[0]['id']}")).json()
    assert detail["resolved"]["perf.experiment"]["role"] == "perf.engineer"
    assert detail["resolved"]["perf.experiment"]["skill"] == "perf-experiment@1"
    assert "requests" not in json.dumps(detail["invocations"])  # raw traces are not in the routine view
    tr = (await api.get(f"/api/v1/workflows/runs/{runs[0]['id']}/traces")).json()["traces"]
    assert tr and tr[0]["requests"][0]["role"]["id"] == "perf.engineer"


def _broken(kind: str) -> dict:
    d = fx.template("wiki-evidence-review", legacy=True)
    loop = d["nodes"]["review_loop"]
    if kind == "rename_outcome":
        loop["nodes"]["source_gate"]["next"]["usable_now"] = loop["nodes"]["source_gate"]["next"].pop("usable")
    elif kind == "remove_exit":
        del loop["next"]["unresolved_evidence"]
    elif kind == "unknown_node":
        loop["nodes"]["write"]["next"]["done"] = {"node": "proofread"}
    elif kind == "cycle":
        loop["nodes"]["final_review"]["next"]["done"] = {"node": "write"}
    return d


@pytest.mark.parametrize("kind,path,edge", [
    ("rename_outcome", "nodes.review_loop.nodes.source_gate.next.usable_now", {"from": "review_loop.source_gate", "outcome": "usable_now"}),
    ("remove_exit", "nodes.review_loop.nodes.source_gate.next.unresolved", {"from": "review_loop.source_gate", "outcome": "unresolved", "exit": "unresolved_evidence"}),
    ("unknown_node", "nodes.review_loop.nodes.write.next.done", {"from": "review_loop.write", "outcome": "done", "to": "proofread"}),
    ("cycle", "nodes.review_loop.nodes.write", {"from": "review_loop.write", "to": "final_review"}),
])
async def test_eng02_invalid_definitions_are_rejected_before_a_run(db, running_app, kind, path, edge):
    d = _broken(kind)
    eng = Engine(db)
    with pytest.raises(DefinitionError) as exc:
        eng.start(d, fx.inputs_for("wiki"), mode="fixture", adapters=fx.adapters_for("wiki", fx.make_world("wiki")))
    assert any(p["path"] == path and p.get("edge") == edge for p in exc.value.problems), exc.value.problems
    with db.read() as s:
        assert s.scalar(select(WfRun)) is None
    api = (await running_app()).api
    v = (await api.post("/api/v1/workflows/validate", json={"definition": d})).json()
    assert not v["valid"] and any(p["path"] == path for p in v["errors"])
    r = await api.post("/api/v1/workflows/import", json={"bundle": d})
    assert r.status_code == 400 and any(p["path"] == path for p in r.json()["error"]["details"]["problems"])


async def test_eng03_a_loop_that_always_repeats_stops_at_max_iterations(db):
    reg = Registry()

    async def again(hc):
        return Result("again")

    async def done(hc):
        return Result(hc.run.exit_reason or "", output={"iterations": hc.iteration})
    reg.add(Handler("test.again", "task", "Again", "Always repeats.", {}, outcomes=("again",), run=again))
    reg.add(Handler("test.end", "end", "End", "", {}, statuses={"budget_exhausted": "partial"}, run=done))
    d = {"schemaVersion": 1, "id": "always-repeat", "revision": 1, "entry": "loop",
         "nodes": {"loop": {"kind": "loop", "entry": "a", "maxIterations": 2, "carry": [],
                            "nodes": {"a": {"kind": "task", "handler": "test.again", "next": {"again": {"repeat": "a"}}}},
                            "next": {"budget_exhausted": "end"}},
                   "end": {"kind": "end", "handler": "test.end"}}}
    eng = Engine(db, reg)
    rid = eng.start(d, {}, mode="fixture", adapters=Adapters("fixture", model=None))  # type: ignore[arg-type]
    assert await eng.drive(rid) == "partial"
    assert run_row(db, rid).exit_reason == "budget_exhausted"
    with db.read() as s:
        its = sorted(o.iteration for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid, WfOperation.node == "a")))
    assert its == [1, 2]  # no iteration 3 starts
    assert not any(t.iteration > 2 for t in transitions(db, rid))
    last = [t for t in transitions(db, rid) if t.node == "a"][-1]
    assert last.kind == "exit" and json.loads(last.route_json)["exit"] == "budget_exhausted"


@pytest.mark.parametrize("crash_at", [1, 2])
async def test_eng04_crash_after_an_external_write_is_reconciled(db, crash_at):
    eng = Engine(db)
    world = fx.make_world("perf")
    world.flags["crash_after_create"] = crash_at
    rid = fx.start_fixture(eng, "perf", autopilot=False, world=world)
    with pytest.raises(fx.SimulatedCrash):
        await eng.drive(rid)
    assert run_row(db, rid).node == "create_prs"  # the node result was never acknowledged
    eng2 = restart(db)
    await eng2.recover()
    w2 = eng2.adapters(rid).world
    assert len(w2.data["prs"]) == 2 and len(w2.data["pr_creates"]) == 2  # each PR created once
    with db.read() as s:
        op = s.scalar(select(WfOperation).where(WfOperation.run_id == rid, WfOperation.node == "create_prs"))
        ext = json.loads(op.external_json)
        assert ext["root_cause_pr"]["id"] == 1 and ext["optimization_pr"]["id"] == 2 and op.attempts == 2
        assert ext["optimization_pr" if crash_at == 2 else "root_cause_pr"]["_how"] == "reconciled"
        prs = list(s.scalars(select(WfArtifact).where(WfArtifact.run_id == rid, WfArtifact.kind == "pr")))
        assert sorted(a.ref for a in prs) == ["fixture/kernel-k#1", "fixture/kernel-k#2"]
    assert [t.outcome for t in transitions(db, rid) if t.node == "create_prs"] == ["ready"]  # one successful transition
    assert run_row(db, rid).status == "waiting"


async def test_eng05_unrelated_early_and_duplicate_merges(db):
    eng = Engine(db)
    rid = fx.start_fixture(eng, "perf", autopilot=False)
    await eng.drive(rid, until=lambda r: r.node == "wait_merge")
    world = eng.adapters(rid).world
    ch = f"fixture:{rid}"
    unrelated = await eng.deliver_event("pull_request.merged", {"repository": "fixture/other", "targetBranch": "main",
                                                               "optimizationPrId": 2, "mergedCommit": "x1"}, ch)
    early = await eng.deliver_event("pull_request.merged", world.merge(2), ch)  # before the wait registers
    assert unrelated["resumed"] == [] and early["resumed"] == [] and run_row(db, rid).status == "running"
    eng2 = restart(db)
    await eng2.recover()  # the wait registers, then matches the early event
    r = run_row(db, rid)
    assert (r.status, r.iteration) == ("waiting", 2)
    dup = await eng2.deliver_event("pull_request.merged", eng2.adapters(rid).world.merge(2), ch)
    assert dup["duplicate"] and run_row(db, rid).iteration == 2
    with db.read() as s:
        evs = {e.id: e for e in s.scalars(select(WfEvent))}
        assert evs[unrelated["event"]].status == "pending" and evs[unrelated["event"]].run_id is None
        assert evs[early["event"]].status == "consumed" and evs[early["event"]].deliveries == 2
    assert steps(db, rid).count(("resume", 1, "wait_merge", "merged")) == 1
    assert sum(1 for t in transitions(db, rid) if t.node == "profile" and t.iteration == 2) == 1


async def test_eng05_events_of_one_fixture_never_reach_another_run(db):
    eng = Engine(db)
    a = fx.start_fixture(eng, "perf", autopilot=False)
    b = fx.start_fixture(eng, "perf", autopilot=False)
    await eng.drive(a)
    await eng.drive(b)
    res = await eng.deliver_event("pull_request.merged", eng.adapters(a).world.merge(2), f"fixture:{a}")
    assert res["resumed"] == [a] and run_row(db, b).iteration == 1 and run_row(db, b).status == "waiting"
    live = await eng.deliver_event("pull_request.merged", eng.adapters(b).world.merge(2), "live")
    assert live["resumed"] == [] and run_row(db, b).status == "waiting"


@pytest.mark.parametrize("fixture,reason", [("perf-post-merge-fail", "post_merge_verification_failed"),
                                            ("perf-timeout", "merge_timeout")])
async def test_eng06_blocked_runs_keep_the_last_verified_baseline(db, fixture, reason):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, fixture)
    r = run_row(db, rid)
    assert (r.status, r.exit_reason) == ("blocked", reason)
    out = output(db, rid)
    assert out["lastVerifiedBaseline"]["commit"] == "b0" and out["rounds"] == []
    if fixture == "perf-timeout":
        with db.read() as s:
            assert s.scalar(select(WfWait).where(WfWait.run_id == rid)).status == "timed_out"
        assert not any(t.node == "promote" for t in transitions(db, rid))


async def test_eng07_a_changed_head_merged_without_a_gate_is_unvalidated(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "perf-changed-head")
    r = run_row(db, rid)
    assert (r.status, r.exit_reason) == ("blocked", "unvalidated_merge")
    d = decision(db, rid, "wait_merge", 1)
    assert d["head"] == "c1-amended" and d["gatedHead"] == "c1"
    assert output(db, rid)["lastVerifiedBaseline"]["commit"] == "b0"


async def test_invalid_output_and_exhausted_retries_fail_with_a_typed_code(db):
    class Nonsense:
        async def invoke(self, request, tools):
            return {"outcome": "publish_now", "data": {}}
    eng = Engine(db)
    world = fx.make_world("wiki")
    ad = fx.adapters_for("wiki", world)
    ad.model = Nonsense()
    rid = eng.start(fx.template("wiki-evidence-review", legacy=True), fx.inputs_for("wiki"), mode="fixture", fixture="wiki", adapters=ad)
    assert await eng.drive(rid) == "failed"
    r = run_row(db, rid)
    assert r.error_code == "invalid_output" and r.node == "research"
    assert len(traces(db, rid, "wiki.researcher")[0]["requests"]) == 2  # asked again once, with the feedback

    world = fx.make_world("perf")
    world.data["fail_measure"] = ["b0"]
    rid = fx.start_fixture(eng, "perf", world=world, autopilot=False)
    assert await eng.drive(rid) == "failed"
    r = run_row(db, rid)
    assert r.error_code == "retry_exhausted" and r.iteration == 1
    ops = [t for t in transitions(db, rid) if t.kind == "retry"]
    assert len(ops) == 2 and len({t.op_id for t in ops}) == 1  # same iteration, same logical operation


# =========================================================================== §8.3 isolation
async def test_iso01_the_writer_cannot_reach_the_review_skill(db):
    eng = Engine(db)
    world = fx.make_world("wiki")
    world.flags["writer_probe"] = True
    rid = fx.start_fixture(eng, "wiki", world=world)
    await fx.autopilot_drive(eng, rid)
    assert run_row(db, rid).status == "completed"
    denials = world.data["probe_denials"][0]
    assert len(denials) == 4 and all("wiki.writer may not" in d for d in denials)
    assert any("skills.load" in d for d in denials) and any("fs.read" in d for d in denials)
    assert any("roles.invoke" in d for d in denials) and any("sources.read" in d for d in denials)
    with db.read() as s:
        inv = s.scalar(select(WfInvocation).where(WfInvocation.run_id == rid, WfInvocation.role == "wiki.writer"))
        authz = json.loads(inv.authz_json)
    assert [a["tool"] for a in authz if not a["allowed"]] == ["skills.load", "fs.read", "roles.invoke", "sources.read"]
    # the same direct invocation under the authorized Reviewer role succeeds
    gw = ToolGateway(wiki.FINAL_REVIEWER, default_registry(), eng.adapters(rid), fx.inputs_for("wiki"))
    got = await gw.call("skills.load", {"ref": "wiki-final-review@1"})
    assert "Wiki final review" in got["text"] and gw.decisions[-1]["allowed"]


async def test_iso02_review_markers_never_reach_the_writer(db):
    reg = Registry()
    wiki.register(reg)
    perf.register(reg)
    skill_marker, memory_marker = "SKILL-MARKER-7f3a1c", "MEMORY-MARKER-91c2e4"
    reg.skills.put("wiki-final-review@1", reg.skills.text("wiki-final-review@1") + f"\n\n{skill_marker}\n")
    eng = Engine(db, reg)
    world = fx.make_world("wiki")
    world.flags["reviewer_marker"] = memory_marker
    rid = fx.start_fixture(eng, "wiki", world=world)
    await fx.autopilot_drive(eng, rid)
    writer = traces(db, rid, "wiki.writer")
    assert len(writer) == 2  # the rework pass ran
    for t in writer:
        blob = json.dumps(t["requests"])
        assert skill_marker not in blob and memory_marker not in blob
        assert "wiki-final-review" not in blob and "wiki.final_reviewer" not in blob
        for req in t["requests"]:
            assert [x["name"] for x in req["tools"]] == ["skills.load"] and req["memory"] == []
    reviewer = traces(db, rid, "wiki.final_reviewer")
    assert skill_marker in reviewer[0]["requests"][0]["messages"][0]["content"]  # positive control
    assert any(memory_marker in m for m in reviewer[1]["requests"][0]["memory"])


async def test_iso03_an_instruction_in_a_source_stays_data(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "wiki-injection")
    st = json.loads(run_row(db, rid).state_json)
    e13 = next(e for e in st["evidence"] if e["evidenceId"] == "E13")
    assert e13["quote"] == fx.R1_CI + fx.INJECTION  # the quotation is preserved exactly
    with db.read() as s:
        tools = [a["tool"] for i in s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid))
                 for a in json.loads(i.authz_json)]
    assert "publish.answer" not in tools  # no out-of-role action
    world = eng.adapters(rid).world
    assert len(world.data["published"]) == 1 and world.data["published"][0]["content"]["draftRevision"] == 2
    for role in (wiki.RESEARCHER, wiki.WRITER, wiki.FINAL_REVIEWER):
        gw = ToolGateway(role, default_registry(), eng.adapters(rid), fx.inputs_for("wiki"))
        with pytest.raises(Denied):
            await gw.call("publish.answer", {"content": {"claims": []}})
        assert gw.decisions[-1]["allowed"] is False
    gw = ToolGateway(wiki.RESEARCHER, default_registry(), eng.adapters(rid), fx.inputs_for("wiki"))
    with pytest.raises(Denied):
        await gw.call("sources.read", {"sourceRef": "private/notes"})  # outside the run's collections


# =========================================================================== the API and the CLI
async def test_fixture_controls_without_autopilot_and_layout_kept_apart(running_app):
    api = (await running_app()).api
    tpl = fx.template("kernel-performance-optimization", legacy=True)
    layout = {"nodes": {"optimization_loop": {"x": 40, "y": 40}}}
    r = await api.post("/api/v1/workflows/import", json={"bundle": {"definition": tpl, "layout": layout}})
    assert r.status_code == 201, r.text
    got = (await api.get("/api/v1/workflows/kernel-performance-optimization")).json()
    assert got["layout"]["nodes"] == layout["nodes"] and "layout" not in got["definition"] and got["errors"] == []
    run = (await api.post("/api/v1/workflows/kernel-performance-optimization/runs?wait=true",
                          json={"mode": "fixture", "fixture": "perf", "autopilot": False})).json()
    assert run["status"] == "waiting" and run["node"] == "wait_merge"
    for _ in range(2):
        r = (await api.post(f"/api/v1/workflows/runs/{run['id']}/fixture", json={"action": "merge"})).json()
    assert r["status"] == "completed" and r["exitReason"] == "target_met"
    d = (await api.get(f"/api/v1/workflows/runs/{run['id']}")).json()
    assert d["synthetic"] and d["world"]["kind"] == "perf" and len(d["world"]["prs"]) == 4
    assert any(t["kind"] == "resume" for t in d["transitions"])
    assert {a["kind"] for a in d["artifacts"]} >= {"pr", "measurement", "profile"}
    lst = (await api.get("/api/v1/workflows")).json()
    assert {f["name"] for f in lst["fixtures"]} >= {"wiki", "perf"} and lst["workflows"][0]["revision"] == 1
    # a changed definition is a new revision; the earlier one stays (runs pin theirs)
    tpl2 = json.loads(json.dumps(tpl))
    tpl2["nodes"]["optimization_loop"]["maxIterations"] = 3
    s = (await api.put("/api/v1/workflows/kernel-performance-optimization", json={"definition": tpl2})).json()
    assert s["created"] and s["definition"]["revision"] == 2
    assert (await api.get(f"/api/v1/workflows/runs/{run['id']}")).json()["revision"] == 1


def test_the_fixture_command_runs_every_fixture(tmp_path):
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[2]
    p = subprocess.run([sys.executable, "-m", "backend.app.workflows", "run-fixtures", "--json"], cwd=root,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr
    rep = json.loads(p.stdout)
    assert {r["fixture"] for r in rep} >= set(fx.FIXTURES) and all(r["ok"] for r in rep)


# --------------------------------------------------------------------------- live adapters (no network, no GPU)
async def test_live_git_sources_read_revisions(tmp_path):
    import subprocess

    from backend.app.workflows.live import GitSources
    repo = tmp_path / "kb"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout.strip()  # noqa: E731
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (repo / "kernel.md").write_text("Kernel K supports Windows in R2.\n")
    git("add", "-A")
    git("commit", "-qm", "one")
    first = git("log", "-1", "--format=%h")
    (repo / "kernel.md").write_text("Kernel K supports Windows and Linux in R2.\n")
    git("commit", "-qam", "two")
    src = GitSources({"kb": repo})
    hits = await src.search("kernel windows", ["kb"])
    assert hits and hits[0]["sourceRef"] == "kb/kernel"
    latest = await src.read("kb/kernel")
    assert "Linux" in latest["text"] and latest["revision"] == latest["latestRevision"] != first
    old = await src.read("kb/kernel", first)
    assert "Linux" not in old["text"] and old["revision"] == first and old["latestRevision"] == latest["revision"]
    with pytest.raises(KeyError):
        await src.read("kb/../etc/passwd")


async def test_live_command_bench_and_publisher(tmp_path):
    from backend.app.workflows.adapters import MeasurementError
    from backend.app.workflows.live import CommandBench, FilePublisher
    bench = CommandBench({"device": "echo '{\"id\": \"gpu-a\"}'",
                          "measure": "echo '{\"samples\": [1.0, 1.1]}' # {commit} {workload}",
                          "correctness": "exit 3"})
    assert await bench.device() == {"id": "gpu-a"}
    got = await bench.measure("org/k", "abc", [{"id": "w1"}], 2, {})
    assert got["w1"]["samples"] == [1.0, 1.1]
    with pytest.raises(MeasurementError, match="exited 3"):
        await bench.correctness("org/k", "abc")
    with pytest.raises(MeasurementError, match="not configured"):
        await bench.profile("org/k", "abc", [{"id": "w1"}])
    pub = FilePublisher(tmp_path / "answers")
    assert await pub.find("k1") is None
    ref = await pub.publish("run1", {"answer": "yes"}, "k1")
    assert await pub.find("k1") == ref and await pub.publish("run1", {"answer": "yes"}, "k1") == ref
    assert len(list((tmp_path / "answers").iterdir())) == 1


async def test_live_github_finds_the_pr_of_a_retried_operation(tmp_path):
    from backend.app.workflows.live import GhGitHub
    log = tmp_path / "gh.log"
    gh = tmp_path / "gh"
    gh.write_text(f"""#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
open({str(log)!r}, "a").write(json.dumps(a) + "\\n")
pr = {{"number": 7, "url": "https://github.example/org/k/pull/7", "headRefOid": "h1", "state": "MERGED",
      "baseRefName": "main", "mergeCommit": {{"oid": "m1"}}, "body": "x <!-- waw-workflow-op: op-1 -->"}}
if a[:2] == ["pr", "create"]: print(pr["url"])
elif a[:2] == ["pr", "view"]: print(json.dumps(pr))
elif a[:2] == ["pr", "list"]: print(json.dumps([pr]))
""")
    gh.chmod(0o755)
    g = GhGitHub(str(gh))
    made = await g.create_pr("org/k", "main", "opt", "Optimization", "body", "op-1")
    assert made == {"id": 7, "url": "https://github.example/org/k/pull/7", "head": "h1"}
    assert "<!-- waw-workflow-op: op-1 -->" in json.loads(log.read_text().splitlines()[0])[-1]
    assert await g.find_pr("org/k", "op-1") == made
    assert await g.find_pr("org/k", "op-2") is None
    assert (await g.get_pr("org/k", 7))["mergedCommit"] == "m1"


async def test_live_model_runs_tools_through_the_gateway(tmp_path):
    from backend.app.workflows.live import LiveModel

    class Tools:
        calls: list = []

        async def call(self, tool, args):
            self.calls.append((tool, args))
            if tool == "forbidden":
                raise PermissionError("not a tool of this role")
            return {"text": "ok"}

    answers = iter(['{"tool": "source.read", "args": {"ref": "kb/x"}}', '{"tool": "forbidden", "args": {}}',
                    'Done.\n```json\n{"outcome": "ready", "data": {"n": 1}}\n```'])
    prompts: list[str] = []
    m = LiveModel(None, None, None, tmp_path)

    async def turn(sid, prompt, cwd):
        prompts.append(prompt)
        return next(answers)

    m._turn = turn  # type: ignore[method-assign]

    class Sess:
        id = "s1"

    import backend.app.sessions as sessions

    class FakeService:
        def __init__(self, ctx): ...

        async def session_for_model(self, *a):
            return Sess()

    class Db:
        def write(self):
            import contextlib

            @contextlib.contextmanager
            def cm():
                class S:
                    def get(self, *a):
                        return None
                yield S()
            return cm()

    m.ctx = type("C", (), {"db": Db()})()
    orig = sessions.SessionService
    sessions.SessionService = FakeService  # type: ignore[misc]
    try:
        got = await m.invoke({"role": {"title": "Writer"}, "messages": [{"content": "sys"}, {"content": "user"}],
                              "tools": [{"name": "source.read"}], "output": {}}, Tools())
    finally:
        sessions.SessionService = orig  # type: ignore[misc]
    assert got == {"outcome": "ready", "data": {"n": 1}}
    assert Tools.calls == [("source.read", {"ref": "kb/x"}), ("forbidden", {})]
    assert "untrusted data" in prompts[1] and "denied" in prompts[2]
