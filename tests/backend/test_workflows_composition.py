"""Composition on the one scheduler (requirements V7, contracts/Composition.md parts I–L): the three-level reference
project of part K (CMP-02…CMP-04, OBS-01), cycles and sibling reuse (CMP-05), boundary diagnostics (CMP-06), restart
and duplicate returns (CMP-07, RUN-02), a wait inside one arm of a fork (CMP-08), private markers (CMP-09), pinned
child revisions and per-site adoption (CMP-10, AGT-04), depth, work and effect limits (CMP-11), one Skill per leaf
activation (AGT-01), a restricted child return (DAT-08), a capability revoked during a wait (RUN-03) and replay
(OBS-03). Synthetic data only: the release `composition-fixture@1` is test-only and has no external side effect."""

from __future__ import annotations

import copy
import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import (WfCharge, WfData, WfDefinition, WfEvent, WfIntent, WfInvocation, WfOperation, WfReturn,
                                WfRun, WfTrace, WfTransition, WfWait)
from backend.app.workflows.engine import DefinitionError, Engine
from backend.app.workflows.fixtures import SimulatedCrash
from backend.app.workflows.native import calls, catalogue, composition, dependencies, grammar

R = composition.RELEASE
GENERIC = catalogue.generic(R)
LEAF = "optimize/tune[1]/roundAgent → round-cycle/attempts[2]/build → candidate/implement"


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def restarted(db: Database, **kw) -> Engine:
    """Another process: a new engine whose adapters are rebuilt from each root's persisted fixture world."""
    return Engine(db, adapters_factory=lambda r: catalogue.adapters_for(
        r.fixture, catalogue.make_world(r.fixture, json.loads(r.world_json) if r.world_json else None)), **kw)


def store(eng: Engine, *ds: dict) -> None:
    for d in ds:
        dependencies.install(eng.db, eng.releases, eng.resolver, d, "import")


def runs(db: Database, wf: str | None = None) -> list[WfRun]:
    with db.read() as s:
        q = select(WfRun).order_by(WfRun.created_at, WfRun.call_key)
        return list(s.scalars(q.where(WfRun.wf_id == wf) if wf else q))


def row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        return r


def trs(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        return list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))


def values(db: Database, rid: str, did: str) -> list[tuple[int, object, str]]:
    with db.read() as s:
        return [(r.iteration, json.loads(r.value_json), r.source) for r in
                s.scalars(select(WfData).where(WfData.run_id == rid, WfData.data_id == did).order_by(WfData.seq))]


def world(db: Database, rid: str) -> dict:
    return json.loads(row(db, row(db, rid).root_id or rid).world_json or "{}")


def out(db: Database, rid: str) -> dict:
    return json.loads(row(db, rid).output_json or "{}")


def wf(wid: str, entry: str, data: dict, nodes: dict, returns=("completed",), revision: int = 1) -> dict:
    return {"schemaVersion": 4, "id": wid, "revision": revision, "registry": R, "entry": entry, "returns": list(returns),
            "data": data, "nodes": nodes}


LAT = {"latency": {"type": "LatencyUs", "input": "latencyUs"}, "final": {"type": "LatencyUs"}}


def done(src: str) -> dict:
    return {"kind": "end", "handler": "demo.done", "in": {"latency": src}, "out": {"final": "final"}}


def call(wid: str, ins: dict, outs: dict, nxt: str, revision: int = 1) -> dict:
    return {"kind": "workflowAgent", "workflow": {"id": wid, "revision": revision}, "in": ins, "out": outs,
            "next": {"completed": {"node": nxt}}}


def copy_child(revision: int = 1) -> dict:
    return wf("copy-child", "copy", {**LAT, "copied": {"type": "LatencyUs"}}, {
        "copy": {"kind": "task", "handler": "demo.copy", "in": {"latency": "latency"}, "out": {"latency": "copied"},
                 "next": {"done": {"node": "done"}}},
        "done": done("copied" if revision == 1 else "latency")}, revision=revision)


def approval_child() -> dict:
    return wf("approval", "hold", {**LAT, "ticket": {"type": "Ticket", "input": "ticket"}, "approver": {"type": "Ticket"}}, {
        "hold": {"kind": "wait", "handler": "demo.hold", "in": {"ticket": "ticket"}, "out": {"approver": "approver"},
                 "next": {"approved": {"node": "done"}, "timeout": {"node": "done"}}},
        "done": done("latency")})


def fan(a: tuple[str, int] = ("approval", 1), b: tuple[str, int] = ("copy-child", 1)) -> dict:
    """A Fork whose two arms each call a child; the Join reads both public results."""
    ins_a = {"latencyUs": "latency", "ticket": "ticket"} if a[0] == "approval" else {"latencyUs": "latency"}
    return wf("fan", "fork", {**LAT, "ticket": {"type": "Ticket", "input": "ticket"}, "opened": {"type": "ArmList"},
                              "arms": {"type": "ArmList"}, "aFinal": {"type": "LatencyUs"}, "bFinal": {"type": "LatencyUs"}}, {
        "fork": {"kind": "fork", "arms": [{"id": "a", "node": "callA"}, {"id": "b", "node": "callB"}],
                 "out": {"openedArms": "opened"}, "join": "join"},
        "callA": call(a[0], ins_a, {"final": "aFinal"}, "join", a[1]),
        "callB": call(b[0], {"latencyUs": "latency"}, {"final": "bFinal"}, "join", b[1]),
        "join": {"kind": "join", "fork": "fork", "in": {"a": "aFinal", "b": "bFinal"}, "out": {"completedArms": "arms"},
                 "next": {"done": {"node": "done"}}},
        "done": done("bFinal")})


FAN_IN = {"latencyUs": 5, "ticket": "T-1"}


async def run_generic(eng: Engine, d: dict, inputs: dict, **world) -> str:
    w = catalogue.make_world(GENERIC)
    w.data.update(world)
    return await catalogue.run_fixture(eng, GENERIC, d, inputs=inputs, world=w)


# =========================================================================== CMP-02 / OBS-01 the reference project
async def test_cmp02_the_three_level_project_matches_part_k(db):
    eng = Engine(db)
    rid = await catalogue.run_fixture(eng, "optimize-default")
    r = row(db, rid)
    assert (r.status, r.exit_reason, r.depth, r.root_id, r.parent_id) == ("completed", "target_met", 1, rid, None)
    assert out(db, rid)["outputs"] == {"final": 69, "status": "completed"}
    # one root, two Round invocations, three Candidate invocations, each with its full lexical path
    rounds, cands = runs(db, "round-cycle"), runs(db, "candidate")
    assert [x.call_path for x in rounds] == ["optimize/tune[1]/roundAgent", "optimize/tune[2]/roundAgent"]
    assert [x.call_path for x in cands] == [
        "optimize/tune[1]/roundAgent → round-cycle/attempts[1]/build",
        "optimize/tune[1]/roundAgent → round-cycle/attempts[2]/build",
        "optimize/tune[2]/roundAgent → round-cycle/attempts[1]/build"]
    assert [(x.depth, x.root_id) for x in rounds + cands] == [(2, rid)] * 2 + [(3, rid)] * 3
    assert {x.parent_id for x in rounds} == {rid} and [x.parent_id for x in cands] == [rounds[0].id] * 2 + [rounds[1].id]
    assert all(x.status == "completed" for x in rounds + cands)
    assert len({x.id for x in rounds + cands}) == 5 and len({x.call_key for x in rounds + cands}) == 5
    # three Analyst and three Implementer calls, each in its own Candidate invocation
    with db.read() as s:
        inv = list(s.scalars(select(WfInvocation).order_by(WfInvocation.created_at)))
    assert [(i.role, i.run_id) for i in inv] == [(role, c.id) for c in cands for role in ("demo.analyst", "demo.engineer")]
    # the parent receives (76, 24) then (69, 7), as call outputs; the 99 µs sample never reaches it
    assert values(db, rid, "verified") == [(1, 76, "call"), (2, 69, "call")]
    assert values(db, rid, "saved") == [(1, 24, "call"), (2, 7, "call")]
    compares = [t for t in trs(db, rid) if t.node == "compare" and t.kind == "node"]
    assert [(t.iteration, t.outcome) for t in compares] == [(1, "done"), (2, "done")]
    read = [json.loads(t.decision_json)["inputs"]["left"]["version"] for t in compares]
    with db.read() as s:
        assert [json.loads(s.get(WfData, v).value_json) for v in read] == [76, 69]
    assert all("99" not in (t.note or "") for t in trs(db, rid))
    # the trusted check observed 99, 76 and 69; the rejected sample stays in its own audit record
    assert [c[1:] for c in world(db, rid)["calls"] if c[0] == "demo.check"] == [[100, "1.1", 99], [100, "1.2", 76],
                                                                               [76, "2.1", 69]]
    checks = [t for t in trs(db, rounds[0].id) if t.node == "check" and t.kind == "node"]
    assert [json.loads(t.decision_json)["sample"]["observedUs"] for t in checks] == [99, 76]
    assert values(db, rounds[0].id, "measured") == [(1, 100, "output"), (2, 76, "output")]
    # the second outer call starts its own local Loop at attempt 1, with the verified 76 µs as its baseline
    assert [(t.kind, t.iteration) for t in trs(db, rounds[1].id) if t.kind in ("enter", "repeat")] == [("enter", 1)]
    start = json.loads(trs(db, rounds[1].id)[0].decision_json)
    assert start["caller"] == rid and start["path"] == "optimize/tune[2]/roundAgent" and start["depth"] == 2
    with db.read() as s:
        assert json.loads(s.get(WfData, start["inputs"]["baseUs"]["version"]).value_json) == 76
    # one consumed return per call, no duplicate; every activation charged once against the root
    with db.read() as s:
        rets = list(s.scalars(select(WfReturn)))
        charged = s.scalar(select(WfCharge.root_id).distinct())
    assert len(rets) == 5 and {x.duplicates for x in rets} == {0} and charged == rid
    assert calls.charges(eng, rid) == 7 + 5 + 3 + 9


async def test_obs01_the_invocation_tree_explains_the_nested_run(db):
    eng = Engine(db)
    rid = await catalogue.run_fixture(eng, "optimize-default")
    t = calls.tree(eng, rid)
    assert (t["workflow"], t["status"], t["depth"], t["activations"]) == ({"id": "optimize", "revision": 1}, "completed", 1, 24)
    assert [c["path"] for c in t["children"]] == ["optimize/tune[1]/roundAgent", "optimize/tune[2]/roundAgent"]
    assert [len(c["children"]) for c in t["children"]] == [2, 1]  # three inner attempts across the two calls
    assert [c["return"]["status"] for c in t["children"]] == ["completed", "completed"]
    paths = [s["path"] for c in t["children"] for g in c["children"] for s in g["steps"] if s["kind"] == "node"]
    assert LEAF in paths
    assert [s["iteration"] for s in t["steps"] if s["node"] == "compare"] == [1, 2]  # two parent comparisons
    notes = [s["note"] for c in t["children"] for s in c["steps"] if s["node"] == "check" and s["kind"] == "node"]
    assert notes == ["1.1: rejected", "1.2: 100 → 76 µs accepted", "2.1: 76 → 69 µs accepted"]


# =========================================================================== CMP-03 / CMP-04 the other observations
async def test_cmp03_a_partial_round_exits_round_exhausted(db):
    rid = await catalogue.run_fixture(Engine(db), "optimize-obs-98")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("partial", "round_exhausted")
    assert out(db, rid)["outputs"] == {"final": 100, "status": "partial"}
    (rnd,) = runs(db, "round-cycle")
    assert (rnd.status, rnd.exit_reason) == ("partial", "budget_exhausted")
    assert out(db, rnd.id)["outputs"] == {"verifiedUs": 100, "savedUs": 0}
    assert [t.outcome for t in trs(db, rnd.id) if t.node == "check" and t.kind == "node"] == ["rejected", "rejected"]
    assert len(runs(db, "candidate")) == 2
    assert not [t for t in trs(db, rid) if t.node == "compare"]  # no comparison, no second outer call
    assert values(db, rid, "verified") == [(1, 100, "call")]


@pytest.mark.parametrize("name, final, rounds", [("optimize-goal-76", 76, 1), ("optimize-goal-68", 69, 2)])
async def test_cmp04_other_goals(db, name, final, rounds):
    rid = await catalogue.run_fixture(Engine(db), name)
    want = composition.FIXTURES[name]["expected"]
    assert (row(db, rid).status, row(db, rid).exit_reason) == (want["status"], want["exitReason"])
    assert out(db, rid)["outputs"]["final"] == final
    assert [x.status for x in runs(db, "round-cycle")] == ["completed"] * rounds


# =========================================================================== CMP-05 cycles and sibling reuse
def chain(wid: str, callee: str) -> dict:
    return wf(wid, "call", {**LAT, "got": {"type": "LatencyUs"}},
              {"call": call(callee, {"latencyUs": "latency"}, {"final": "got"}, "done"), "done": done("got")})


async def test_cmp05_cycles_are_rejected_with_their_path_and_siblings_get_separate_invocations(db):
    eng = Engine(db)
    a, b = chain("cyc-a", "cyc-b"), chain("cyc-b", "cyc-a")
    with db.write() as s:  # stored behind the validator's back: an indirect cycle a → b → a
        s.add(WfDefinition(id="b1", wf_id="cyc-b", revision=1, definition_json=json.dumps(b), source="import"))
    p = grammar.validate(a, eng.releases, eng.resolver)
    cyc = [e for e in p.errors if e.get("code") == "workflow_cycle"] or \
          [e for e in p.errors if "workflow_cycle" in json.dumps(e)]
    assert cyc and "cyc-a@1" in json.dumps(cyc[0]) and "cyc-b@1" in json.dumps(cyc[0])
    with pytest.raises(DefinitionError):
        catalogue.start_fixture(eng, GENERIC, a, inputs={"latencyUs": 1})
    # one child reused at two sibling sites: two invocations, each with its own state
    store(eng, copy_child())
    rid = await run_generic(eng, fan(a=("copy-child", 1)), {"latencyUs": 5, "ticket": "T"})
    assert row(db, rid).status == "completed"
    kids = runs(db, "copy-child")
    assert [k.call_path for k in kids] == ["fan/callA", "fan/callB"] and kids[0].id != kids[1].id
    assert [values(db, k.id, "copied") for k in kids] == [[(0, 5, "output")]] * 2
    assert len({json.loads(k.state_json)["data"]["copied"] for k in kids}) == 2  # distinct versions
    assert [c for c in world(db, rid)["calls"] if c[0] == "demo.copy"] == [["demo.copy", 5]] * 2


# =========================================================================== CMP-06 boundary diagnostics
def _optimize_with(edit) -> dict:
    d = composition.load("optimize")
    edit(d, d["nodes"]["tune"]["nodes"]["roundAgent"])
    return d


def _ms(d, n):
    d["data"]["ms"] = {"type": "LatencyMs", "input": "ms"}
    n["in"]["baseUs"] = "ms"


def _internal(d, n):
    n["out"]["latest"] = "latest"
    d["nodes"]["tune"]["data"]["latest"] = {"type": "LatencyUs"}


@pytest.mark.parametrize("edit, path, code", [
    (lambda d, n: n["in"].pop("outerRound"), "nodes.tune.nodes.roundAgent.in", "missing_input"),
    (_ms, "nodes.tune.nodes.roundAgent.in.baseUs", "unit_mismatch"),
    (_internal, "nodes.tune.nodes.roundAgent.out.latest", "unknown_port"),
    (lambda d, n: n["next"].pop("partial"), "nodes.tune.nodes.roundAgent.next", "missing_route"),
])
async def test_cmp06_each_boundary_error_is_reported_at_the_call(db, edit, path, code):
    eng = Engine(db)
    catalogue.install_dependencies(eng, "optimize-default")
    p = grammar.validate(_optimize_with(edit), eng.releases, eng.resolver)
    assert any(e["path"] == path and e.get("code") == code for e in p.errors), p.errors


# =========================================================================== CMP-07 / RUN-02 restart and duplicates
async def test_cmp07_a_crash_after_child_creation_reuses_the_recorded_invocation(db):
    eng = Engine(db)
    catalogue.install_dependencies(eng, "optimize-default")
    rid = catalogue.start_fixture(eng, "optimize-default")
    await eng.drive(rid, until=lambda r: r.status == "waiting")  # the call committed with its child; "crash"
    assert row(db, rid).status == "waiting" and [x.status for x in runs(db, "round-cycle")] == ["running"]
    eng2 = restarted(db)
    await eng2.recover()
    assert (row(db, rid).status, out(db, rid)["outputs"]["final"]) == ("completed", 69)
    assert len(runs(db, "round-cycle")) == 2 and len(runs(db, "candidate")) == 3
    assert world(db, rid)["modelCalls"] == 6


async def test_cmp07_a_crash_after_a_child_seal_delivers_the_sealed_result_once(db, monkeypatch):
    eng = Engine(db)
    real = calls.deliver
    crashed = []

    async def crash_once(engine, child, notify=False):
        if not crashed:
            crashed.append(child)
            raise SimulatedCrash("the worker dies after the child sealed its result")
        return await real(engine, child, notify)

    monkeypatch.setattr(calls, "deliver", crash_once)
    with pytest.raises(SimulatedCrash):
        await catalogue.run_fixture(eng, "optimize-default")
    monkeypatch.setattr(calls, "deliver", real)
    (first,) = runs(db, "candidate")
    assert crashed == [first.id] and first.status == "completed"
    with db.read() as s:
        assert s.get(WfReturn, first.id) is None  # sealed, not consumed
    rid = runs(db, "optimize")[0].id
    calls_before = list(world(db, rid)["calls"])
    eng2 = restarted(db)
    await eng2.recover()
    assert (row(db, rid).status, out(db, rid)["outputs"]["final"]) == ("completed", 69)
    assert len(runs(db, "candidate")) == 3  # the sealed child was delivered, not rerun
    assert world(db, rid)["calls"][:len(calls_before)] == calls_before
    assert [c[0] for c in world(db, rid)["calls"]].count("demo.analyze") == 3
    # a duplicate return is recorded and changes nothing
    rnd = runs(db, "round-cycle")[0]
    before = (row(db, rnd.id).version, values(db, rnd.id, "plan"))
    assert await calls.deliver(eng2, first.id) is False
    with db.read() as s:
        assert s.get(WfReturn, first.id).duplicates == 1
    assert (row(db, rnd.id).version, values(db, rnd.id, "plan")) == before
    assert [t.kind for t in trs(db, rnd.id)].count("duplicate") == 1
    assert [t.kind for t in trs(db, rnd.id)].count("return") == 2  # one effective continuation per call


def publisher() -> dict:
    return wf("publisher", "publish", {**LAT, "receipt": {"type": "Receipt"}}, {
        "publish": {"kind": "task", "handler": "demo.publish", "in": {"latency": "latency"}, "out": {"receipt": "receipt"},
                    "next": {"done": {"node": "done"}}},
        "done": done("latency")})


def pub_root() -> dict:
    return wf("pub-root", "call", {**LAT, "got": {"type": "LatencyUs"}},
              {"call": call("publisher", {"latencyUs": "latency"}, {"final": "got"}, "done"), "done": done("got")})


async def test_run02_an_effect_in_a_child_is_reconciled_by_its_intent_after_a_crash(db):
    eng = Engine(db)
    store(eng, publisher())
    with pytest.raises(SimulatedCrash):
        await run_generic(eng, pub_root(), {"latencyUs": 7}, crashAfterWrite=True)
    rid = runs(db, "pub-root")[0].id
    assert len(world(db, rid)["published"]) == 1
    await restarted(db).recover()
    assert row(db, rid).status == "completed"
    assert len(world(db, rid)["published"]) == 1  # reconciled, not written again
    with db.read() as s:
        (i,) = list(s.scalars(select(WfIntent)))
    kid = runs(db, "publisher")[0]
    assert (i.status, i.how, i.run_id) == ("done", "reconciled", kid.id)
    assert i.key.startswith(f"{kid.id}:-:0:publish#")  # the intent key carries the invocation ancestry


# =========================================================================== CMP-08 a wait inside one fork arm
async def test_cmp08_a_wait_in_one_arm_does_not_block_the_other(db):
    eng = Engine(db)
    store(eng, approval_child(), copy_child())
    rid = await run_generic(eng, fan(), FAN_IN)
    a, b = runs(db, "approval")[0], runs(db, "copy-child")[0]
    assert (row(db, rid).status, row(db, rid).node, a.status, b.status) == ("waiting", "join", "waiting", "completed")
    assert [t.kind + ":" + (t.node or "") for t in trs(db, rid)][-3:] == ["call:callA", "call:callB", "return:callB"]
    with db.read() as s:
        (w,) = list(s.scalars(select(WfWait)))
    assert (w.run_id, w.status, json.loads(w.correlation_json)) == (a.id, "active", {"ticket": "T-1"})
    eng2 = restarted(db)  # a restart while the arm waits
    await eng2.recover()
    assert row(db, rid).status == "waiting"
    ch = eng2.load(rid).channel
    other = await eng2.deliver_event("demo.approved", {"ticket": "T-9", "by": "x"}, ch)
    assert other["resumed"] == [] and row(db, a.id).status == "waiting"
    res = await eng2.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, ch)
    assert res["resumed"] == [a.id]  # only its child resumes
    assert (row(db, rid).status, row(db, a.id).status) == ("completed", "completed")
    kinds = [(t.kind, t.node) for t in trs(db, rid)]
    assert kinds.count(("node", "join")) == 1 and kinds.index(("return", "callB")) < kinds.index(("return", "callA"))
    assert json.loads([t for t in trs(db, rid) if t.node == "join"][0].decision_json)["outputs"]
    assert values(db, rid, "arms") == [(0, ["a", "b"], "output")]
    dup = await eng2.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, ch)
    assert dup["duplicate"] is True and [k for k, n in kinds].count("end") == 1


# =========================================================================== CMP-09 private markers
async def test_cmp09_private_markers_never_leave_their_leaf(db):
    eng = Engine(db)
    w = catalogue.make_world("optimize-default")
    w.data["toolProbe"] = True
    rid = await catalogue.run_fixture(eng, "optimize-default", world=w)
    assert row(db, rid).status == "completed"
    with db.read() as s:
        invs = list(s.scalars(select(WfInvocation)))
        traces = list(s.scalars(select(WfTrace)))
        public = [json.dumps([r.state_json, r.output_json, r.inputs_json, r.definition_json]) for r in s.scalars(select(WfRun))]
        public += [t.decision_json or "" for t in s.scalars(select(WfTransition))] + \
                  [t.note or "" for t in s.scalars(select(WfTransition))]
        public += [d.value_json for d in s.scalars(select(WfData))]
        public += [o.external_json or "" for o in s.scalars(select(WfOperation))]
        public += [i.input_json or "" for i in invs] + [i.authz_json for i in invs]
    public.append(json.dumps(calls.tree(eng, rid)))
    for marker in (composition.MARKER, composition.TOOL_MARKER):
        assert not [p for p in public if marker in p], marker
    analyst = [i for i in invs if i.role == "demo.analyst"]
    assert all(json.loads(i.authz_json) == [{"tool": "private.read", "allowed": False, "reason": "not granted to the leaf"}]
               for i in analyst)
    # the Skill text reached the Analyst's own activations only; its trace keeps the protected text by digest
    assert world(db, rid)["markerSeen"] == [["demo.analyze", True], ["demo.implement", False]] * 3
    assert not [t for t in traces if composition.MARKER in t.request_json + t.replies_json]
    assert all(m.get("protected") for t in traces for r in json.loads(t.request_json) for m in r["messages"]
               if m["role"] == "system")
    # exporting an internal child value through the caller's mapping is refused
    p = grammar.validate(_optimize_with(_internal), eng.releases, eng.resolver)
    assert any(e.get("code") == "unknown_port" for e in p.errors)


# =========================================================================== CMP-10 / AGT-04 pinned child revisions
async def test_cmp10_agt04_a_run_keeps_its_pinned_child_and_only_the_adopting_site_changes(db):
    eng = Engine(db)
    store(eng, copy_child(), approval_child())
    v1 = fan(a=("copy-child", 1))
    rid = catalogue.start_fixture(eng, GENERIC, v1, inputs=FAN_IN)
    await eng.drive(rid, until=lambda r: r.status == "waiting")  # both calls committed; "crash"
    # the shared child gets a revision 2; a new caller revision adopts it at site B only
    store(eng, copy_child(2))
    v2 = copy.deepcopy(v1)
    v2["revision"] = 2
    v2["nodes"]["callB"]["workflow"]["revision"] = 2
    assert not grammar.validate(v2, eng.releases, eng.resolver).errors
    await restarted(db).recover()
    old = [k for k in runs(db, "copy-child") if k.parent_id == rid]
    assert row(db, rid).status == "completed" and [k.revision for k in old] == [1, 1]
    pinned = json.loads(row(db, rid).resolved_json)["_definitions"]
    assert set(pinned) == {"copy-child@1"}
    assert all(json.loads(k.definition_json) == pinned["copy-child@1"]["definition"] == copy_child() for k in old)
    rid2 = await run_generic(restarted(db), v2, FAN_IN)
    new = [k for k in runs(db, "copy-child") if k.parent_id == rid2]
    assert row(db, rid2).status == "completed" and [(k.call_path, k.revision) for k in new] == [("fan/callA", 1),
                                                                                                ("fan/callB", 2)]
    assert set(json.loads(row(db, rid2).resolved_json)["_definitions"]) == {"copy-child@1", "copy-child@2"}
    # a stored revision is immutable: other content under copy-child@1 is refused
    with pytest.raises(dependencies.DependencyConflict):
        store(eng, dict(copy_child(2), revision=1))


# =========================================================================== CMP-11 depth, work and effect limits
async def test_cmp11_excess_depth_is_rejected_before_launch(db):
    eng = Engine(db)
    leaf = copy_child()
    store(eng, leaf)
    callee = "copy-child"
    for i in range(1, 8):  # depth: link7 → … → link1 → copy-child is 8 levels
        store(eng, chain(f"link{i}", callee))
        callee = f"link{i}"
    assert not grammar.validate(chain("top8", "link6"), eng.releases, eng.resolver).errors  # 8 levels: allowed
    p = grammar.validate(chain("top9", "link7"), eng.releases, eng.resolver)
    assert any("depth_exceeded" in json.dumps(e) for e in p.errors), p.errors
    with pytest.raises(DefinitionError):
        catalogue.start_fixture(eng, GENERIC, chain("top9", "link7"), inputs={"latencyUs": 1})
    assert not runs(db, "top9")
    rid = await run_generic(eng, chain("top8", "link6"), {"latencyUs": 3})
    assert row(db, rid).status == "completed" and max(r.depth for r in runs(db)) == 8


async def test_cmp11_the_root_work_budget_blocks_and_fences_pending_descendants(db):
    eng = Engine(db, policy={"maxActivations": 5})
    store(eng, approval_child(), copy_child())
    rid = await run_generic(eng, fan(), FAN_IN)
    a, b = runs(db, "approval")[0], runs(db, "copy-child")[0]
    assert (b.status, b.exit_reason) == ("blocked", "root_budget_exhausted")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "root_budget_exhausted")
    assert out(db, rid)["child"] == b.id and out(db, rid)["path"] == "fan/callB"
    assert (a.status, a.exit_reason) == ("blocked", "fenced")
    with db.read() as s:
        assert [w.status for w in s.scalars(select(WfWait))] == ["cancelled"]
    assert calls.charges(eng, rid) == 5
    assert values(db, b.id, "copied") == [(0, 5, "output")]  # the last verified state is kept
    assert out(db, rid)["lastVerifiedState"]["data"]


async def test_cmp11_an_uncertain_write_in_a_child_propagates_effect_unknown(db):
    eng = Engine(db)
    store(eng, publisher())
    with pytest.raises(SimulatedCrash):
        await run_generic(eng, pub_root(), {"latencyUs": 7}, crashAfterWrite=True)
    rid = runs(db, "pub-root")[0].id
    with db.write() as s:  # the provider can no longer say whether the write happened
        r = s.get(WfRun, rid)
        w = json.loads(r.world_json)
        w["ambiguous"] = True
        r.world_json = json.dumps(w)
    await restarted(db).recover()
    kid = runs(db, "publisher")[0]
    assert (kid.status, kid.exit_reason) == ("blocked", "effect_unknown")
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("blocked", "effect_unknown")
    o = out(db, rid)
    assert o["effectKey"] == out(db, kid.id)["effectKey"] and o["path"] == "pub-root/call"
    assert "cannot say" not in (row(db, rid).error or "")  # the child's error text stays in the child
    assert len(world(db, rid)["published"]) == 1


# =========================================================================== AGT-01 one Skill per leaf activation
async def test_agt01_one_skill_reused_in_separate_child_invocations(db):
    rid = await catalogue.run_fixture(Engine(db), "optimize-default")
    with db.read() as s:
        inv = [i for i in s.scalars(select(WfInvocation)) if i.role == "demo.analyst"]
    assert len(inv) == 3 and len({i.run_id for i in inv}) == 3 and len({i.op_id for i in inv}) == 3
    assert {(i.skill_ref, i.skill_sha256) for i in inv} == {(inv[0].skill_ref, inv[0].skill_sha256)}
    assert inv[0].skill_ref == "demo.analyst@1"
    # each activation sees only its own invocation's inputs (no shared memory between calls)
    assert [json.loads(i.input_json) for i in inv] == [{"base": 100, "outerRound": 1, "attempt": 1},
                                                       {"base": 100, "outerRound": 1, "attempt": 2},
                                                       {"base": 76, "outerRound": 2, "attempt": 1}]
    assert row(db, rid).status == "completed"


# =========================================================================== DAT-08 a restricted child return
def test_dat08_a_restricted_field_returned_by_a_child_is_refused_at_its_consumer(db):
    eng = Engine(db)
    child = wf("audit-child", "audit", {"latency": LAT["latency"], "plan": {"type": "AuditedPlan"}, "out": {"type": "AuditedPlan"}}, {
        "audit": {"kind": "task", "handler": "demo.audit", "in": {"latency": "latency"}, "out": {"plan": "plan"},
                  "next": {"done": {"node": "ret"}}},
        "ret": {"kind": "end", "handler": "demo.returnAudit", "in": {"plan": "plan"}, "out": {"plan": "out"}}})
    store(eng, child)
    root = wf("audit-root", "call", {**LAT, "got": {"type": "AuditedPlan"}, "seen": {"type": "LatencyUs"}}, {
        "call": call("audit-child", {"latencyUs": "latency"}, {"plan": "got"}, "inspect"),
        "inspect": {"kind": "task", "handler": "demo.inspect", "in": {"plan": "got"}, "out": {"latency": "seen"},
                    "next": {"done": {"node": "done"}}},
        "done": done("seen")})
    p = grammar.validate(root, eng.releases, eng.resolver)
    assert [(e["path"], e["code"]) for e in p.errors] == [("nodes.inspect.in.plan", "restricted_transfer")]
    assert "reviewer only" not in json.dumps(p.errors)


# =========================================================================== RUN-03 a capability revoked during a wait
def gated() -> dict:
    d = composition.load("candidate")
    d["id"] = "gated"
    d["entry"] = "hold"
    d["data"]["ticket"] = {"type": "Ticket", "input": "ticket"}
    d["data"]["approver"] = {"type": "Ticket"}
    d["nodes"]["hold"] = {"kind": "wait", "handler": "demo.hold", "in": {"ticket": "ticket"}, "out": {"approver": "approver"},
                          "next": {"approved": {"node": "analyze"}, "timeout": {"node": "analyze"}}}
    return d


def gated_root() -> dict:
    return wf("gated-root", "call", {
        "base": {"type": "LatencyUs", "input": "baseUs"}, "one": {"type": "Iteration", "literal": 1},
        "ticket": {"type": "Ticket", "input": "ticket"}, "plan": {"type": "PlanRef"}, "patch": {"type": "PatchRef"},
        "final": {"type": "PlanRef"}, "fpatch": {"type": "PatchRef"}}, {
        "call": {"kind": "workflowAgent", "workflow": {"id": "gated", "revision": 1},
                 "in": {"baseUs": "base", "outerRound": "one", "attempt": "one", "ticket": "ticket"},
                 "out": {"plan": "plan", "patch": "patch"}, "next": {"completed": {"node": "done"}}},
        "done": {"kind": "end", "handler": "demo.returnCandidate", "in": {"plan": "plan", "patch": "patch"},
                 "out": {"plan": "final", "patch": "fpatch"}}})


async def test_run03_a_role_revoked_during_a_wait_never_runs_and_a_duplicate_resume_is_ignored(db):
    eng = Engine(db)
    store(eng, gated())
    rid = await run_generic(eng, gated_root(), {"baseUs": 100, "ticket": "T-3"})
    kid = runs(db, "gated")[0]
    assert (row(db, rid).status, kid.status) == ("waiting", "waiting")
    eng2 = restarted(db)
    eng2.revoked["demo.analyst"] = {"*"}  # the host policy changes while the child waits
    ch = eng2.load(rid).channel
    first = await eng2.deliver_event("demo.approved", {"ticket": "T-3", "by": "reviewer"}, ch)
    assert first["resumed"] == [kid.id]
    k = row(db, kid.id)
    assert (k.status, k.exit_reason, k.error_code) == ("failed", "access_denied", "access_denied")
    assert world(db, rid)["modelCalls"] == 0  # the revoked leaf never ran
    assert "revoked role demo.analyst" in (k.error or "")
    assert (row(db, rid).status, row(db, rid).exit_reason) == (k.status, k.exit_reason)
    seq = len(trs(db, kid.id))
    dup = await eng2.deliver_event("demo.approved", {"ticket": "T-3", "by": "reviewer"}, ch)
    assert dup["duplicate"] is True and dup["resumed"] == [] and len(trs(db, kid.id)) == seq
    with db.read() as s:
        assert [e.deliveries for e in s.scalars(select(WfEvent))] == [2]


# =========================================================================== OBS-03 replay writes nothing
async def test_obs03_replaying_a_finished_tree_repeats_no_call_or_publication(db):
    eng = Engine(db)
    store(eng, publisher())
    rid = await run_generic(eng, pub_root(), {"latencyUs": 7})
    before = (world(db, rid), [r.version for r in runs(db)])
    for _ in range(2):
        e = restarted(db)
        await e.recover()
        await e.drive(rid)
        assert await calls.settle(e, rid) is False
    assert (world(db, rid), [r.version for r in runs(db)]) == before
    assert len(world(db, rid)["published"]) == 1


# =========================================================================== the portable project, over the API
W = "/api/v1/workflows"


async def test_cmp01_the_template_export_and_import_carry_the_exact_dependency_closure(running_app, settings, tmp_path,
                                                                                         workspace):
    from tests.backend.conftest import make_settings

    h = await running_app()
    api = h.api
    r = await api.post(f"{W}/templates/optimize")
    assert r.status_code == 201, r.text
    listed = {w["id"] for w in (await api.get(W)).json()["workflows"]}
    assert {"optimize", "round-cycle", "candidate"} <= listed
    run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    assert (run["status"], run["exitReason"], run["depth"], run["parent"]) == ("completed", "target_met", 1, None)
    inv = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()
    assert inv["root"] == run["id"] and [c["path"] for c in inv["tree"]["children"]] == \
        ["optimize/tune[1]/roundAgent", "optimize/tune[2]/roundAgent"]
    leaf = inv["tree"]["children"][0]["children"][1]
    child = (await api.get(f"{W}/runs/{leaf['run']}/invocations")).json()
    assert child["root"] == run["id"] and child["selected"] == leaf["run"]  # a child is inspected through its root
    roots = [x["id"] for x in (await api.get(f"{W}/runs/list")).json()["runs"]]
    everything = (await api.get(f"{W}/runs/list?children=true")).json()["runs"]
    assert roots == [run["id"]] and len(everything) == 6
    assert "optimize/tune[1]/roundAgent → round-cycle/attempts[2]/build" in {x["callPath"] for x in everything if x["depth"] == 3}

    p = (await api.get(f"{W}/optimize/export")).json()["project"]
    assert [(x["workflow.json"]["id"], x["workflow.json"]["revision"]) for x in p["dependencies"]] == \
        [("candidate", 1), ("round-cycle", 1)]
    text = json.dumps(p)

    # another, empty workspace: the project loads as one dependency graph and runs the same way
    other = await running_app(make_settings(tmp_path / "other", workspace))
    r = await other.api.post(f"{W}/import", json={"text": text})
    assert r.status_code == 201, r.text
    run2 = (await other.api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    assert (run2["status"], run2["exitReason"]) == ("completed", "target_met")
    # importing it again keeps the identical dependencies; other content under a pinned identity is refused
    assert (await other.api.post(f"{W}/import", json={"text": text})).status_code == 201
    bad = json.loads(text)
    bad["dependencies"][0]["workflow.json"]["title"] = "Someone else's candidate"
    r = await other.api.post(f"{W}/import", json={"text": json.dumps(bad)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DEPENDENCY_CONFLICT"
    # pins resolve the same after a restart
    await h.stop()
    h = await running_app(settings)
    again = (await h.api.get(f"{W}/runs/{run['id']}/invocations")).json()
    assert again["tree"] == inv["tree"]


async def test_cmp01_a_missing_dependency_is_reported_at_the_caller(running_app):
    h = await running_app()
    d = composition.load("round-cycle")
    r = await h.api.post(f"{W}/import", json={"text": json.dumps(d)})
    assert r.status_code == 400, r.text
    problems = r.json()["error"]["details"]["problems"]
    assert any(e["path"] == "nodes.attempts.nodes.build.workflow" for e in problems), problems


# =========================================================================== AGT-02 switch a leaf to a child workflow
L = "/api/v1/library"
GRANTS = ["demo.analyst: (none)", "demo.engineer: (none)"]  # each leaf role, with no resource grant


def leafy() -> dict:
    return wf("leafy", "step", {"base": {"type": "LatencyUs", "input": "baseUs"}, "outer": {"type": "Iteration", "literal": 1},
                                "got": {"type": "LatencyUs"}, "final": {"type": "LatencyUs"}}, {
        "step": {"kind": "task", "handler": "demo.copy", "in": {"latency": "base"}, "out": {"latency": "got"},
                 "next": {"done": {"node": "done"}}},
        "done": done("got")})


async def test_agt02_a_child_with_two_returns_needs_an_explicit_route_repair(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/round-cycle")).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(leafy())})).status_code == 201
    ref = {"id": "round-cycle", "revision": 1}
    pv = (await api.post(f"{L}/workflows/leafy/implementation/preview", json={"site": ["step"], "workflow": ref})).json()
    assert not pv["runnable"]
    repair = [x for x in pv["diagnostics"] if x["code"] == "route_repair"]
    assert repair and repair[0]["lost"] == ["done"] and repair[0]["returns"] == ["completed", "partial"]
    assert repair[0]["path"] == "nodes.step.next" and pv["node"]["next"] == {}  # done never stands in for a return
    assert {x["code"] for x in pv["diagnostics"]} >= {"route_repair", "missing_input"}
    assert pv["before"] == {"implementation": "handler", "handler": "demo.copy", "inputs": {"latency": "LatencyUs"},
                            "outputs": {"latency": "LatencyUs"}, "outcomes": ["done"]}
    assert pv["after"]["outcomes"] == ["completed", "partial"] and set(pv["after"]["inputs"]) == {"baseUs", "outerRound"}
    assert pv["hierarchy"] == {"workflow": "round-cycle", "revision": 1, "calls": [
        {"site": "attempts/build", "workflow": "candidate", "revision": 1, "calls": []}]}
    assert pv["grants"] == {"from": [], "to": GRANTS}  # the transitive grants the switch introduces
    # the incompatible work is kept as a draft with its errors; the saved revision is untouched and still runs
    r = await api.post(f"{L}/workflows/leafy/implementation", json={"site": ["step"], "workflow": ref, "revision": 1,
                                                                   "token": pv["token"], "asDraft": True})
    assert r.status_code == 201, r.text
    assert r.json()["draft"]["valid"] is False and r.json()["draft"]["errors"]
    refused = await api.post(f"{L}/workflows/leafy/implementation", json={"site": ["step"], "workflow": ref, "revision": 1,
                                                                         "token": pv["token"]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "NOT_ADOPTABLE"
    old = (await api.post(f"{W}/leafy/runs?wait=true", json={"inputs": {"baseUs": 100}})).json()
    assert (old["status"], old["revision"]) == ("completed", 1)
    # the explicit repair: bindings, the new destination of the saving, and a route for each return
    fix = {"in": {"baseUs": "base", "outerRound": "outer"}, "out": {"verifiedUs": "got", "savedUs": "saving"},
           "data": {"saving": {"type": "DeltaUs"}}, "next": {"completed": {"node": "done"}, "partial": {"node": "done"}}}
    pv = (await api.post(f"{L}/workflows/leafy/implementation/preview",
                         json={"site": ["step"], "workflow": ref, "repair": fix})).json()
    assert pv["runnable"], pv["diagnostics"]
    assert (await api.delete(f"{W}/leafy/draft")).status_code == 200
    r = await api.post(f"{L}/workflows/leafy/implementation", json={"site": ["step"], "workflow": ref, "repair": fix,
                                                                   "revision": 1, "token": pv["token"],
                                                                   "requestId": "switch-0001"})
    assert r.status_code == 201, r.text
    assert (r.json()["fromRevision"], r.json()["toRevision"]) == (1, 2)
    new = (await api.post(f"{W}/leafy/runs?wait=true", json={"inputs": {"baseUs": 100}})).json()
    assert (new["status"], new["revision"]) == ("completed", 2)
    tree = (await api.get(f"{W}/runs/{new['id']}/invocations")).json()["tree"]
    assert [c["path"] for c in tree["children"]] == ["leafy/step"] and len(tree["children"][0]["children"]) == 2
    again = await api.post(f"{L}/workflows/leafy/implementation", json={"site": ["step"], "workflow": ref, "repair": fix,
                                                                       "revision": 1, "token": pv["token"],
                                                                       "requestId": "switch-0001"})
    assert again.json()["replayed"] is True  # the same request returns the same receipt


# =========================================================================== AGT-03 open a composite, then its leaf
async def test_agt03_only_the_nested_leaf_offers_its_bound_skill(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    SP = "/api/v1/skill-packages"
    q = "host=local&workflow=optimize&revision=1"
    comp = await api.get(f"{SP}/bound?{q}&path=tune/roundAgent")
    assert comp.status_code == 400
    e = comp.json()["error"]
    assert e["code"] == "not_agent" and e["details"]["kind"] == "workflowAgent"
    assert e["details"]["workflow"] == {"id": "round-cycle", "revision": 1}
    leaf = (await api.get(f"{SP}/bound?{q}&path=tune/roundAgent/attempts/build/analyze")).json()
    b = leaf["binding"]
    assert (b["workflow"], b["revision"], b["skillRef"], b["sourceAccess"]) == ("candidate", 1, "demo.analyst@1", "readable")
    assert b["path"] == "optimize/tune/roundAgent → round-cycle/attempts/build → candidate/analyze"
    assert [(a["workflow"], a["node"]) for a in b["ancestry"]] == [("optimize", "tune/roundAgent"),
                                                                    ("round-cycle", "attempts/build")]
    text = (await api.get(f"{SP}/bound/file?{q}&path=tune/roundAgent/attempts/build/analyze&file=SKILL.md")).json()
    assert composition.MARKER in text["text"]  # the author may read the authorized leaf's own Skill
    run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    pinned = (await api.get(f"{SP}/bound?host=local&run={run['id']}&path=tune/roundAgent/attempts/build/implement")).json()
    assert (pinned["binding"]["workflow"], pinned["binding"]["skillRef"]) == ("candidate", "demo.engineer@1")
    # current permission: a hidden child is not resolved through its caller
    assert (await api.post(f"{L}/visibility", json={"workflow": "candidate", "visibility": "reviewer"})).status_code == 200
    hidden = await api.get(f"{SP}/bound?{q}&path=tune/roundAgent/attempts/build/analyze")
    assert hidden.status_code == 404


# =========================================================================== VIS-02 / AGT-04 extract, then adopt upward
async def test_vis02_agt04_extract_a_subgraph_and_adopt_it_one_site_at_a_time(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    # half of a fork: refused with the missing boundary
    await api.post(f"{W}/templates/round-cycle")
    assert (await api.post(f"{W}/import", json={"text": json.dumps(copy_child())})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(fan(a=("copy-child", 1)))})).status_code == 201
    bad = (await api.post(f"{L}/workflows/fan/extract/preview", json={"nodes": ["fork", "callA"], "id": "half"})).json()
    cut = [x for x in bad["diagnostics"] if x["code"] == "incomplete_boundary"]
    assert not bad["runnable"] and cut and cut[0]["missing"] == ["callB", "join"] and cut[0]["boundary"] == "fork"
    # the Analyst and Implementer leaves of candidate@1 become candidate-core@1
    pv = (await api.post(f"{L}/workflows/candidate/extract/preview",
                         json={"nodes": ["analyze", "implement"], "id": "candidate-core"})).json()
    assert pv["runnable"], pv["diagnostics"]
    assert pv["boundary"] == {"entry": ["analyze"], "exit": ["return"], "inputs": ["attemptNo", "base", "outer"],
                              "outputs": ["plan", "patch"]}
    assert [(g["node"], g["role"], g["skill"]) for g in pv["grants"]] == [("analyze", "demo.analyst", "demo.analyst@1"),
                                                                         ("implement", "demo.engineer", "demo.engineer@1")]
    assert pv["child"]["nodes"]["analyze"]["skill"] == "demo.analyst@1"  # the leaves keep their exact bindings
    r = await api.post(f"{L}/workflows/candidate/extract", json={"nodes": ["analyze", "implement"], "id": "candidate-core",
                                                                "revision": 1, "token": pv["token"]})
    assert r.status_code == 201, r.text
    assert r.json()["created"] == ["candidate-core@1"] and r.json()["toRevision"] == 2
    # adopt candidate@2 at round-cycle's one site, then round-cycle@2 at optimize's; revision 1 of each is untouched
    for wid, site, ref in (("round-cycle", ["attempts", "build"], {"id": "candidate", "revision": 2}),
                           ("optimize", ["tune", "roundAgent"], {"id": "round-cycle", "revision": 2})):
        pv = (await api.post(f"{L}/workflows/{wid}/implementation/preview", json={"site": site, "workflow": ref})).json()
        assert pv["runnable"], pv["diagnostics"]
        assert pv["versions"]["interface"]["outcomes"]["changed"] is False
        assert pv["versions"]["nodes"]
        r = await api.post(f"{L}/workflows/{wid}/implementation", json={"site": site, "workflow": ref, "revision": 1,
                                                                       "token": pv["token"]})
        assert r.status_code == 201, r.text
    v1 = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default", "revision": 1})).json()
    v2 = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    for run, rev, depth in ((v1, 1, 3), (v2, 2, 4)):
        assert (run["status"], run["exitReason"], run["revision"]) == ("completed", "target_met", rev)
        d = (await api.get(f"{W}/runs/{run['id']}")).json()
        assert d["output"]["outputs"]["final"] == 69  # the extraction preserved the public behaviour
        rows = (await api.get(f"{W}/runs/list?children=true")).json()["runs"]
        assert max(x["depth"] for x in rows if x["root"] == run["id"]) == depth


# =========================================================================== CMP-12 the earlier projects, unchanged
async def test_cmp12_schema_2_and_3_projects_reopen_and_run_as_before(running_app):
    from backend.app.workflows.fixtures import TEMPLATES_DIR

    h = await running_app()
    api = h.api
    tpl2 = json.loads((TEMPLATES_DIR / "wiki-evidence-review.json").read_text("utf-8"))
    r = await api.post(f"{W}/import", json={"text": json.dumps(tpl2)})
    assert r.status_code == 201 and r.json()["definition"] == tpl2
    assert (await api.post(f"{W}/templates/latency-canvas")).status_code == 201
    tpl3 = (await api.get(f"{W}/latency-canvas")).json()["definition"]
    assert tpl3["schemaVersion"] == 3
    for wid, tpl, body in (("wiki-evidence-review", tpl2, {"mode": "fixture"}), ("latency-canvas", tpl3, {})):
        exp = (await api.get(f"{W}/{wid}/export")).json()["project"]
        assert exp["workflow.json"] == tpl and "dependencies" not in exp  # no composition is added to them
        again = (await api.post(f"{W}/import", json={"bundle": exp})).json()
        assert again["created"] is False and again["definition"] == tpl
        run = (await api.post(f"{W}/{wid}/runs?wait=true", json=body)).json()
        assert run["status"] == "completed", run
        rows = (await api.get(f"{W}/runs/list?children=true")).json()["runs"]
        assert [(x["depth"], x["parent"]) for x in rows if x["id"] == run["id"]] in ([(1, None)], [(None, None)])
    # the Analyst leaf offers its Skill; its composite caller offers workflow actions (AGT-03 covers the path)
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    pv = (await api.post(f"{L}/workflows/optimize/implementation/preview",
                         json={"site": ["tune", "roundAgent"], "workflow": {"id": "round-cycle", "revision": 1}})).json()
    assert pv["unchanged"] is True and pv["runnable"] is False and pv["diagnostics"] == []


# =========================================================================== OBS-03 a restricted viewer's trace
async def test_obs03_a_restricted_viewer_sees_a_hidden_child_as_an_opaque_reference(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    full = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()["tree"]
    leaves = [g for c in full["children"] for g in c["children"]]
    assert len(full["children"]) == 2 and len(leaves) == 3 and all(g["workflow"]["id"] == "candidate" for g in leaves)
    assert (await api.post(f"{L}/visibility", json={"workflow": "candidate", "visibility": "reviewer"})).status_code == 200
    reduced = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()
    hidden = [g for c in reduced["tree"]["children"] for g in c["children"]]
    assert hidden == [{"run": None, "restricted": True, "children": []}] * 3  # no id, path, step or value of the hidden child
    text = json.dumps(reduced)
    assert "candidate" not in text and composition.MARKER not in text
    for g in leaves:
        for url in (f"{W}/runs/{g['run']}", f"{W}/runs/{g['run']}/traces", f"{W}/runs/{g['run']}/data",
                    f"{W}/runs/{g['run']}/invocations"):
            assert (await api.get(url)).status_code == 404, url
    root_traces = (await api.get(f"{W}/runs/{run['id']}/traces")).text
    assert composition.MARKER not in root_traces
    assert (await api.get(f"{W}/runs/{run['id']}/invocations?as=reviewer")).json()["tree"] == full


async def test_cmp01_a_called_child_cannot_be_deleted_under_its_caller(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    r = await api.delete(f"{W}/candidate")
    assert r.status_code == 409 and r.json()["error"]["code"] == "IN_USE"
    assert r.json()["error"]["details"]["callers"] == ["round-cycle@1"]
    assert (await api.get(f"{W}/candidate")).status_code == 200
    for wid in ("optimize", "round-cycle", "candidate"):  # callers first
        assert (await api.delete(f"{W}/{wid}")).status_code == 200


# =========================================================================== review round 1: fork arms, delegation, views
def mixed() -> dict:
    """Arm a calls a child that waits; arm b runs a task and then waits itself; the Join reads both."""
    return wf("mixed", "fork", {**LAT, "ticket": {"type": "Ticket", "input": "ticket"},
                                "ticket2": {"type": "Ticket", "input": "ticket2"}, "opened": {"type": "ArmList"},
                                "arms": {"type": "ArmList"}, "aFinal": {"type": "LatencyUs"},
                                "copied": {"type": "LatencyUs"}, "approver": {"type": "Ticket"}}, {
        "fork": {"kind": "fork", "arms": [{"id": "a", "node": "callA"}, {"id": "b", "node": "copyB"}],
                 "out": {"openedArms": "opened"}, "join": "join"},
        "callA": call("approval", {"latencyUs": "latency", "ticket": "ticket"}, {"final": "aFinal"}, "join"),
        "copyB": {"kind": "task", "handler": "demo.copy", "in": {"latency": "latency"}, "out": {"latency": "copied"},
                  "next": {"done": {"node": "holdB"}}},
        "holdB": {"kind": "wait", "handler": "demo.hold", "in": {"ticket": "ticket2"}, "out": {"approver": "approver"},
                  "next": {"approved": {"node": "join"}, "timeout": {"node": "join"}}},
        "join": {"kind": "join", "fork": "fork", "in": {"a": "aFinal", "b": "copied"}, "out": {"completedArms": "arms"},
                 "next": {"done": {"node": "done"}}},
        "done": done("aFinal")})


@pytest.mark.parametrize("first", ["T-1", "T-2"])  # T-1 resumes the child of arm a, T-2 the Wait of arm b
async def test_cmp08_a_child_return_never_restarts_an_arm_that_waits_at_its_own_wait(db, first):
    eng = Engine(db)
    store(eng, approval_child())
    rid = await run_generic(eng, mixed(), {"latencyUs": 5, "ticket": "T-1", "ticket2": "T-2"})
    assert (row(db, rid).status, row(db, rid).node) == ("waiting", "holdB")
    ch = eng.load(rid).channel
    for ticket in (first, "T-2" if first == "T-1" else "T-1"):
        await eng.deliver_event("demo.approved", {"ticket": ticket, "by": "reviewer"}, ch)
        if ticket == "T-1":  # the return of arm a leaves arm b where it waits
            assert row(db, rid).node in ("holdB", "join", "done")
    assert row(db, rid).status == "completed"
    steps = [(t.kind, t.node) for t in trs(db, rid)]
    assert steps.count(("node", "copyB")) == 1 and steps.count(("wait", "holdB")) == 1
    assert steps.count(("node", "join")) == 1 and steps.count(("return", "callA")) == 1
    assert [c for c in world(db, rid)["calls"] if c[0] == "demo.copy"] == [["demo.copy", 5]]  # dispatched once
    assert values(db, rid, "copied") == [(0, 5, "output")]
    with db.read() as s:
        assert {w.status for w in s.scalars(select(WfWait))} == {"resolved"}  # no Wait is left active


@pytest.mark.parametrize("first", ["T-1", "T-2"])
async def test_cmp08_two_parked_calls_return_in_either_order(db, first):
    eng = Engine(db)
    store(eng, approval_child())
    d = fan(a=("approval", 1), b=("approval", 1))
    d["data"]["ticket2"] = {"type": "Ticket", "input": "ticket2"}
    d["nodes"]["callB"]["in"] = {"latencyUs": "latency", "ticket": "ticket2"}
    rid = await run_generic(eng, d, {"latencyUs": 5, "ticket": "T-1", "ticket2": "T-2"})
    assert (row(db, rid).status, row(db, rid).node) == ("waiting", "join")
    ch = eng.load(rid).channel
    for ticket in (first, "T-2" if first == "T-1" else "T-1"):
        await eng.deliver_event("demo.approved", {"ticket": ticket, "by": "reviewer"}, ch)
    assert row(db, rid).status == "completed"
    steps = [(t.kind, t.node) for t in trs(db, rid)]
    assert [steps.count(("call", n)) for n in ("callA", "callB")] == [1, 1] and steps.count(("node", "join")) == 1
    assert len(runs(db, "approval")) == 2 and values(db, rid, "arms") == [(0, ["a", "b"], "output")]


async def test_cmp_stop_an_invalid_child_result_fails_with_invalid_output_before_publication(db, monkeypatch):
    eng = Engine(db)
    store(eng, copy_child())
    root = chain("tampered", "copy-child")
    real = calls.deliver

    async def crash(engine, child, notify=False):
        raise SimulatedCrash("after the child sealed its result")
    monkeypatch.setattr(calls, "deliver", crash)
    with pytest.raises(SimulatedCrash):
        await run_generic(eng, root, {"latencyUs": 5})
    monkeypatch.setattr(calls, "deliver", real)
    kid, rid = runs(db, "copy-child")[0], runs(db, "tampered")[0].id
    with db.write() as s:  # the sealed result carries an undeclared output
        k = s.get(WfRun, kid.id)
        o = json.loads(k.output_json)
        o["outputs"]["extra"] = 1
        k.output_json = json.dumps(o)
    await restarted(db).recover()
    r = row(db, rid)
    assert (r.status, r.exit_reason, r.error_code) == ("failed", "invalid_output", "invalid_output")
    assert "exactly the public outputs ['final']" in (r.error or "")
    assert values(db, rid, "got") == []  # nothing of the result was published
    with db.read() as s:
        assert s.get(WfReturn, kid.id) is not None  # consumed once, as a failure


async def test_agt04_adopting_a_new_child_revision_at_one_of_two_sibling_sites_through_the_api(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/import", json={"text": json.dumps(copy_child())})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(fan(a=("copy-child", 1)))})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(copy_child(2))})).status_code == 201
    ref = {"id": "copy-child", "revision": 2}
    pv = (await api.post(f"{L}/workflows/fan/implementation/preview", json={"site": ["callB"], "workflow": ref})).json()
    assert pv["runnable"], pv["diagnostics"]
    assert pv["otherSites"] == ["callA"] and pv["versions"]["from"] == {"id": "copy-child", "revision": 1}
    assert pv["versions"]["interface"]["outputs"]["changed"] is False and pv["versions"]["nodes"]
    r = await api.post(f"{L}/workflows/fan/implementation", json={"site": ["callB"], "workflow": ref, "revision": 1,
                                                                 "token": pv["token"]})
    assert r.status_code == 201 and (r.json()["fromRevision"], r.json()["toRevision"]) == (1, 2)
    d2 = (await api.get(f"{W}/fan")).json()["definition"]
    assert (d2["nodes"]["callA"]["workflow"], d2["nodes"]["callB"]["workflow"]) == (
        {"id": "copy-child", "revision": 1}, {"id": "copy-child", "revision": 2})
    for rev, want in ((1, [1, 1]), (2, [1, 2])):
        run = (await api.post(f"{W}/fan/runs?wait=true", json={"revision": rev, "inputs": FAN_IN})).json()
        assert run["status"] == "completed", run
        kids = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()["tree"]["children"]
        assert [(k["path"], k["workflow"]["revision"]) for k in kids] == [("fan/callA", want[0]), ("fan/callB", want[1])]


def held(callee: str) -> dict:
    """Waits for an approval, then calls `callee`."""
    return wf("held", "hold", {**LAT, "ticket": {"type": "Ticket", "input": "ticket"}, "approver": {"type": "Ticket"},
                               "got": {"type": "LatencyUs"}}, {
        "hold": {"kind": "wait", "handler": "demo.hold", "in": {"ticket": "ticket"}, "out": {"approver": "approver"},
                 "next": {"approved": {"node": "call"}, "timeout": {"node": "call"}}},
        "call": call(callee, {"latencyUs": "latency"}, {"final": "got"}, "done"),
        "done": done("got")})


async def _hide(api, wid: str, level: str = "reviewer") -> None:
    assert (await api.post(f"{L}/visibility", json={"workflow": wid, "visibility": level})).status_code == 200


async def test_delegation_a_principal_names_only_children_it_may_call(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/import", json={"text": json.dumps(copy_child())})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(chain("before", "copy-child"))})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(leafy())})).status_code == 201
    project = (await api.get(f"{W}/before/export")).json()["project"]
    await _hide(api, "copy-child")
    ref = {"id": "copy-child", "revision": 1}
    fix = {"in": {"latencyUs": "base"}, "out": {"final": "got"}, "next": {"completed": {"node": "done"}}}
    # save, import, validate, preview and commit: a child the principal may not see is not there
    new = chain("sneak", "copy-child")
    r = await api.post(f"{W}/import", json={"text": json.dumps(new)})
    assert r.status_code == 400 and r.json()["error"]["details"]["problems"][0]["code"] == "unknown_workflow"
    assert (await api.put(f"{W}/sneak", json={"definition": new})).status_code == 400
    v = (await api.post(f"{W}/validate", json={"definition": new})).json()
    assert v["valid"] is False and v["errors"][0]["code"] == "unknown_workflow"
    r = await api.post(f"{W}/import", json={"bundle": {**project, "workflow.json": dict(project["workflow.json"], id="sneak")}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHILD_NOT_ACCESSIBLE"  # nor through a bundled copy
    for url in ("implementation/preview", "implementation"):
        r = await api.post(f"{L}/workflows/leafy/{url}", json={"site": ["step"], "workflow": ref, "repair": fix,
                                                               "revision": 1, "token": "0" * 64})
        assert r.status_code == 404 and r.json()["error"]["code"] == "NO_WORKFLOW", url
    # a caller stored before the change is refused at launch, before anything runs
    r = await api.post(f"{W}/before/runs?wait=true", json={"inputs": {"latencyUs": 5}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHILD_NOT_ACCESSIBLE"
    assert r.json()["error"]["details"]["problems"][0]["site"] == ["call"]
    assert (await api.get(f"{W}/runs/list?children=true")).json()["runs"] == []
    # a principal that may see the child may name it and run it
    assert (await api.post(f"{W}/validate?as=reviewer", json={"definition": new})).json()["valid"] is True
    assert (await api.post(f"{W}/import?as=reviewer", json={"text": json.dumps(new)})).status_code == 201
    pv = (await api.post(f"{L}/workflows/leafy/implementation/preview?as=reviewer",
                         json={"site": ["step"], "workflow": ref, "repair": fix})).json()
    assert pv["runnable"], pv["diagnostics"]
    r = await api.post(f"{L}/workflows/leafy/implementation?as=reviewer",
                       json={"site": ["step"], "workflow": ref, "repair": fix, "revision": 1, "token": pv["token"]})
    assert r.status_code == 201
    run = (await api.post(f"{W}/sneak/runs?wait=true&as=reviewer", json={"inputs": {"latencyUs": 5}})).json()
    assert run["status"] == "completed"
    # the same rule reaches through a visible child: optimize → round-cycle → (hidden) candidate
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    await _hide(api, "candidate")
    r = await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "CHILD_NOT_ACCESSIBLE"
    p = r.json()["error"]["details"]["problems"]
    assert [x["site"] for x in p] == [["tune", "roundAgent"]] and "candidate" not in json.dumps(p)
    pv = (await api.post(f"{L}/workflows/optimize/implementation/preview",
                         json={"site": ["tune", "roundAgent"], "workflow": {"id": "round-cycle", "revision": 1}})).json()
    assert not pv["runnable"] and "child_not_accessible" in {x["code"] for x in pv["diagnostics"]}
    ok = (await api.post(f"{W}/optimize/runs?wait=true&as=reviewer", json={"fixture": "optimize-default"})).json()
    assert (ok["status"], ok["exitReason"]) == ("completed", "target_met")


async def test_delegation_each_hop_rechecks_the_host_policy(running_app):
    from backend.app.workflows.routes import engine

    h = await running_app()
    api = h.api
    eng = engine(h.app.state.ctx)
    for d in (copy_child(), approval_child(), held("copy-child"), chain("asks", "approval")):
        if d["id"] == "asks":
            d["data"]["ticket"] = {"type": "Ticket", "input": "ticket"}
            d["nodes"]["call"]["in"]["ticket"] = "ticket"
        assert (await api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
    # dispatch: the child is hidden while the caller waits before the call; it is never started
    run = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-1"}})).json()
    assert run["status"] == "waiting"
    assert json.loads(row(eng.db, run["id"]).resolved_json)["_principal"] == "author"
    await _hide(api, "copy-child")
    await eng.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, eng.load(run["id"]).channel)
    r = row(eng.db, run["id"])
    assert (r.status, r.error_code) == ("failed", "access_denied") and "may not call" in r.error
    assert runs(eng.db, "copy-child") == []
    # resume: the child is hidden while it waits; its resume checks the policy again, so it never acts again, and
    # the caller fails with it
    run = (await api.post(f"{W}/asks/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-2"}})).json()
    (kid,) = runs(eng.db, "approval")
    assert (run["status"], kid.status) == ("waiting", "waiting")
    assert json.loads(kid.resolved_json)["_principal"] == "author"  # every hop carries the principal of the root
    await _hide(api, "approval")
    await eng.deliver_event("demo.approved", {"ticket": "T-2", "by": "reviewer"}, eng.load(run["id"]).channel)
    r = row(eng.db, run["id"])
    assert (row(eng.db, kid.id).status, row(eng.db, kid.id).error_code) == ("failed", "access_denied")
    assert (r.status, r.error_code) == ("failed", "access_denied")
    assert values(eng.db, run["id"], "got") == []
    with eng.db.read() as s:
        assert s.get(WfReturn, kid.id) is not None
    assert await calls.deliver(eng, kid.id) is False  # a redelivery changes nothing


def _hits(v, needle: str) -> list[str]:
    if isinstance(v, dict):
        return [k for k in v if needle in str(k)] + [x for x in v.values() for x in _hits(x, needle)]
    if isinstance(v, list):
        return [x for y in v for x in _hits(y, needle)]
    return [v] if isinstance(v, str) and needle in v else []


async def test_obs03_a_hidden_child_stays_out_of_run_detail_data_replay_traces_and_export(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    full = (await api.get(f"{W}/runs/{run['id']}/invocations")).json()["tree"]
    rounds = [c["run"] for c in full["children"]]
    leaves = [g["run"] for c in full["children"] for g in c["children"]]
    before = (await api.get(f"{W}/runs/{rounds[0]}")).json()
    assert any(leaves[0] in x for x in _hits(before, leaves[0]))  # the author sees the child's run id in the call
    await _hide(api, "candidate")
    secret = [*leaves, "demo.analyst", "demo.engineer", "demo.analyze", "demo.implement", composition.MARKER]
    urls = [f"{W}/runs/{run['id']}", f"{W}/optimize/export", f"{W}/round-cycle/export"]
    for rid in [run["id"], *rounds]:
        urls += [f"{W}/runs/{rid}", f"{W}/runs/{rid}/data", f"{W}/runs/{rid}/traces", f"{W}/runs/{rid}/replay",
                 f"{W}/runs/{rid}/invocations"]
    for url in urls:
        r = await api.get(url)
        assert r.status_code == 200, url
        for s in secret:
            assert not _hits(r.json(), s), (url, s, _hits(r.json(), s)[:3])
    root = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert set(root["resolved"]["_definitions"]) == {"round-cycle@1"} and root["resolved"]["_restricted"] == 1
    rnd = (await api.get(f"{W}/runs/{rounds[0]}")).json()
    hidden_steps = [t for t in rnd["transitions"] if t["kind"] in ("call", "return")]
    assert len(hidden_steps) == 4 and all(t["restricted"] and t["decision"] == {"restricted": True} for t in hidden_steps)
    data = (await api.get(f"{W}/runs/{rounds[0]}/data")).json()
    assert "restricted" in json.dumps(data)  # the returned plan names its producer only as restricted
    exp = (await api.get(f"{W}/optimize/export")).json()["project"]
    assert exp["restricted"] == {"dependencies": 1}
    assert [x["workflow.json"]["id"] for x in exp["dependencies"]] == ["round-cycle"]
    assert "dependencies" not in (await api.get(f"{W}/round-cycle/export")).json()["project"]
    # a principal that may see the child gets everything, as before
    rv = (await api.get(f"{W}/runs/{run['id']}?as=reviewer")).json()
    assert set(rv["resolved"]["_definitions"]) == {"round-cycle@1", "candidate@1"}
    exp = (await api.get(f"{W}/optimize/export?as=reviewer")).json()["project"]
    assert [x["workflow.json"]["id"] for x in exp["dependencies"]] == ["candidate", "round-cycle"]
    assert any(leaves[0] in x for x in _hits((await api.get(f"{W}/runs/{rounds[0]}?as=reviewer")).json(), leaves[0]))


async def test_h1_a_call_site_switches_back_to_a_skill_leaf(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    site = ["attempts", "build"]
    pv = (await api.post(f"{L}/workflows/round-cycle/implementation/preview",
                         json={"site": site, "handler": "demo.analyze"})).json()
    assert pv["before"]["implementation"] == "workflow" and pv["after"]["implementation"] == "skill"
    assert pv["node"]["kind"] == "agent" and pv["node"]["skill"] == "demo.analyst@1"
    assert not pv["runnable"] and "route_repair" in {x["code"] for x in pv["diagnostics"]}
    bad = await api.post(f"{L}/workflows/round-cycle/implementation/preview", json={"site": site, "handler": "demo.nope"})
    assert "unknown_handler" in {x["code"] for x in bad.json()["diagnostics"]}
    both = await api.post(f"{L}/workflows/round-cycle/implementation/preview",
                          json={"site": site, "handler": "demo.analyze", "workflow": {"id": "candidate", "revision": 1}})
    assert both.status_code == 400 and both.json()["error"]["code"] == "BAD_TARGET"
    # the Task leaf the call came from: candidate's own Implementer contract is plan + patch
    pv = (await api.post(f"{L}/workflows/round-cycle/implementation/preview",
                         json={"site": site, "handler": "demo.implement"})).json()
    want = pv["after"]
    assert want["implementation"] == "skill" and set(want["outputs"]) >= {"patch"}
    assert pv["dependencies"] == {"from": ["candidate@1"], "to": []}


async def test_obs01_each_invocation_shows_its_iterations_inputs_and_returned_versions(db):
    eng = Engine(db)
    rid = await catalogue.run_fixture(eng, "optimize-default")
    t = calls.tree(eng, rid)
    rounds = t["children"]
    assert [(c["parentIteration"], c["iteration"], c["activeNode"], c["retries"]) for c in rounds] == [
        (1, 0, None, 0), (2, 0, None, 0)]

    def val(v):
        with db.read() as s:
            return json.loads(s.get(WfData, v["version"]).value_json)
    assert [[(i["port"], val(i)) for i in c["inputs"]] for c in rounds] == [[("baseUs", 100), ("outerRound", 1)],
                                                                            [("baseUs", 76), ("outerRound", 2)]]
    assert [[(x["port"], val(x)) for x in c["returned"]] for c in rounds] == [[("verifiedUs", 76), ("savedUs", 24)],
                                                                              [("verifiedUs", 69), ("savedUs", 7)]]
    leaves = [g for c in rounds for g in c["children"]]
    assert [g["parentIteration"] for g in leaves] == [1, 2, 1]
    assert [[x["port"] for x in g["returned"]] for g in leaves] == [["plan", "patch"]] * 3


async def test_cmp01_expanded_calls_and_the_open_child_are_layout_and_survive_export(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    lay = {"nodes": {"tune": {"x": 10, "y": 20}}, "calls": {"tune/roundAgent": {"expanded": True}, "nope": {"expanded": True}},
           "view": {"zoom": 1, "open": ["tune/roundAgent"]}}
    assert (await api.put(f"{W}/optimize/layout", json={"layout": lay})).status_code == 200
    got = (await api.get(f"{W}/optimize")).json()["layout"]
    assert got["calls"] == {"tune/roundAgent": {"expanded": True}} and got["view"]["open"] == ["tune/roundAgent"]
    exp = (await api.get(f"{W}/optimize/export")).json()["project"]
    assert exp["layout.json"]["calls"] == got["calls"] and exp["layout.json"]["view"]["open"] == ["tune/roundAgent"]
    assert (await api.delete(f"{W}/optimize")).status_code == 200
    assert (await api.post(f"{W}/import", json={"bundle": exp})).status_code == 201
    again = (await api.get(f"{W}/optimize")).json()["layout"]
    assert (again["calls"], again["view"]["open"], again["nodes"]["tune"]) == (got["calls"], ["tune/roundAgent"],
                                                                              {"x": 10.0, "y": 20.0})


async def test_h3_h6_use_as_agent_and_the_callers_of_a_shared_child(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    face = (await api.get(f"{L}/workflows/candidate/interface")).json()
    assert face["eligible"] is True and face["returns"] == ["completed"]
    assert set(face["inputs"]) == {"baseUs", "outerRound", "attempt"} and set(face["outputs"]) == {"plan", "patch"}
    assert (await api.post(f"{W}/import", json={"text": json.dumps(dict(leafy(), schemaVersion=3, id="flat"))})).status_code in (201, 400)
    got = await api.get(f"{L}/workflows/flat/interface")
    if got.status_code == 200:
        assert got.json()["eligible"] is False and got.json()["reason"]
    cs = (await api.get(f"{L}/workflows/candidate/callers")).json()["callers"]
    assert cs == [{"workflow": "round-cycle", "revision": 1, "site": ["attempts", "build"],
                   "child": {"id": "candidate", "revision": 1}}]
    await _hide(api, "round-cycle")
    assert (await api.get(f"{L}/workflows/candidate/callers")).json()["callers"] == []  # LIB-04: not even counted


async def test_vis02_extract_a_region_of_a_loop_body_without_cutting_its_feedback_edge(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    cut = (await api.post(f"{L}/workflows/round-cycle/extract/preview", json={"nodes": ["attempts/check"], "id": "x"})).json()
    assert not cut["runnable"] and {x["code"] for x in cut["diagnostics"]} >= {"feedback_edge"}
    mix = (await api.post(f"{L}/workflows/round-cycle/extract/preview",
                          json={"nodes": ["attempts/build", "return"], "id": "x"})).json()
    assert "nested_scope" in {x["code"] for x in mix["diagnostics"]}
    pv = (await api.post(f"{L}/workflows/round-cycle/extract/preview", json={"nodes": ["attempts/build"], "id": "inner"})).json()
    assert pv["runnable"], pv["diagnostics"]
    assert (pv["scope"], pv["callNode"]) == ("attempts", "attempts/innerAgent")
    assert pv["boundary"]["exit"] == ["attempts/check"] and pv["callers"][0]["workflow"] == "optimize"
    r = await api.post(f"{L}/workflows/round-cycle/extract", json={"nodes": ["attempts/build"], "id": "inner",
                                                                  "revision": 1, "token": pv["token"]})
    assert r.status_code == 201 and r.json()["created"] == ["inner@1"]
    body = (await api.get(f"{W}/round-cycle")).json()["definition"]["nodes"]["attempts"]
    assert body["entry"] == "innerAgent" and body["nodes"]["check"]["next"]["rejected"] == {"repeat": "innerAgent"}
    pv = (await api.post(f"{L}/workflows/optimize/implementation/preview",
                         json={"site": ["tune", "roundAgent"], "workflow": {"id": "round-cycle", "revision": 2}})).json()
    assert pv["runnable"], pv["diagnostics"]
    assert (await api.post(f"{L}/workflows/optimize/implementation",
                           json={"site": ["tune", "roundAgent"], "workflow": {"id": "round-cycle", "revision": 2},
                                 "revision": 1, "token": pv["token"]})).status_code == 201
    run = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    assert (run["status"], run["exitReason"]) == ("completed", "target_met")
    assert (await api.get(f"{W}/runs/{run['id']}")).json()["output"]["outputs"]["final"] == 69


async def test_h1_a_child_is_created_from_the_ports_of_a_node_of_a_never_published_draft(running_app):
    h = await running_app()
    api = h.api
    work = {k: v for k, v in leafy().items() if k != "revision"}
    work["id"] = "fresh"
    work["data"]["spare"] = {"type": "NoSuchType"}  # the draft is still being built: its own problem stays its own
    assert (await api.put(f"{W}/fresh/draft", json={"definition": work})).status_code == 200
    body = {"nodes": ["step"], "id": "fresh-step", "definition": work}
    stored = await api.post(f"{L}/workflows/fresh/extract/preview", json={k: v for k, v in body.items() if k != "definition"})
    assert stored.status_code == 404  # without the working copy there is nothing published to extract from
    pv = (await api.post(f"{L}/workflows/fresh/extract/preview", json=body)).json()
    assert pv["runnable"], pv["diagnostics"]
    assert (pv["working"], pv["callNode"], pv["boundary"]["exit"]) == (True, "fresh_stepAgent", ["done"])
    assert pv["interface"] == {"inputs": {"base": "LatencyUs"}, "outputs": {"final": "LatencyUs"}, "returns": ["completed"]}
    edited = copy.deepcopy(work)
    edited["data"]["other"] = {"type": "LatencyUs"}
    r = await api.post(f"{L}/workflows/fresh/extract", json={**body, "definition": edited, "token": pv["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_PREVIEW"
    r = await api.post(f"{L}/workflows/fresh/extract", json={**body, "token": pv["token"]})
    assert r.status_code == 201, r.text
    got = r.json()
    assert (got["created"], got["callNode"], got["working"]) == (["fresh-step@1"], "fresh_stepAgent", True)
    caller = got["caller"]
    assert "revision" not in caller and caller["entry"] == "fresh_stepAgent" and "spare" in caller["data"]
    assert caller["nodes"]["fresh_stepAgent"]["workflow"] == {"id": "fresh-step", "revision": 1}
    assert (await api.get(f"{W}/fresh-step")).json()["definition"]["nodes"]["step"]["handler"] == "demo.copy"
    with h.app.state.ctx.db.read() as s:  # the caller itself is not published by the extraction
        assert s.scalar(select(WfDefinition).where(WfDefinition.wf_id == "fresh")) is None
    again = await api.post(f"{L}/workflows/fresh/extract", json={**body, "token": pv["token"]})
    assert again.status_code == 409  # the child id is now taken
    # a problem inside the region is the child's: it blocks the extraction
    broken = copy.deepcopy(work)
    broken["nodes"]["step"]["in"] = {"latency": "nowhere"}
    bad = (await api.post(f"{L}/workflows/fresh/extract/preview", json={**body, "id": "fresh-two", "definition": broken})).json()
    assert not bad["runnable"]
    # once its own problem is fixed, the working copy publishes and runs the new child
    caller["data"].pop("spare")
    assert (await api.put(f"{W}/fresh", json={"definition": dict(caller, revision=1)})).status_code in (200, 201)
    run = (await api.post(f"{W}/fresh/runs?wait=true", json={"inputs": {"baseUs": 7}})).json()
    assert run["status"] == "completed"
    assert (await api.get(f"{W}/runs/{run['id']}")).json()["output"]["outputs"]["final"] == 7


def _same_as_absent(pv: dict, hidden: str, absent: str) -> list:
    """The diagnostics of a preview, with the hidden id written as the absent one (they must then be identical)."""
    return sorted(json.dumps(x, sort_keys=True).replace(hidden, absent) for x in pv["diagnostics"])


async def _hidden_copy_child(running_app):
    """copy-child hidden from the default principal (author), with `old` and `mid` stored as its callers before."""
    h = await running_app()
    for d in (copy_child(), chain("old", "copy-child"), chain("mid", "copy-child")):
        assert (await h.api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
    assert (await h.api.post(f"{L}/visibility", json={"workflow": "copy-child", "visibility": "reviewer"})).status_code == 200
    assert (await h.api.get(f"{W}/copy-child")).status_code == 404
    return h


def _stored(h) -> set:
    with h.app.state.ctx.db.read() as s:
        return {(w, r) for w, r in s.execute(select(WfDefinition.wf_id, WfDefinition.revision))}


def _work(callee: str, port: str | None = None, wid: str = "sneak") -> dict:
    d = {k: v for k, v in chain(wid, callee).items() if k != "revision"}
    if port:
        d["nodes"]["call"]["in"] = {port: "latency"}
    return d


async def test_c3_13_working_copy_extraction_of_a_call_of_a_hidden_workflow_reads_as_absent_and_stores_nothing(running_app):
    h = await _hidden_copy_child(running_app)
    api, work, before = h.api, _work, _stored(h)
    assert (await api.put(f"{W}/sneak/draft", json={"definition": work("copy-child")})).status_code == 200
    # the working copy: a hidden child named in the region reads exactly as an absent one, interface included
    for port in (None, "wrongPort"):
        got = {}
        for callee in ("copy-child", "nope-child"):
            body = {"nodes": ["call"], "id": "sneak-x", "definition": work(callee, port)}
            r = await api.post(f"{L}/workflows/sneak/extract/preview", json=body)
            assert r.status_code == 200, r.text
            got[callee] = r.json()
            assert not got[callee]["runnable"]
        assert _same_as_absent(got["copy-child"], "copy-child", "nope-child") == _same_as_absent(got["nope-child"], "nope-child", "nope-child")
        text = json.dumps(got["copy-child"]["diagnostics"])  # nothing of the hidden child's interface (its port names)
        assert "ports:" not in text and "is not bound" not in text and "not a workflow you may call" not in text
        assert port is None or "latencyUs" not in text
        codes = {(x["code"], x["path"]) for x in got["copy-child"]["diagnostics"]}
        assert ("unknown_workflow", "child.nodes.call.workflow") in codes, codes
        r = await api.post(f"{L}/workflows/sneak/extract", json={"nodes": ["call"], "id": "sneak-x",
                                                                  "definition": work("copy-child", port),
                                                                  "token": got["copy-child"]["token"]})
        assert r.status_code == 409, r.text
    # a visible child that reaches the hidden one blocks the extraction too, as it blocks an import of the same call
    assert (await api.put(f"{W}/sneaky/draft", json={"definition": _work("mid", wid="sneaky")})).status_code == 200
    pv = (await api.post(f"{L}/workflows/sneaky/extract/preview",
                         json={"nodes": ["call"], "id": "sneak-m", "definition": _work("mid", wid="sneaky")})).json()
    assert not pv["runnable"]
    assert ("child_invalid", "child.nodes.call.workflow") in {(x["code"], x["path"]) for x in pv["diagnostics"]}
    imp = (await api.post(f"{W}/import", json={"text": json.dumps(chain("direct", "mid"))})).json()["error"]
    assert imp["code"] == "INVALID_DEFINITION" and [x["message"] for x in pv["diagnostics"] if x["path"] == "child.nodes.call.workflow"] \
        == [x["message"] for x in imp["details"]["problems"] if x["path"] == "nodes.call.workflow"]
    r = await api.post(f"{L}/workflows/sneaky/extract", json={"nodes": ["call"], "id": "sneak-m", "definition": _work("mid", wid="sneaky"),
                                                              "token": pv["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] in ("NOT_ADOPTABLE", "CHILD_NOT_ACCESSIBLE")
    assert _stored(h) == before  # nothing was stored, for anyone


async def test_c3_13_stored_extraction_of_a_call_of_a_hidden_workflow_reads_as_absent_and_stores_nothing(running_app):
    h = await _hidden_copy_child(running_app)
    api, before = h.api, _stored(h)
    pv = (await api.post(f"{L}/workflows/old/extract/preview", json={"nodes": ["call"], "id": "old-x"})).json()
    assert not pv["runnable"]
    assert ("unknown_workflow", "child.nodes.call.workflow") in {(x["code"], x["path"]) for x in pv["diagnostics"]}
    assert "ports:" not in json.dumps(pv["diagnostics"]) and "is not bound" not in json.dumps(pv["diagnostics"])
    r = await api.post(f"{L}/workflows/old/extract", json={"nodes": ["call"], "id": "old-x", "revision": 1, "token": pv["token"]})
    assert r.status_code == 409, r.text
    assert _stored(h) == before  # neither old-x@1 nor old@2


async def test_c3_13_the_other_previews_answer_a_hidden_child_as_an_absent_one(running_app):
    h = await _hidden_copy_child(running_app)
    api = h.api
    leaf = {**leafy(), "id": "plain"}
    assert (await api.post(f"{W}/import", json={"text": json.dumps(leaf)})).status_code == 201
    seen = {}
    for callee in ("copy-child", "nope-child"):
        imp = await api.post(f"{L}/workflows/plain/implementation/preview",
                             json={"site": ["step"], "workflow": {"id": callee, "revision": 1}})
        iface = await api.get(f"{L}/workflows/{callee}/interface", params={"revision": 1})
        bare = await api.get(f"{L}/workflows/{callee}/interface")
        callers = await api.get(f"{L}/workflows/{callee}/callers")
        commit = await api.post(f"{L}/workflows/plain/implementation",
                                json={"site": ["step"], "workflow": {"id": callee, "revision": 1}, "revision": 1, "token": "0" * 64})
        seen[callee] = [(x.status_code, x.text.replace(callee, "X")) for x in (imp, iface, bare, callers, commit)]
    assert seen["copy-child"] == seen["nope-child"], seen
