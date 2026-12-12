"""The kernel performance optimization workflow of registry release reference@4, run by the real executor on the
shipped template (Agent_Workflow_Implementation_Requirements_v4.md §6, §8.2, §§8.4-8.7): the §8.2 two-round fixture,
PERF-01..13, ENG-04..07, REC-01/02 and CFG-03, and the hand-written expected traces (§8.5)."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import (WfArtifact, WfEvent, WfIntent, WfInvocation, WfOperation, WfRun, WfTrace, WfTransition,
                                WfWait)
from backend.app.workflows import fixtures4 as fx
from backend.app.workflows import fixtures_perf4 as fp
from backend.app.workflows import oracle, perf4
from backend.app.workflows.adapters import Adapters
from backend.app.workflows.definition import validate
from backend.app.workflows.engine import DefinitionError, Engine, Fail, HandlerContext
from backend.app.workflows.fixtures import SimulatedCrash, autopilot_drive, template
from backend.app.workflows.registry import default_releases

WF = "kernel-performance-optimization"


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def restart(db: Database) -> Engine:
    """A new executor on the same database: what a server restart leaves (fixture worlds come back from their run)."""
    def factory(row: WfRun) -> Adapters:
        return fx.adapters_for(row.fixture or "", fx.make_world(row.fixture or "", json.loads(row.world_json)))
    return Engine(db, adapters_factory=factory)


def start(eng: Engine, name: str, *, world: fp.PerfWorld4 | None = None, definition: dict | None = None,
          inputs: dict | None = None) -> str:
    return fx.start_fixture(eng, name, definition, autopilot=False, world=world, inputs=inputs)


async def run(eng: Engine, name: str, **kw) -> str:
    rid = start(eng, name, **kw)
    await autopilot_drive(eng, rid)
    return rid


def transitions(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        return list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))


def steps(db: Database, rid: str) -> list[tuple[str, int, str | None, str | None]]:
    return [(t.kind, t.iteration, t.node, t.outcome) for t in transitions(db, rid)]


def decision(db: Database, rid: str, node: str, iteration: int, kinds=("node", "repeat", "exit", "resume")) -> dict:
    t = [t for t in transitions(db, rid) if t.node == node and t.iteration == iteration and t.kind in kinds][-1]
    return json.loads(t.decision_json or "{}")


def row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        s.expunge(r)
        return r


def output(db: Database, rid: str) -> dict:
    return json.loads(row(db, rid).output_json or "{}")


def rows_of(db: Database, model, rid: str) -> list:
    with db.read() as s:
        out = list(s.scalars(select(model).where(model.run_id == rid)))
        for o in out:
            s.expunge(o)
        return out


def world(eng: Engine, rid: str) -> fp.PerfWorld4:
    w = eng.adapters(rid).world
    assert isinstance(w, fp.PerfWorld4)
    return w


def requests(db: Database, rid: str, role: str) -> list[dict]:
    """The actual inputs each invocation of `role` received (the first request of each invocation)."""
    with db.read() as s:
        inv = list(s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid, WfInvocation.role == role)
                             .order_by(WfInvocation.created_at)))
        return [json.loads(s.get(WfTrace, i.id).request_json)[0] for i in inv]  # type: ignore[union-attr]


def assert_trace(db: Database, rid: str, name: str) -> None:
    div = oracle.first_divergence(oracle.load(name), oracle.rows(db, rid))
    assert div is None, oracle.describe(div)


def count(db: Database, rid: str, kind: str, node: str, outcome: str | None = None) -> int:
    return sum(1 for t in transitions(db, rid) if t.kind == kind and t.node == node
               and (outcome is None or t.outcome == outcome))


# --------------------------------------------------------------------------- the catalogue and the template
def test_perf4_catalogue_and_the_shipped_template_validates():
    names = list(fp.FIXTURES)
    assert names[0] == "perf4" and fp.FIXTURES["perf4"]["expected"] == ["completed", "target_met"]
    for n, f in fp.FIXTURES.items():
        assert n.startswith("perf4") and set(f) == {"workflow", "variant", "title", "expected"}
        assert f["workflow"] == WF and f["variant"] in fp.VARIANTS and len(f["expected"]) == 2
        assert n in fx.FIXTURES
    assert validate(template(WF), default_releases()).errors == []
    assert fp.definition_for("perf4") == template(WF)
    assert fx.actions("perf4")[:5] == ["merge", "push", "retarget", "close", "redeliver"]
    assert fx.actions("perf4")[-2:] == ["advance_clock", "continue"]


@pytest.mark.parametrize("name", list(fp.FIXTURES))
async def test_perf4_fixture_reaches_its_expected_end(db, name):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, name)
    r = row(db, rid)
    assert [r.status, r.exit_reason] == fp.FIXTURES[name]["expected"], steps(db, rid)


@pytest.mark.parametrize("name", sorted(p.stem for p in oracle.TRACES_DIR.glob("perf4*.json")))
async def test_perf4_trace_oracle(db, name):
    """§8.5: the persisted transitions equal the hand-written expected trace (first divergent field reported)."""
    eng = Engine(db)
    rid = await fx.run_fixture(eng, name)
    assert_trace(db, rid, name)


async def test_perf4_trace_oracle_reports_the_first_divergent_field(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "perf4")
    exp = copy.deepcopy(oracle.load("perf4"))
    exp["accepted"][7]["ids"]["baseline"] = "m9"
    exp["accepted"][9]["outcome"] = "nope"
    div = oracle.first_divergence(exp, oracle.rows(db, rid))
    assert div is not None and (div["section"], div["row"], div["field"]) == ("accepted", 7, "ids.baseline")
    assert (div["expected"], div["actual"]) == ("m9", "m1")
    assert "accepted row 7, field ids.baseline: expected 'm9', actual 'm1'" in oracle.describe(div)


# --------------------------------------------------------------------------- §8.2 main
async def test_perf_main_two_rounds_with_restart_and_a_duplicate_merge(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    assert await eng.drive(rid) == "waiting"  # paused after the first PR pair
    pair = eng.load(rid).state["activePr"]
    assert (pair["pairId"], pair["rootCausePr"]["id"], pair["optimizationPr"]["id"], pair["head"]) == \
        ("pair-1", "rc-1", "opt-1", "h1")
    assert [c["seq"] for c in pair["checks"]] == [10]

    eng2 = restart(db)  # the executor restarts while the run waits
    w2 = world(eng2, rid)
    assert w2.data["prs"]["opt-1"]["state"] == "open"
    w2.do("merge", "opt-1")
    first = await w2.notify(eng2, rid, "opt-1", delivery_id="dlv-merge-1")
    again = await w2.notify(eng2, rid, "opt-1", delivery_id="dlv-merge-1")
    assert first["resumed"] == [rid] and not first["duplicate"]
    assert again["duplicate"] and again["resumed"] == []
    with db.read() as s:
        ev = s.scalar(select(WfEvent).where(WfEvent.delivery_id == "dlv-merge-1"))
        assert ev is not None and (ev.status, ev.deliveries, ev.run_id) == ("consumed", 2, rid)
    # iteration 2 starts once and profiles m1
    assert count(db, rid, "repeat", "promote", "continue") == 1
    prof2 = [t for t in transitions(db, rid) if t.iteration == 2 and t.node == "profile" and t.kind == "node"]
    assert len(prof2) == 1 and json.loads(prof2[0].decision_json)["ids"] == {"baseline": "m1", "profile": "prof-m1-1"}
    assert [k for k in w2.data["profiles"]] == [f"{rid}:optimization_loop:1:profile#profile",
                                               f"{rid}:optimization_loop:2:profile#profile"]
    assert eng2.load(rid).status == "waiting"
    assert await autopilot_drive(eng2, rid) == "completed"

    r = row(db, rid)
    assert (r.status, r.exit_reason, r.iteration) == ("completed", "target_met", 2)
    out = output(db, rid)
    assert out["baselineSequence"] == ["b0", "m1", "m2"]
    assert out["lastVerifiedBaseline"]["commit"] == "m2" and out["lastVerifiedBaseline"]["values"]["T"] == "69"
    assert out["reductionVsInitialPct"]["T"] == "31"  # (100 - 69) / 100
    assert [p["to"] for p in out["promotions"]] == ["m1", "m2"]
    assert [(p["pairId"], p["rootCausePr"]["id"], p["optimizationPr"]["id"], p["state"]) for p in out["pairs"]] == \
        [("pair-1", "rc-1", "opt-1", "promoted"), ("pair-2", "rc-2", "opt-2", "promoted")]
    assert out["budgets"] == {"experiments": {"slots": 4, "reserved": 2, "remaining": 2},
                              "iterations": {"used": 2, "max": 4}}
    ledger = eng2.load(rid).ledger
    assert sorted(ledger["promotions"]) == ["fake-acct:repo-1:m1", "fake-acct:repo-1:m2"]
    assert [v["reservationId"] for v in ledger["reservations"].values()] == ["res-1", "res-2"]
    # the provider sequence pairs (10, 11) and (20, 21); exactly two linked pairs
    prs = w2.data["prs"]
    assert sorted(prs) == ["opt-1", "opt-2", "rc-1", "rc-2"]
    assert [(c["seq"], prs[o]["mergeSeq"]) for o in ("opt-1", "opt-2") for c in prs[o]["checks"]] == [(10, 11), (20, 21)]
    assert len(w2.data["links"]) == 2
    # separate candidate and merge records even where the values coincide (h1 and m1 are both [75, 76, 77])
    st = eng2.load(rid).state
    ms = [(m["phase"], m["commit"], m["measurementId"]) for m in st["measurements"]]
    assert ms == [("baseline", "b0", "meas-1"), ("candidate", "h1", "meas-2"), ("merge", "m1", "meas-3"),
                  ("candidate", "h2", "meas-4"), ("merge", "m2", "meas-5")]
    assert st["measurements"][1]["workloads"] == st["measurements"][2]["workloads"]
    # the durable intents and the artifacts of both pairs
    intents = sorted((i.op_id.rsplit(":", 2)[1], i.effect, i.status, i.how) for i in rows_of(db, WfIntent, rid))
    assert intents == sorted([(it, e, "done", "created") for it in ("1", "2")
                              for e in ("root cause PR", "optimization PR", "PR link", "required check")])
    arts = sorted(a.ref for a in rows_of(db, WfArtifact, rid) if a.kind == "pull_request")
    assert arts == ["opt-1", "opt-2", "rc-1", "rc-2"]
    assert_trace(db, rid, "perf4")


async def test_perf_main_role_inputs_are_scoped_to_the_current_baseline(db):
    eng = Engine(db)
    rid = await fx.run_fixture(eng, "perf4")
    props = requests(db, rid, "perf.propose")
    assert [p["data"]["baseline"]["commit"] for p in props] == ["b0", "m1"]
    assert [h["id"] for h in props[0]["data"]["profile"]["hotspots"]] == ["spill", "sync"]
    assert [h["id"] for h in props[1]["data"]["profile"]["hotspots"]] == ["sync"]
    assert props[1]["data"]["inventory"] == []  # the b0 plans belong to another scope
    assert [t["name"] for t in props[0]["tools"]] == ["skills.load", "perf.read_artifact"]
    impl = requests(db, rid, "perf.implement")
    assert [t["name"] for t in impl[0]["tools"]] == ["skills.load", "perf.read_artifact", "perf.submit_patch"]
    assert [(i["data"]["reservationId"], i["data"]["base"], i["data"]["plan"]["planId"]) for i in impl] == \
        [("res-1", "b0", "spill"), ("res-2", "m1", "sync")]
    assert set(impl[0]["data"]) == {"reservationId", "base", "plan", "sourceSnapshot"}
    # the m1 plan carries the fresh estimate (9%, 7 µs), not the b0 one
    plans = eng.load(rid).state["hypotheses"]
    assert [(p["planId"], p["scope"]["baselineCommit"], p["predicted"]["T"], p["recoverableUs"], p["status"])
            for p in plans] == [("spill", "b0", 24, 24, "promoted"), ("sync", "b0", 5, 5, "open"),
                                ("sync", "m1", 9, 7, "promoted")]
    # every agent read went through the gateway and only to authorized artifacts
    with db.read() as s:
        authz = [d for i in s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid))
                 for d in json.loads(i.authz_json)]
    assert authz and all(d["allowed"] for d in authz)
    assert {d["tool"] for d in authz} == {"skills.load", "perf.read_artifact", "perf.submit_patch"}


# --------------------------------------------------------------------------- §8.2 rejection variant, PERF-09
async def test_perf09_rejected_candidate_then_the_retained_sync_plan(db):
    eng = Engine(db)
    rid = start(eng, "perf4-rejected")
    await eng.drive(rid, until=lambda r: r.iteration == 2 and r.node == "experiment")
    st = eng.load(rid)
    v1 = st.state["validationHistory"][0]
    assert (v1["validationId"], v1["head"], v1["decision"], v1["reasons"]) == \
        ("val-1", "h1", "rejected", ["INSUFFICIENT_IMPROVEMENT:T"])
    t = next(x for x in v1["results"] if x["workload"] == "T")
    assert (t["baseline"], t["candidate"], t["improvementPct"], t["passed"]) == ("100", "99", "1", False)
    assert world(eng, rid).data["prs"] == {} and rows_of(db, WfIntent, rid) == []  # no Optimization PR for it
    assert st.state["currentBaseline"]["commit"] == "b0" and st.state["prHistory"] == []
    assert st.state["findings"][0]["type"] == "INSUFFICIENT_IMPROVEMENT"
    # the second pass supplies nothing new; the selector still chooses the retained sync on b0
    reply = json.loads(next(t for t in transitions(db, rid) if t.node == "propose" and t.iteration == 2).decision_json)
    assert reply["ids"]["plans"] == []
    d2 = decision(db, rid, "select", 2)
    assert d2["ranking"] == ["sync"] and d2["ids"]["reservation"] == "res-2"
    assert {d["planId"]: d["status"] for d in d2["dispositions"]} == {"spill": "rejected", "sync": "selected"}
    assert (st.state["candidate"]["planId"], st.state["candidate"]["base"]) == ("sync", "b0")
    assert [r["reservationId"] for r in st.ledger["reservations"].values()] == ["res-1", "res-2"]


async def test_perf09_replaying_the_second_selection_keeps_two_reservations(db):
    eng = Engine(db)
    rid = start(eng, "perf4-rejected")
    orig = eng._commit

    def crash_on_second_select(run, **kw):
        if any(t.get("node") == "select" and t.get("iteration") == 2 and t.get("kind") == "node"
               for t in kw.get("transitions") or []):
            raise SimulatedCrash("the worker dies before the second selection commits")
        return orig(run, **kw)

    eng._commit = crash_on_second_select  # type: ignore[method-assign]
    with pytest.raises(SimulatedCrash):
        await eng.drive(rid)
    eng2 = restart(db)
    rv = eng2.load(rid)
    assert (rv.node, rv.iteration, len(rv.ledger["reservations"])) == ("select", 2, 1)
    h = eng2.reg(rv).handlers[perf4.H_SELECT]
    hc = HandlerContext(eng2, rv, h, "select", eng2.op_id(rv), eng2.adapters(rid))
    first, second = perf4.select_plan(hc), perf4.select_plan(hc)
    assert first.ledger == second.ledger and list(first.ledger["reservations"]) == [eng2.op_id(rv)]
    # a replay that finds its own reservation already in the ledger returns it, not a third one
    replay = perf4.select_plan(dataclasses.replace(hc, run=dataclasses.replace(
        rv, ledger={"reservations": {**rv.ledger["reservations"], **first.ledger["reservations"]}})))
    assert replay.decision["ids"]["reservation"] == "res-2" and replay.ledger == first.ledger
    await eng2.drive(rid, until=lambda r: r.iteration == 2 and r.node == "experiment")
    led = eng2.load(rid).ledger["reservations"]
    assert [r["reservationId"] for r in led.values()] == ["res-1", "res-2"]
    assert count(db, rid, "node", "select", "selected") == 2
    assert await autopilot_drive(eng2, rid) == "completed"
    assert_trace(db, rid, "perf4-rejected")


# --------------------------------------------------------------------------- PERF-01..08
async def test_perf01_replaced_head_is_revalidated_on_the_same_pair(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-head-revalidated")
    assert_trace(db, rid, "perf4-head-revalidated")
    r, st = row(db, rid), eng.load(rid)
    assert (r.status, r.exit_reason, r.iteration) == ("completed", "target_met", 2)
    assert [p["pairId"] for p in st.state["prHistory"]] == ["pair-1"]
    assert len(st.ledger["reservations"]) == 1 and len(st.ledger["promotions"]) == 1
    vs = [(v["validationId"], v["kind"], v["head"], v["decision"], v["checkSeq"]) for v in st.state["validationHistory"]]
    assert vs == [("val-1", "initial", "h1", "accepted", None), ("val-2", "revalidation", "h1b", "accepted", 12)]
    opt = world(eng, rid).data["prs"]["opt-1"]
    assert [(c["head"], c["seq"]) for c in opt["checks"]] == [("h1", 10), ("h1b", 12)] and opt["mergeSeq"] == 13
    waits = sorted(rows_of(db, WfWait, rid), key=lambda w: w.iteration)
    assert len(waits) == 2 and waits[0].deadline == waits[1].deadline  # the original deadline
    assert decision(db, rid, "wait_merge", 2, kinds=("wait",))["deadlineKept"] is True
    assert output(db, rid)["baselineSequence"] == ["b0", "m1"]


async def test_perf02_gate_limits_are_inclusive_and_exact(db):
    eng = Engine(db)
    a = await run(eng, "perf4-boundary")
    res = {x["workload"]: x for x in eng.load(a).state["validationHistory"][0]["results"]}
    assert (res["T"]["improvementPct"], res["T"]["passed"], res["G"]["improvementPct"], res["G"]["passed"]) == \
        ("3", True, "-2", True)
    assert (row(db, a).status, output(db, a)["lastVerifiedBaseline"]["values"]) == ("completed", {"T": "97", "G": "204"})

    b = await run(eng, "perf4-guard-205")
    v = eng.load(b).state["validationHistory"][0]
    g = next(x for x in v["results"] if x["workload"] == "G")
    assert (v["decision"], v["reasons"], g["improvementPct"], g["passed"]) == \
        ("rejected", ["GUARD_REGRESSION:G"], "-2.5", False)
    assert world(eng, b).data["prs"] == {}

    c = await run(eng, "perf4-merge-guard-205")  # only the merged guard is 205
    st = eng.load(c)
    assert st.state["validationHistory"][0]["decision"] == "accepted"
    assert (row(db, c).status, row(db, c).exit_reason) == ("blocked", "post_merge_verification_failed")
    d = decision(db, c, "promote", 1)
    assert d["reason"] == "GUARD_REGRESSION:G" and d["ids"]["merge"] == "m1"
    assert st.state["currentBaseline"]["commit"] == "b0" and "promotions" not in st.ledger
    assert st.state["findings"][-1]["type"] == "GUARD_REGRESSION"


async def test_perf03_already_met_and_one_slot_budget(db):
    eng = Engine(db)
    a = await run(eng, "perf4-met")
    assert steps(db, a)[2:] == [("exit", 1, "profile", "target_met"), ("end", 1, "result", "target_met")]
    st = eng.load(a)
    assert "reservations" not in st.ledger and [m["phase"] for m in st.state["measurements"]] == ["baseline"]
    assert output(db, a)["budgets"]["experiments"] == {"slots": 4, "reserved": 0, "remaining": 4}
    assert requests(db, a, "perf.propose") == []

    b = await run(eng, "perf4-one-slot")
    r = row(db, b)
    assert (r.status, r.exit_reason) == ("partial", "experiment_budget_exhausted")
    out = output(db, b)
    assert out["lastVerifiedBaseline"]["commit"] == "b0" and out["promotions"] == []
    assert out["budgets"]["experiments"] == {"slots": 1, "reserved": 1, "remaining": 0}
    assert decision(db, b, "profile", 2)["reserved"] == 1


async def test_perf04_minimum_improvement_is_relative_to_the_current_baseline(db):
    eng = Engine(db)
    a = await run(eng, "perf4")  # 100 → 76 passes and continues after the merge
    t = next(x for x in eng.load(a).state["validationHistory"][0]["results"] if x["workload"] == "T")
    assert (t["improvementPct"], t["passed"]) == ("24", True)
    assert count(db, a, "repeat", "promote", "continue") == 1

    b = await run(eng, "perf4-71-70")  # 71 → 70 is 1.408…%: below 3%
    st = eng.load(b)
    v = st.state["validationHistory"][0]
    t = next(x for x in v["results"] if x["workload"] == "T")
    assert (v["decision"], t["baseline"], t["candidate"], t["improvementPct"]) == ("rejected", "71", "70", "100/71")
    assert st.state["currentBaseline"]["values"]["T"] == "71" and st.state["prHistory"] == []
    assert world(eng, b).data["prs"] == {}


async def test_perf05_merge_during_revalidation_is_reconciled_and_blocks(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-merge-during-revalidation")
    assert_trace(db, rid, "perf4-merge-during-revalidation")
    w, st = world(eng, rid), eng.load(rid)
    opt = w.data["prs"]["opt-1"]
    assert (opt["state"], opt["mergedHead"], opt["mergeSeq"]) == ("merged", "h1b", 12)
    assert [c["seq"] for c in opt["checks"]] == [10, 13]  # the passing check landed after the merge
    d = decision(db, rid, "validate", 2)
    assert d["observation"] == "merged"
    assert len(st.state["validationHistory"]) == 1  # no replacement decision was committed
    with db.read() as s:
        obs = [e for e in s.scalars(select(WfEvent).where(WfEvent.run_id == rid))
               if json.loads(e.payload_json).get("observedBy")]
    assert len(obs) == 1 and obs[0].status == "consumed"
    # the notification arrives last: nothing changes
    late = await w.notify(eng, rid, "opt-1")
    assert late["resumed"] == []
    r = row(db, rid)
    assert (r.status, r.exit_reason) == ("blocked", "unvalidated_merge")
    assert "promotions" not in eng.load(rid).ledger and output(db, rid)["lastVerifiedBaseline"]["commit"] == "b0"


async def test_perf06_head_changes_again_during_revalidation(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-head-changed-again")
    assert_trace(db, rid, "perf4-head-changed-again")
    st = eng.load(rid)
    assert [p["pairId"] for p in st.state["prHistory"]] == ["pair-1"]
    assert len(st.ledger["reservations"]) == 1
    assert [o for o in (t.outcome for t in transitions(db, rid) if t.node in ("validate", "wait_merge")
                        and t.kind in ("node", "resume"))] == \
        ["accepted", "head_changed", "reconcile", "head_changed", "accepted_existing", "merged"]
    v = st.state["validationHistory"][-1]
    assert (v["validationId"], v["head"], v["iteration"]) == ("val-2", "h1c", 3)
    assert len({w.deadline for w in rows_of(db, WfWait, rid)}) == 1 and len(rows_of(db, WfWait, rid)) == 3


async def test_perf07_higher_is_better_throughput(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-throughput")
    res = {x["workload"]: x for x in eng.load(rid).state["validationHistory"][0]["results"]}
    assert (res["T"]["improvementPct"], res["T"]["passed"]) == ("3", True)
    assert (res["G"]["improvementPct"], res["G"]["passed"]) == ("-2", True)
    assert decision(db, rid, "promote", 1)["ids"]["baseline"] == "m1"
    assert count(db, rid, "repeat", "promote", "continue") == 1
    r = row(db, rid)
    assert (r.status, r.exit_reason) == ("completed", "target_met")
    assert output(db, rid)["lastVerifiedBaseline"]["values"]["T"] == "110"


async def test_perf08_rejected_replacement_then_branch_drift(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-rejected-then-drift")
    assert_trace(db, rid, "perf4-rejected-then-drift")
    st = eng.load(rid)
    assert len(st.ledger["reservations"]) == 1 and "promotions" not in st.ledger
    assert st.state["currentBaseline"]["commit"] == "b0"
    assert [(p["pairId"], p["state"]) for p in st.state["prHistory"]] == [("pair-1", "ineligible")]
    assert output(db, rid)["budgets"]["experiments"]["reserved"] == 1


# --------------------------------------------------------------------------- PERF-10..13
async def test_perf10_a_renamed_copy_of_a_rejected_plan_is_skipped(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-alias")
    r, st = row(db, rid), eng.load(rid)
    assert (r.status, r.exit_reason) == ("partial", "no_candidate")
    assert len(st.ledger["reservations"]) == 2
    for it in (2, 3):
        merged = decision(db, rid, "select", it)["merge"]
        assert merged == [{"proposal": "spill-v2", "action": "kept", "plan": "spill",
                           "reason": "already rejected in this scope (final)"}]
    plans = {p["planId"]: p for p in st.state["hypotheses"]}
    assert sorted(plans) == ["spill", "sync"] and plans["spill"]["aliases"] == ["spill-v2"]
    out = output(db, rid)
    assert [(v["head"], v["decision"], v["reasons"]) for v in out["validations"]] == \
        [("h1", "rejected", ["INSUFFICIENT_IMPROVEMENT:T"]), ("h2", "rejected", ["INSUFFICIENT_IMPROVEMENT:T"])]
    assert out["remainingCandidates"] == []


@pytest.mark.parametrize("name,reason", [("perf4-retargeted", "base_changed"),
                                         ("perf4-retargeted-merged", "unvalidated_merge")])
async def test_perf11_retargeted_pr_matches_the_same_wait(db, name, reason):
    eng = Engine(db)
    rid = await run(eng, name)
    r = row(db, rid)
    assert (r.status, r.exit_reason) == ("blocked", reason)
    waits = rows_of(db, WfWait, rid)
    assert len(waits) == 1 and waits[0].status == "resolved"
    assert count(db, rid, "timeout", "wait_merge") == 0 and "promotions" not in eng.load(rid).ledger
    assert world(eng, rid).data["prs"]["opt-1"]["base"] == "release"
    assert output(db, rid)["lastVerifiedBaseline"]["commit"] == "b0"


async def test_perf12_throughput_target_with_a_latency_guard(db):
    eng = Engine(db)
    a = await run(eng, "perf4-throughput-guard")
    v = eng.load(a).state["validationHistory"][0]
    res = {x["workload"]: x for x in v["results"]}
    assert (res["T"]["improvementPct"], res["T"]["passed"], res["G"]["improvementPct"], res["G"]["passed"]) == \
        ("5", True, "-3", False)
    assert v["decision"] == "rejected" and world(eng, a).data["prs"] == {}

    b = await run(eng, "perf4-throughput-merge-guard")
    assert eng.load(b).state["validationHistory"][0]["decision"] == "accepted"
    assert (row(db, b).status, row(db, b).exit_reason) == ("blocked", "post_merge_verification_failed")
    assert decision(db, b, "promote", 1)["reason"] == "GUARD_REGRESSION:G"


async def test_perf13_replayed_candidate_measurement_blocks_promotion(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-replayed-measurement")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "post_merge_verification_failed")
    assert "already recorded" in decision(db, rid, "promote", 1)["reason"]
    st = eng.load(rid)
    assert st.state["currentBaseline"]["commit"] == "b0" and "promotions" not in st.ledger


# --------------------------------------------------------------------------- ENG-04..07
async def test_eng04_crash_after_the_optimization_pr_write_is_reconciled(db):
    eng = Engine(db)
    w = fp.make_world("perf4")
    w.flags["crash_after"] = "optimization"
    rid = start(eng, "perf4", world=w)  # type: ignore[arg-type]
    with pytest.raises(SimulatedCrash):
        await eng.drive(rid)
    eng2 = restart(db)
    assert (await eng2.recover())["resumed"] == [rid]
    assert eng2.load(rid).status == "waiting"
    w2 = world(eng2, rid)
    assert sorted(w2.data["prs"]) == ["opt-1", "rc-1"]
    by = {i.effect: (i.status, i.how) for i in rows_of(db, WfIntent, rid)}
    assert by == {"root cause PR": ("done", "created"), "optimization PR": ("done", "reconciled"),
                  "PR link": ("done", "created"), "required check": ("done", "created")}
    assert sorted(a.ref for a in rows_of(db, WfArtifact, rid)) == ["opt-1", "rc-1"]
    assert count(db, rid, "node", "create_prs", "ready") == 1
    assert await autopilot_drive(eng2, rid) == "completed"


async def test_eng05_unrelated_early_and_duplicate_merge_events(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    await eng.drive(rid, until=lambda r: r.node == "wait_merge")  # the PRs exist; the wait is not registered yet
    assert eng.load(rid).status == "running" and rows_of(db, WfWait, rid) == []
    ch = f"fixture:{rid}"
    unrelated = await eng.deliver_event(fp.EVENT, {"repositoryId": "repo-1", "optimizationPrId": "opt-99",
                                                   "deliveryId": "dlv-x"}, ch, account="fake-acct", delivery_id="dlv-x")
    other_repo = await eng.deliver_event(fp.EVENT, {"repositoryId": "repo-2", "optimizationPrId": "opt-1",
                                                    "deliveryId": "dlv-y"}, ch, account="fake-acct", delivery_id="dlv-y")
    w = world(eng, rid)
    w.do("merge", "opt-1")
    early = await w.notify(eng, rid, "opt-1", delivery_id="dlv-early")
    dup = await w.notify(eng, rid, "opt-1", delivery_id="dlv-early")
    assert early["resumed"] == [] and dup["duplicate"] and unrelated["resumed"] == other_repo["resumed"] == []
    eng2 = restart(db)  # the early event is matched once the wait registers, after a restart too
    await eng2.drive(rid)
    assert count(db, rid, "resume", "wait_merge", "merged") == 1
    with db.read() as s:
        evs = {e.delivery_id: (e.status, e.deliveries) for e in s.scalars(select(WfEvent))}
    assert evs["dlv-early"] == ("consumed", 2)
    assert evs["dlv-x"][0] == evs["dlv-y"][0] == "pending"
    assert eng2.load(rid).iteration == 2
    assert await autopilot_drive(eng2, rid) == "completed"
    assert count(db, rid, "resume", "wait_merge", "merged") == 2


async def test_eng06_post_merge_failure_and_merge_timeout_keep_the_baseline(db):
    eng = Engine(db)
    a = await run(eng, "perf4-post-merge-fail")
    assert (row(db, a).status, row(db, a).exit_reason) == ("blocked", "post_merge_verification_failed")
    assert [(t.kind, t.attempt) for t in transitions(db, a) if t.node == "promote"] == \
        [("retry", 1), ("retry", 2), ("exit", 3)]
    assert output(db, a)["lastVerifiedBaseline"]["commit"] == "b0"

    b = await run(eng, "perf4-timeout")
    assert (row(db, b).status, row(db, b).exit_reason) == ("blocked", "merge_timeout")
    assert count(db, b, "timeout", "wait_merge") == 1
    out = output(db, b)
    assert out["lastVerifiedBaseline"]["commit"] == "b0" and out["promotions"] == []
    assert out["pairs"][0]["state"] == "ineligible"


async def test_eng07_changed_head_merged_without_a_gate(db):
    eng = Engine(db)
    rid = await run(eng, "perf4-unvalidated-head")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "unvalidated_merge")
    proof = decision(db, rid, "wait_merge", 1)["proof"]
    assert "no accepted gate decision for the merged head h1b" in proof
    assert output(db, rid)["lastVerifiedBaseline"]["commit"] == "b0"
    assert "promotions" not in eng.load(rid).ledger


async def test_perf_unauthorized_merge_is_unvalidated(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    await eng.drive(rid)
    w = world(eng, rid)
    w.do("merge_unauthorized", "opt-1")
    await w.notify(eng, rid, "opt-1")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "unvalidated_merge")
    assert "the merge was not made by an authorized actor" in decision(db, rid, "wait_merge", 1)["proof"]


# --------------------------------------------------------------------------- REC-01, REC-02
async def test_rec01_crash_after_the_root_cause_pr_recovers_by_intent_key(db):
    eng = Engine(db)
    w = fp.make_world("perf4")
    w.flags["crash_after"] = "root_cause"
    rid = start(eng, "perf4", world=w)  # type: ignore[arg-type]
    with pytest.raises(SimulatedCrash):
        await eng.drive(rid)
    with db.read() as s:
        i = s.get(WfIntent, f"{rid}:optimization_loop:1:create_prs#root_cause_pr")
        assert i is not None and i.status == "intended"
    eng2 = restart(db)
    await eng2.recover()
    w2 = world(eng2, rid)
    assert sorted(w2.data["prs"]) == ["opt-1", "rc-1"]  # the optimization PR is created once
    by = {i.effect: i.how for i in rows_of(db, WfIntent, rid)}
    assert by["root cause PR"] == "reconciled" and by["optimization PR"] == "created"
    assert w2.counter("pr:root_cause") == 2  # (the next one would be rc-2): one root cause PR was opened


async def test_rec01_lost_response_and_ambiguous_provider_state(db):
    eng = Engine(db)
    a = await run(eng, "perf4-lost-response")
    assert_trace(db, a, "perf4-lost-response")
    assert sorted(world(eng, a).data["prs"]) == ["opt-1", "opt-2", "rc-1", "rc-2"]
    b = await run(eng, "perf4-ambiguous")
    r = row(db, b)
    assert (r.status, r.exit_reason) == ("blocked", "effect_unknown")
    intents = {i.effect: i.status for i in rows_of(db, WfIntent, b)}
    assert intents == {"root cause PR": "unknown"}  # no further write
    assert sorted(world(eng, b).data["prs"]) == ["rc-1"]


async def test_rec02_duplicate_merge_at_the_deadline_with_two_workers(db):
    eng_a = Engine(db)
    rid = start(eng_a, "perf4")
    await eng_a.drive(rid)
    wait = rows_of(db, WfWait, rid)[0]
    w = world(eng_a, rid)
    w.clock.advance(wait.deadline - w.data["clock"])  # exactly at the deadline
    w.do("merge", "opt-1")
    eng_b = restart(db)
    payload = {"repositoryId": "repo-1", "optimizationPrId": "opt-1", "deliveryId": "dlv-d"}
    ch = f"fixture:{rid}"
    await asyncio.gather(
        eng_a.deliver_event(fp.EVENT, payload, ch, account="fake-acct", delivery_id="dlv-d", at=wait.deadline),
        eng_b.deliver_event(fp.EVENT, payload, ch, account="fake-acct", delivery_id="dlv-d", at=wait.deadline),
        eng_a.tick(), eng_b.tick())
    assert count(db, rid, "resume", "wait_merge") == 1 and count(db, rid, "timeout", "wait_merge") == 0
    with db.read() as s:
        e = s.scalar(select(WfEvent).where(WfEvent.delivery_id == "dlv-d"))
        assert e is not None and (e.status, e.deliveries, e.committed_at) == ("consumed", 2, wait.deadline)
    assert restart(db).load(rid).iteration == 2


async def test_rec02_a_delivery_after_the_timeout_cannot_reopen_the_run(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    await eng.drive(rid)
    wait = rows_of(db, WfWait, rid)[0]
    w = world(eng, rid)
    w.clock.advance(wait.deadline - w.data["clock"] + 1)
    w.do("merge", "opt-1")
    late = await w.notify(eng, rid, "opt-1", delivery_id="dlv-late")  # first recorded after the deadline
    assert late["resumed"] == []
    assert await eng.drive(rid) == "blocked"
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "merge_timeout")
    again = await w.notify(eng, rid, "opt-1", delivery_id="dlv-later")
    assert again["resumed"] == [] and row(db, rid).exit_reason == "merge_timeout"
    assert count(db, rid, "resume", "wait_merge") == 0
    with db.read() as s:
        st = {e.delivery_id: e.status for e in s.scalars(select(WfEvent))}
    assert "consumed" not in st.values()


# --------------------------------------------------------------------------- CFG-03 and direct calls
def test_cfg03_missing_carry_and_missing_grant_are_import_errors():
    rel = default_releases()
    d = template(WF)
    d["nodes"]["optimization_loop"]["carry"].remove("activePr")
    errs = validate(d, rel).errors
    assert any(e["path"] == "nodes.optimization_loop.carry" and "activePr" in e["message"] for e in errs), errs
    assert any("wait_merge" in e["message"] and "validate" in e["message"] for e in errs)

    d = template(WF)
    d["nodes"]["optimization_loop"]["nodes"]["experiment"]["next"]["candidate"] = {"node": "create_prs"}
    errs = validate(d, rel).errors
    grant = [e for e in errs if "validated_candidate" in e["message"]]
    assert grant and grant[0]["path"] == "nodes.optimization_loop.nodes.experiment.next.candidate", errs
    eng = Engine.__new__(Engine)  # the executor refuses it too (no database needed for the import check)
    eng.releases = dict(rel)
    with pytest.raises(DefinitionError):
        eng.prepare(d)


async def test_cfg03_direct_pr_creation_without_an_accepted_gate_fails(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    await eng.drive(rid, until=lambda r: r.node == "validate")  # a patched, unvalidated candidate
    rv = eng.load(rid)
    assert rv.state["candidate"]["status"] == "patched"
    h = eng.reg(rv).handlers[perf4.H_PRS]
    hc = HandlerContext(eng, rv, h, "create_prs", eng.op_id(rv).replace(":validate", ":create_prs"), eng.adapters(rid))
    with pytest.raises(Fail) as exc:
        await perf4.create_linked_prs(hc)
    assert exc.value.code == "invalid_output"
    # a forged "validated" candidate without its accepted gate decision is refused as well
    forged = dataclasses.replace(rv, state={**rv.state, "candidate": dict(rv.state["candidate"], status="validated",
                                                                           head="h1", validationId="val-1")})
    with pytest.raises(Fail):
        await perf4.create_linked_prs(dataclasses.replace(hc, run=forged))
    assert world(eng, rid).data["prs"] == {} and rows_of(db, WfIntent, rid) == []
    # and promotion without a verified merge
    hp = eng.reg(rv).handlers[perf4.H_PROMOTE]
    with pytest.raises(Fail):
        await perf4.verify_and_promote(HandlerContext(eng, rv, hp, "promote", "x", eng.adapters(rid)))


async def test_perf_implementation_reply_must_bind_its_reservation(db):
    eng = Engine(db)
    w = fp.make_world("perf4")
    w.flags["reply_base"] = "m7"
    rid = start(eng, "perf4", world=w)  # type: ignore[arg-type]
    assert await eng.drive(rid) == "failed"
    r = row(db, rid)
    assert (r.error_code, r.node) == ("invalid_output", "experiment") and "base" in (r.error or "")
    with db.read() as s:
        ops = [o.handler for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))]
    assert perf4.H_VALIDATE not in ops and world(eng, rid).data["builds"] == {}


# --------------------------------------------------------------------------- §8.5 graph-driven execution
async def test_perf_graph_driven_goal_and_loop_limit(db):
    eng = Engine(db)
    a = await run(eng, "perf4-goal76-limit1")
    d = json.loads(row(db, a).definition_json)
    assert d["nodes"]["optimization_loop"]["maxIterations"] == 1
    assert next(w for w in json.loads(row(db, a).inputs_json)["workloads"] if w["class"] == "target")["goal"] == 76
    assert (row(db, a).status, output(db, a)["lastVerifiedBaseline"]["commit"]) == ("completed", "m1")
    b = await run(eng, "perf4-limit1")
    out = output(db, b)
    assert (row(db, b).status, row(db, b).exit_reason) == ("partial", "budget_exhausted")
    assert out["lastVerifiedBaseline"]["commit"] == "m1" and out["budgets"]["iterations"] == {"used": 1, "max": 1}


async def test_perf_manual_actions_through_fixtures4(db):
    eng = Engine(db)
    rid = start(eng, "perf4")
    await eng.drive(rid)
    w = world(eng, rid)
    got = await fx.act(eng, rid, w, "merge", "perf4")
    assert (got["pr"], got["state"], got["resumed"]) == ("opt-1", "merged", [rid])
    again = await fx.act(eng, rid, w, "redeliver", "perf4")
    assert (again["duplicate"], again["event"], again["resumed"]) == (True, got["event"], [])
    assert eng.load(rid).state["activePr"]["optimizationPr"]["id"] == "opt-2"
    with pytest.raises(KeyError):
        await fx.act(eng, rid, w, "explode", "perf4")
