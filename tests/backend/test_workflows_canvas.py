"""The native canvas rules on the one scheduler (requirements V7, contracts/Native.md part G): CAN-02…CAN-07, CAN-09,
CAN-10, CAN-11, CAN-14 on the engine, with the part E graph and small graphs of the test-only release `canvas-lab@1`.
Synthetic data only; no handler has an external effect."""

from __future__ import annotations

import asyncio
import copy
import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfData, WfOperation, WfRun, WfTransition
from backend.app.workflows.definition import validate
from backend.app.workflows.engine import Conflict, DefinitionError, Engine
from backend.app.workflows.native import canvas, catalogue, grammar, runtime, service
from backend.app.workflows.registry import default_releases

LAB = canvas.LAB
GENERIC = catalogue.generic(LAB)


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


# --------------------------------------------------------------------------- lab graphs (schema 4, canvas-lab@1)
def lab(nodes: dict, data: dict, entry: str, wid: str = "lab") -> dict:
    return {"schemaVersion": 4, "id": wid, "revision": 1, "registry": LAB, "entry": entry, "returns": ["completed"],
            "data": {"latency": {"type": "LatencyUs", "input": "latencyUs"}, "final": {"type": "LatencyUs"}, **data},
            "nodes": nodes}


def end(src: str) -> dict:
    return {"kind": "end", "handler": "lab.done", "in": {"result": src}, "out": {"final": "final"}}


def task(handler: str, ins: dict, outs: dict, nxt: str) -> dict:
    return {"kind": "task", "handler": handler, "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def decision(left: str, right: str, out: str, nxt: str, op: str = "lte") -> dict:
    return {"kind": "decision", "op": op, "in": {"left": left, "right": right}, "out": {"value": out},
            "next": {"done": {"node": nxt}}}


GOAL = {"goal": {"type": "LatencyUs", "input": "goalUs"}}


def branch_merge() -> dict:
    """true → Fast, false → Slow, then the matching Merge (CAN-05, CAN-06)."""
    return lab({
        "compare": decision("latency", "goal", "met", "route"),
        "route": {"kind": "branch", "in": {"selector": "met"}, "out": {"selected": "sel"},
                  "next": {"true": {"node": "fast"}, "false": {"node": "slow"}}},
        "fast": task("lab.fast", {"latency": "latency"}, {"result": "fast_r"}, "merge"),
        "slow": task("lab.slow", {"latency": "latency"}, {"result": "slow_r"}, "merge"),
        "merge": {"kind": "merge", "branch": "route", "cases": {"true": {"result": "fast_r"}, "false": {"result": "slow_r"}},
                  "out": {"result": "merged"}, "next": {"done": {"node": "done"}}},
        "done": end("merged")},
        {**GOAL, "met": {"type": "Boolean"}, "sel": {"type": "Case"}, "fast_r": {"type": "LatencyUs"},
         "slow_r": {"type": "LatencyUs"}, "merged": {"type": "LatencyUs"}}, "compare")


def fork_join(order: tuple[str, str] = ("left", "right")) -> dict:
    """Two arms and their Join (CAN-07)."""
    return lab({
        "fork": {"kind": "fork", "arms": [{"id": a, "node": a} for a in order], "out": {"openedArms": "opened"}, "join": "join"},
        "left": task("lab.left", {"latency": "latency"}, {"result": "left_r"}, "join"),
        "right": task("lab.right", {"latency": "latency"}, {"result": "right_r"}, "join"),
        "join": {"kind": "join", "fork": "fork", "in": {"a": "left_r", "b": "right_r"}, "out": {"completedArms": "completed"},
                 "next": {"done": {"node": "done"}}},
        "done": end("right_r")},
        {"opened": {"type": "ArmList"}, "completed": {"type": "ArmList"}, "left_r": {"type": "LatencyUs"},
         "right_r": {"type": "LatencyUs"}}, "fork")


def private() -> dict:
    """A reviewer-only value and a Decision derived from it; nothing an ordinary viewer reads depends on either."""
    return lab({
        "review": task("lab.review", {"latency": "latency"}, {"note": "note"}, "compare"),
        "compare": decision("note", "goal", "met", "done"),
        "done": end("latency")},
        {**GOAL, "note": {"type": "ReviewerLatency"}, "met": {"type": "Boolean"}}, "review")


def promote(granted: bool) -> dict:
    """Verify issues the grant `promotion` on its approval; the Decision's Boolean is an ordinary value (CAN-14)."""
    return lab({
        "verify": task("lab.verify", {"latency": "latency", "goal": "goal"}, {"approved": "approved"}, "compare"),
        "compare": decision("latency", "goal", "plain", "promote"),
        "promote": task("lab.promote", {"approved": "approved" if granted else "plain", "latency": "latency"},
                        {"promoted": "promoted"}, "done"),
        "done": end("promoted")},
        {**GOAL, "approved": {"type": "Boolean"}, "plain": {"type": "Boolean"}, "promoted": {"type": "LatencyUs"}}, "verify")


# --------------------------------------------------------------------------- helpers
def errs(d: dict) -> list[dict]:
    return validate(d, default_releases()).errors


def codes(d: dict) -> list[tuple[str, str]]:
    return [(e["path"], e.get("code", "")) for e in errs(d)]


def trs(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        return list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))


def trace(db: Database, rid: str) -> list[tuple]:
    """(kind, iteration, node, outcome) of every committed transition after the start."""
    return [(t.kind, t.iteration, t.node, t.outcome) for t in trs(db, rid) if t.kind != "start"]


def row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        return r


def out(db: Database, rid: str) -> dict:
    return json.loads(row(db, rid).output_json or "{}")


def calls(db: Database, rid: str) -> list[list]:
    return json.loads(row(db, rid).world_json or "{}").get("calls", [])


def versions(db: Database, rid: str, did: str | None = None) -> list[WfData]:
    with db.read() as s:
        q = select(WfData).where(WfData.run_id == rid).order_by(WfData.seq)
        return list(s.scalars(q.where(WfData.data_id == did) if did else q))


def values(db: Database, rid: str, did: str) -> list[tuple[int, object]]:
    return [(r.iteration, json.loads(r.value_json)) for r in versions(db, rid, did)]


def decision_of(db: Database, rid: str, node: str, iteration: int = 0, kind: str = "node") -> dict:
    t = [t for t in trs(db, rid) if t.kind == kind and t.node == node and t.iteration == iteration]
    assert len(t) == 1, (node, iteration, kind, len(t))
    return json.loads(t[0].decision_json)


def restarted(db: Database) -> Engine:
    """Another process: a new engine whose adapters are rebuilt from each run's persisted fixture world."""
    return Engine(db, adapters_factory=lambda r: catalogue.adapters_for(r.fixture, catalogue.make_world(r.fixture, json.loads(r.world_json))))


async def run_lab(db: Database, d: dict, inputs: dict, **world) -> str:
    w = catalogue.make_world(GENERIC)
    w.data.update(world)
    return await catalogue.run_fixture(Engine(db), GENERIC, d, inputs=inputs, world=w)


def no_run(db: Database) -> bool:
    with db.read() as s:
        return s.scalar(select(WfRun.id)) is None


# =========================================================================== CAN-02 the default example
async def test_can02_the_default_run_matches_part_e(db):
    eng = Engine(db)
    rid = await catalogue.run_fixture(eng, "latency-default")
    r = row(db, rid)
    assert (r.status, r.exit_reason, r.revision, r.release) == ("completed", "target_met", 1, "canvas-fixture@1")
    assert out(db, rid)["outputs"] == {"final": 69, "status": "completed"}
    assert trace(db, rid) == [
        ("enter", 1, "measure", None),
        ("node", 1, "measure", "done"), ("node", 1, "compare", "done"), ("node", 1, "route", "false"),
        ("repeat", 2, "measure", None),
        ("node", 2, "measure", "done"), ("node", 2, "compare", "done"), ("node", 2, "route", "true"),
        ("exit", 2, "route", "target_met"),
        ("end", 0, "finish", "completed")]
    assert calls(db, rid) == [["fixture.measure", 100, 1], ["fixture.measure", 76, 2]]
    # the data history: one immutable version per port and iteration; no iteration 3
    assert values(db, rid, "current") == [(1, 100), (2, 76)] and values(db, rid, "round") == [(1, 1), (2, 2)]
    assert values(db, rid, "verified") == [(1, 76), (2, 69)] and values(db, rid, "saved") == [(1, 24), (2, 7)]
    assert values(db, rid, "met") == [(1, False), (2, True)] and values(db, rid, "selected") == [(1, "false"), (2, "true")]
    assert values(db, rid, "last") == [(0, 69)] and values(db, rid, "why") == [(0, "target_met")]
    assert max(v.iteration for v in versions(db, rid)) == 2
    v = {(x.data_id, x.iteration): x.id for x in versions(db, rid)}
    # each activation bound exactly the versions of its own iteration
    for it, base in ((1, 100), (2, 76)):
        m = decision_of(db, rid, "measure", it)
        assert m["inputs"]["baseline"]["version"] == v[("current", it)] and m["inputs"]["round"]["version"] == v[("round", it)]
        assert m["outputs"]["verified"]["version"] == v[("verified", it)] and m["outputs"]["saved"]["version"] == v[("saved", it)]
        c = decision_of(db, rid, "compare", it)
        assert c["op"] == "lte" and c["inputs"] == {"left": {"data": "verified", "version": v[("verified", it)],
                                                             "sha256": runtime.sha(76 if it == 1 else 69)},
                                                    "right": {"data": "goal", "version": v[("goal", 0)], "sha256": runtime.sha(70)}}
        b = decision_of(db, rid, "route", it)
        assert b["case"] == ("false" if it == 1 else "true") and b["inputs"]["selector"]["version"] == v[("met", it)]
    # the second `current` references the first `verified`
    rep = decision_of(db, rid, "measure", 2, "repeat")
    assert rep["slots"]["baseline"]["version"] == v[("current", 2)] and rep["slots"]["baseline"]["from"]["version"] == v[("verified", 1)]
    assert rep["iteration"]["version"] == v[("round", 2)]
    ex = decision_of(db, rid, "route", 2, "exit")
    assert ex["reason"] == "target_met" and ex["results"]["latency"]["from"]["version"] == v[("verified", 2)]
    assert "deniedRepeat" not in ex
    # outputs, route and operation are one commit: both outputs of an activation share its operation id
    for it in (1, 2):
        ops = {x.op_id for x in versions(db, rid) if x.data_id in ("verified", "saved") and x.iteration == it}
        assert ops == {f"{rid}:tune:{it}:measure"}
    with db.read() as s:
        assert {o.status for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))} == {"done"}


async def test_can02_replay_shows_each_round_with_its_own_values(db):
    eng = Engine(db)
    rid = await catalogue.run_fixture(eng, "latency-default")
    one, two = service.replay(eng, rid, "author", 1), service.replay(eng, rid, "author", 2)
    assert one["iterations"] == two["iterations"] == [1, 2] and one["loop"] == "tune"
    n1, n2 = one["nodes"], two["nodes"]
    assert {p: (n["inputs"][p]["value"]) for n in (n1["tune/measure"],) for p in n["inputs"]} == {"baseline": 100, "round": 1}
    assert {p: x["value"] for p, x in n1["tune/measure"]["outputs"].items()} == {"verified": 76, "saved": 24}
    assert {p: x["value"] for p, x in n1["tune/compare"]["inputs"].items()} == {"left": 76, "right": 70}
    assert n1["tune/compare"]["outputs"]["value"]["value"] is False and n1["tune/route"]["outcome"] == "false"
    assert one["round"] == {"start": {"kind": "enter", "at": "measure"},
                            "end": {"kind": "repeat", "reason": None, "repeat": "measure"}, "complete": True}
    # round 1 never shows what round 2 or the exit produced: the End is later, its inputs have no value
    assert n1["finish"]["state"] == "later" and all("value" not in x for x in n1["finish"]["inputs"].values())
    assert one["data"]["last"]["state"] != "committed" and "value" not in one["data"]["last"]
    assert one["data"]["verified"]["value"] == 76 and one["data"]["current"]["value"] == 100
    assert {p: x["value"] for p, x in n2["tune/measure"]["inputs"].items()} == {"baseline": 76, "round": 2}
    assert {p: x["value"] for p, x in n2["tune/measure"]["outputs"].items()} == {"verified": 69, "saved": 7}
    assert {p: x["value"] for p, x in n2["tune/compare"]["inputs"].items()} == {"left": 69, "right": 70}
    assert n2["tune/route"]["outcome"] == "true" and two["round"]["start"] == {"kind": "repeat", "at": "measure"}
    assert (two["round"]["end"]["kind"], two["round"]["end"]["reason"]) == ("exit", "target_met")
    assert n2["finish"]["state"] == "ran" and {p: x["value"] for p, x in n2["finish"]["inputs"].items()} == \
        {"latency": 69, "reason": "target_met"}
    # the second baseline names the first verified version as its source
    first = [x for x in versions(db, rid, "verified") if x.iteration == 1][0]
    assert two["data"]["current"]["producer"]["from"]["version"] == first.id
    for bad in (3, 0, -1):
        with pytest.raises(Exception) as e:
            service.replay(eng, rid, "author", bad)
        assert getattr(e.value, "code", None) == "NO_ITERATION"
    with pytest.raises(Exception) as e:
        service.replay(eng, rid, "author", 1, "nope")
    assert getattr(e.value, "code", None) == "NO_LOOP"


# =========================================================================== CAN-03 the threshold
async def test_can03_equality_exits_in_round_one_and_the_denied_repeat_is_kept(db):
    eng = Engine(db)
    a = await catalogue.run_fixture(eng, "latency-goal-76")
    assert (row(db, a).status, row(db, a).exit_reason, out(db, a)["outputs"]) == \
        ("completed", "target_met", {"final": 76, "status": "completed"})
    assert trace(db, a) == [("enter", 1, "measure", None), ("node", 1, "measure", "done"), ("node", 1, "compare", "done"),
                            ("node", 1, "route", "true"), ("exit", 1, "route", "target_met"), ("end", 0, "finish", "completed")]
    assert decision_of(db, a, "compare", 1)["outputs"]["value"]["sha256"] == runtime.sha(True)  # 76 <= 76
    assert calls(db, a) == [["fixture.measure", 100, 1]]

    b = await catalogue.run_fixture(eng, "latency-goal-68")
    assert (row(db, b).status, row(db, b).exit_reason, out(db, b)["outputs"]) == \
        ("partial", "budget_exhausted", {"final": 69, "status": "partial"})
    assert trace(db, b)[-3:] == [("node", 2, "route", "false"), ("exit", 2, "route", "budget_exhausted"),
                                 ("end", 0, "finish", "partial")]
    # the Branch chose the repeat; the Loop turned it into the effective exit and kept both
    last = [t for t in trs(db, b) if t.kind == "node" and t.node == "route" and t.iteration == 2][0]
    assert json.loads(last.route_json) == {"repeat": "measure"} and last.outcome == "false"
    ex = decision_of(db, b, "route", 2, "exit")
    assert (ex["reason"], ex["deniedRepeat"], ex["limit"]) == ("budget_exhausted", "measure", 2)
    assert values(db, b, "why") == [(0, "budget_exhausted")] and values(db, b, "last") == [(0, 69)]
    assert calls(db, b) == [["fixture.measure", 100, 1], ["fixture.measure", 76, 2]]  # no third measurement
    rp = service.replay(eng, b, "author", 2)
    assert rp["round"]["end"] == {"kind": "exit", "reason": "budget_exhausted", "repeat": None, "deniedRepeat": "measure", "limit": 2}
    assert rp["iterations"] == [1, 2]


# =========================================================================== CAN-04 order, duplicates, restart
async def test_can04_input_order_duplicates_and_restart(db):
    eng = Engine(db)
    d = catalogue.definition_for("latency-canvas")
    a = await catalogue.run_fixture(eng, "latency-default", inputs={"startUs": 100, "goalUs": 70})
    b = await catalogue.run_fixture(eng, "latency-default", inputs={"goalUs": 70, "startUs": 100})
    assert trace(db, a) == trace(db, b) and out(db, a)["outputs"] == out(db, b)["outputs"]
    assert [(x.data_id, x.iteration, x.sha256) for x in versions(db, a)] == [(x.data_id, x.iteration, x.sha256) for x in versions(db, b)]
    # one of the two inputs alone starts nothing (no premature work)
    for partial in ({"startUs": 100}, {"goalUs": 70}):
        with pytest.raises(DefinitionError) as e:
            catalogue.start_fixture(eng, "latency-default", d, inputs=partial)
        assert [p["code"] for p in e.value.problems] == ["missing_input"]
    with db.read() as s:
        assert sorted(s.scalars(select(WfRun.id))) == sorted([a, b])

    # stop after the first Measure committed; a duplicate of its notification arrives; then the process restarts
    rid = catalogue.start_fixture(eng, "latency-default")
    await eng.drive(rid, until=lambda r: r.loop == "tune" and r.node == "measure")
    stale = eng.load(rid)
    await eng.drive(rid, until=lambda r: r.node == "compare")
    # both outputs and the route were committed together
    assert values(db, rid, "verified") == [(1, 76)] and values(db, rid, "saved") == [(1, 24)]
    assert trace(db, rid)[-1] == ("node", 1, "measure", "done") and eng.load(rid).node == "compare"
    before = (len(versions(db, rid)), len(trs(db, rid)), calls(db, rid))
    with pytest.raises(Conflict):
        await runtime.step(eng, stale)
    assert (len(versions(db, rid)), len(trs(db, rid)), calls(db, rid)) == before
    eng2 = restarted(db)
    with pytest.raises(Conflict):
        await runtime.step(eng2, stale)
    resumed = await eng2.recover()
    assert rid in resumed["resumed"]
    await asyncio.gather(eng2.drive(rid), eng2.drive(rid))  # two notifications of the same run
    assert (row(db, rid).status, row(db, rid).exit_reason) == ("completed", "target_met")
    assert trace(db, rid) == trace(db, a)
    # exactly one committed call per activation
    assert calls(db, rid) == [["fixture.measure", 100, 1], ["fixture.measure", 76, 2]]
    assert values(db, rid, "verified") == [(1, 76), (2, 69)] and values(db, rid, "saved") == [(1, 24), (2, 7)]
    with db.read() as s:
        ops = [o.op_id for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))]
    assert len(ops) == len(set(ops)) and f"{rid}:tune:1:measure" in ops and f"{rid}:tune:2:measure" in ops
    await eng2.drive(rid)  # a notification after the end changes nothing
    assert trace(db, rid) == trace(db, a)


# =========================================================================== CAN-05 / CAN-06 Branch and Merge
@pytest.mark.parametrize("goal,case,ran,final", [(76, "true", "lab.fast", 72), (70, "false", "lab.slow", 73)])
async def test_can06_one_task_and_one_merge_per_run(db, goal, case, ran, final):
    assert codes(branch_merge()) == []
    rid = await run_lab(db, branch_merge(), {"latencyUs": 72, "goalUs": goal})
    arm = "fast" if case == "true" else "slow"
    assert trace(db, rid) == [("node", 0, "compare", "done"), ("node", 0, "route", case), ("node", 0, arm, "done"),
                              ("node", 0, "merge", "done"), ("end", 0, "done", "completed")]
    # CAN-05: the other arm had all its data (latency) and never ran
    assert calls(db, rid) == [[ran, 72]]
    other = "slow_r" if case == "true" else "fast_r"
    assert versions(db, rid, other) == [] and out(db, rid)["outputs"] == {"final": final}
    # the Merge read only the selected arm's value
    m = decision_of(db, rid, "merge")
    mine = versions(db, rid, f"{arm}_r")[0]
    assert m["case"] == case and m["inputs"] == {"result": {"data": f"{arm}_r", "version": mine.id, "sha256": mine.sha256}}
    assert values(db, rid, "merged") == [(0, final)] and values(db, rid, "sel") == [(0, case)]
    rp = service.replay(Engine(db), rid, "author")
    assert rp["nodes"]["slow" if case == "true" else "fast"]["state"] == "skipped"
    assert rp["nodes"][arm]["state"] == "ran" and rp["data"][other]["state"] == "skipped"


async def test_can05_an_input_from_the_other_exclusive_arm_is_refused_before_dispatch(db):
    d = branch_merge()
    d["nodes"]["fast"]["in"]["latency"] = "slow_r"  # Fast needs what only the false arm produces
    bad = [e for e in errs(d) if e["code"] == "unsatisfied_dependency"]
    assert [(e["path"], e["node"], e["port"]) for e in bad] == [("nodes.fast.in.latency", "fast", "latency")]
    assert "slow" in bad[0]["message"] and bad[0].get("repair")
    with pytest.raises(DefinitionError):
        catalogue.start_fixture(Engine(db), GENERIC, d, inputs={"latencyUs": 72, "goalUs": 76})
    assert no_run(db)
    # a Merge case that names the other arm's value is refused the same way
    d = branch_merge()
    d["nodes"]["merge"]["cases"]["true"]["result"] = "slow_r"
    assert ("nodes.merge.cases.true.result", "unsatisfied_dependency") in codes(d)
    # the same rule at dispatch: with the validator out of the way the activation halts, the handler never runs
    d = branch_merge()
    d["nodes"]["fast"]["in"]["latency"] = "slow_r"
    eng = Engine(db)
    orig = grammar._V.graph
    try:
        grammar._V.graph = lambda self, sigs, entry, *a, **k: set(sigs)  # type: ignore[method-assign]
        rid = await catalogue.run_fixture(eng, GENERIC, d, inputs={"latencyUs": 72, "goalUs": 76})
    finally:
        grammar._V.graph = orig  # type: ignore[method-assign]
    assert (row(db, rid).status, out(db, rid)["exitReason"]) == ("failed", "unsatisfied_dependency")
    assert calls(db, rid) == [] and [t[2] for t in trace(db, rid) if t[0] == "node"] == ["compare", "route"]


# =========================================================================== CAN-07 Fork and Join
async def test_can07_no_early_join_one_join_after_both_in_arm_order(db):
    assert codes(fork_join()) == []
    eng = Engine(db)
    rid = catalogue.start_fixture(eng, GENERIC, fork_join(), inputs={"latencyUs": 72})
    await eng.drive(rid, until=lambda r: r.node == "left")
    stale = eng.load(rid)
    await eng.drive(rid, until=lambda r: r.node == "right")  # the first arm completed; "crash"
    assert [t[2] for t in trace(db, rid)] == ["fork", "left"] and calls(db, rid) == [["lab.left", 72]]
    eng2 = restarted(db)
    with pytest.raises(Conflict):  # the first arm's notification again, before the second arrives
        await runtime.step(eng2, stale)
    assert [t[2] for t in trace(db, rid)] == ["fork", "left"] and calls(db, rid) == [["lab.left", 72]]
    assert versions(db, rid, "completed") == [] and eng2.load(rid).status == "running"
    assert rid in (await eng2.recover())["resumed"]
    assert trace(db, rid) == [("node", 0, "fork", "opened"), ("node", 0, "left", "done"), ("node", 0, "right", "done"),
                              ("node", 0, "join", "done"), ("end", 0, "done", "completed")]
    assert calls(db, rid) == [["lab.left", 72], ["lab.right", 72]]
    assert values(db, rid, "opened") == [(0, ["left", "right"])] and values(db, rid, "completed") == [(0, ["left", "right"])]
    j = decision_of(db, rid, "join")
    assert j["arms"] == ["left", "right"] and set(j["inputs"]) == {"a", "b"}
    assert decision_of(db, rid, "left")["arm"] == {"fork": "fork", "completed": "left", "opened": "right"}
    # the arm order is the declared one, whatever the node ids are
    other = await run_lab(db, fork_join(("right", "left")), {"latencyUs": 72})
    assert values(db, other, "completed") == [(0, ["right", "left"])]
    assert [c[0] for c in calls(db, other)] == ["lab.right", "lab.left"]


@pytest.mark.parametrize("failing,ran", [("lab.right", ["fork", "left"]), ("lab.left", ["fork"])])
async def test_can07_a_failed_arm_has_no_success_path(db, failing, ran):
    rid = await run_lab(db, fork_join(), {"latencyUs": 72}, fail={failing: True})
    r = row(db, rid)
    assert r.status == "failed" and out(db, rid)["exitReason"] == "invalid_input"
    assert [t[2] for t in trace(db, rid) if t[0] == "node"] == ran
    assert not [t for t in trace(db, rid) if t[2] in ("join", "done") and t[0] in ("node", "end")]
    assert versions(db, rid, "completed") == [] and versions(db, rid, "final") == []
    assert "outputs" not in out(db, rid) or not out(db, rid)["outputs"]


def test_can07_a_join_needs_every_arm():
    d = fork_join()
    d["nodes"]["left"]["next"]["done"] = {"node": "done"}  # an arm that leaves without arriving at the Join
    got = codes(d)
    assert got and all(p.startswith("nodes.") for p, _ in got)
    d = fork_join()
    d["nodes"]["fork"]["arms"].append({"id": "left", "node": "right"})
    assert ("nodes.fork.arms.2.id", "duplicate_arm") in codes(d)


async def test_can07_an_early_join_halts_at_dispatch_too(db, monkeypatch):
    """With the validator out of the way an arm that reaches a second Join before the other arm ran is stopped there."""
    d = fork_join()
    d["nodes"]["early"] = {"kind": "join", "fork": "fork", "in": {"a": "left_r"}, "out": {"completedArms": "early_c"},
                           "next": {"done": {"node": "done"}}}
    d["data"]["early_c"] = {"type": "ArmList"}
    d["nodes"]["left"]["next"]["done"] = {"node": "early"}
    assert ("nodes.early", "fork_crossing") in codes(d)
    monkeypatch.setattr(grammar.P, "e", lambda self, *a, **k: None)
    rid = await run_lab(db, d, {"latencyUs": 80})
    assert (row(db, rid).status, out(db, rid)["exitReason"]) == ("failed", "join_incomplete")
    assert [c[0] for c in calls(db, rid)] == ["lab.left"] and versions(db, rid, "early_c") == []


# =========================================================================== CAN-09 six broken imports
def _canvas() -> dict:
    return catalogue.definition_for("latency-canvas")


def _wrong_unit(d):
    d["nodes"]["tune"]["data"]["verified"]["type"] = "LatencyMs"


def _two_producers(d):
    d["nodes"]["tune"]["nodes"]["measure"]["out"]["saved"] = "verified"


def _dangling(d):
    d["nodes"]["tune"]["nodes"]["compare"]["in"]["left"] = "nope"


def _no_feedback(d):
    d["nodes"]["tune"]["slots"]["baseline"]["feedback"] = {}


def _control_cycle(d):
    d["nodes"]["tune"]["nodes"]["route"]["next"]["false"] = {"node": "measure"}


def _data_cycle(d):
    d["nodes"]["tune"]["nodes"]["measure"]["in"]["baseline"] = "verified"


CAN09 = {"wrong unit": (_wrong_unit, "unit_mismatch"), "two producers": (_two_producers, "duplicate_output"),
         "dangling data id": (_dangling, "dangling_data"), "missing repeat mapping": (_no_feedback, "missing_feedback"),
         "control cycle": (_control_cycle, "cycle"), "data cycle": (_data_cycle, "data_cycle")}


@pytest.mark.parametrize("name", list(CAN09))
def test_can09_each_broken_graph_names_its_path_and_a_repair(db, name):
    change, code = CAN09[name]
    reg = "canvas-fixture@1" if name != "wrong unit" else LAB  # only the lab release has a millisecond type
    d = _canvas()
    d["registry"] = reg
    assert codes(d) == []
    change(d)
    hit = [e for e in errs(d) if e.get("code") == code]
    assert hit, codes(d)
    e = hit[0]
    assert e["path"].startswith("nodes.tune") and e.get("node", "").startswith("tune") and e.get("repair"), e
    with pytest.raises(DefinitionError):
        catalogue.start_fixture(Engine(db), catalogue.generic(reg), d, inputs={"startUs": 100, "goalUs": 70})
    assert no_run(db)


# =========================================================================== CAN-10 delayed value, crash after feedback
async def test_can10_a_delayed_round_and_a_crash_after_the_feedback_commit(db):
    eng = Engine(db)
    w = catalogue.make_world("latency-default")
    w.data["transient"] = {"1": 1}  # the first-round measurement is late once
    rid = catalogue.start_fixture(eng, "latency-default", world=w)
    await eng.drive(rid, until=lambda r: r.loop == "tune" and r.node == "measure")
    stale = eng.load(rid)  # the first-round activation
    await eng.drive(rid, until=lambda r: r.iteration == 2)  # the feedback and the next activation are committed; "crash"
    assert [t[0] for t in trace(db, rid)] == ["enter", "retry", "node", "node", "node", "repeat"]
    cur = eng.load(rid)
    assert (cur.loop, cur.node, cur.iteration) == ("tune", "measure", 2)
    assert values(db, rid, "current") == [(1, 100), (2, 76)] and values(db, rid, "round") == [(1, 1), (2, 2)]
    before = (len(versions(db, rid)), len(trs(db, rid)), calls(db, rid))
    eng2 = restarted(db)
    for e in (eng, eng2):  # the delayed first-round value is delivered again after round 2 was entered
        with pytest.raises(Conflict):
            await runtime.step(e, stale)
    assert (len(versions(db, rid)), len(trs(db, rid)), calls(db, rid)) == before
    assert rid in (await eng2.recover())["resumed"]
    assert (row(db, rid).status, row(db, rid).exit_reason, out(db, rid)["outputs"]["final"]) == ("completed", "target_met", 69)
    # the second Measure saw 76 and round 2, once; no earlier value replaced an input
    assert calls(db, rid) == [["fixture.measure", 100, 1], ["fixture.measure", 76, 2]]
    assert values(db, rid, "current") == [(1, 100), (2, 76)] and values(db, rid, "verified") == [(1, 76), (2, 69)]
    v = {(x.data_id, x.iteration): x.id for x in versions(db, rid)}
    m2 = decision_of(db, rid, "measure", 2)
    assert m2["inputs"]["baseline"]["version"] == v[("current", 2)] and m2["inputs"]["round"]["version"] == v[("round", 2)]
    assert decision_of(db, rid, "measure", 2, "repeat")["slots"]["baseline"]["from"]["version"] == v[("verified", 1)]
    assert len([t for t in trs(db, rid) if t.kind == "repeat"]) == 1


# =========================================================================== CAN-11 private reviewer data
def test_can11_private_data_cannot_reach_the_writer_or_route_a_lower_viewer():
    assert codes(private()) == []
    # reviewer data → Writer
    d = private()
    d["data"]["draft"] = {"type": "LatencyUs"}
    d["nodes"]["compare"]["next"]["done"] = {"node": "write"}
    d["nodes"]["write"] = task("lab.write", {"note": "note"}, {"result": "draft"}, "done")
    hit = [e for e in errs(d) if e["path"] == "nodes.write.in.note"]
    assert [e["code"] for e in hit] == ["restricted_transfer"] and hit[0].get("repair")
    # a Decision derived from it → a task an ordinary viewer sees
    d = private()
    d["data"]["shown"] = {"type": "LatencyUs"}
    d["nodes"]["compare"]["next"]["done"] = {"node": "notify"}
    d["nodes"]["notify"] = task("lab.notify", {"flag": "met", "latency": "latency"}, {"result": "shown"}, "done")
    hit = [e for e in errs(d) if e["path"] == "nodes.notify.in.flag"]
    assert [e["code"] for e in hit] == ["restricted_transfer"] and "derived from restricted data" in hit[0]["message"]
    # … and a Branch on it (the route taken would disclose it)
    d = private()
    d["data"]["sel"] = {"type": "Case"}
    d["nodes"]["compare"]["next"]["done"] = {"node": "route"}
    d["nodes"]["route"] = {"kind": "branch", "in": {"selector": "met"}, "out": {"selected": "sel"},
                           "next": {"true": {"node": "done"}, "false": {"node": "done"}}}
    assert ("nodes.route.in.selector", "restricted_disclosure") in codes(d)


@pytest.mark.parametrize("target", ["write", "notify", "route"])
async def test_can11_the_same_transfers_are_denied_at_dispatch(db, monkeypatch, target):
    d = private()
    d["nodes"]["compare"]["next"]["done"] = {"node": target}
    if target == "write":
        d["data"]["draft"] = {"type": "LatencyUs"}
        d["nodes"]["write"] = task("lab.write", {"note": "note"}, {"result": "draft"}, "done")
    elif target == "notify":
        d["data"]["shown"] = {"type": "LatencyUs"}
        d["nodes"]["notify"] = task("lab.notify", {"flag": "met", "latency": "latency"}, {"result": "shown"}, "done")
    else:
        d["data"]["sel"] = {"type": "Case"}
        d["nodes"]["route"] = {"kind": "branch", "in": {"selector": "met"}, "out": {"selected": "sel"},
                               "next": {"true": {"node": "done"}, "false": {"node": "done"}}}
    monkeypatch.setattr(grammar._V, "authority", lambda self: None)  # the validator's check is out of the way
    rid = await run_lab(db, d, {"latencyUs": 72, "goalUs": 70})
    assert (row(db, rid).status, out(db, rid)["exitReason"]) == ("failed", "access_denied")
    assert calls(db, rid) == [["lab.review", 72]]  # the denied consumer never ran
    assert [t[2] for t in trace(db, rid) if t[0] == "node"] == ["review", "compare"]
    assert versions(db, rid, "sel") == [] and versions(db, rid, "draft") == [] and versions(db, rid, "shown") == []


async def test_can11_values_case_and_lineage_stay_out_of_unauthorized_views(db):
    eng = Engine(db)
    rid = await run_lab(db, private(), {"latencyUs": 72, "goalUs": 70})
    assert row(db, rid).status == "completed"
    assert values(db, rid, "note") == [(0, 72)] and values(db, rid, "met") == [(0, False)]  # stored for the reviewer
    # the transition log names the versions but carries neither digest nor result of the restricted values
    c = decision_of(db, rid, "compare")
    assert "sha256" not in c["inputs"]["left"] and "sha256" not in c["outputs"]["value"] and "sha256" in c["inputs"]["right"]
    assert "sha256" not in decision_of(db, rid, "review")["outputs"]["note"]
    t = [t for t in trs(db, rid) if t.node == "compare"][0]
    assert not t.note  # "note lte goal: false" would disclose the comparison
    hidden = {"restricted": "reviewer"}
    stored = {x.data_id: x.sha256 for x in versions(db, rid)}
    data = {v["data"]: v for v in service.run_data(eng, rid, "author")["versions"]}
    assert data["latency"]["value"] == 72 and data["goal"]["value"] == 70 and data["latency"]["sha256"] == stored["latency"]
    for did in ("note", "met"):
        # neither the value nor a digest that would confirm a guess of it
        assert data[did]["value"] == hidden and data[did]["reduced"] and data[did]["sha256"] != stored[did], data[did]
        assert data[did]["visibility"] == "reviewer"
    rp = service.replay(eng, rid, "author")
    assert rp["data"]["note"]["value"] == hidden and rp["data"]["met"]["value"] == hidden
    assert rp["nodes"]["compare"]["outputs"]["value"]["value"] == hidden
    assert rp["nodes"]["compare"]["inputs"]["left"]["value"] == hidden and rp["nodes"]["compare"]["inputs"]["right"]["value"] == 70
    for view in (service.run_data(eng, rid, "author"), rp):
        assert stored["met"] not in json.dumps(view)  # (the note's digest is the public latency's: the same number)
    # the reviewer sees them
    full = {v["data"]: v for v in service.run_data(eng, rid, "reviewer")["versions"]}
    assert full["note"]["value"] == 72 and full["met"]["value"] is False
    assert service.replay(eng, rid, "reviewer")["nodes"]["compare"]["outputs"]["value"]["value"] is False


# =========================================================================== CAN-14 a grant is not a value
async def test_can14_a_true_value_alone_has_no_effect_authority(db, monkeypatch):
    assert codes(promote(True)) == []
    ok = await run_lab(db, promote(True), {"latencyUs": 72, "goalUs": 80})
    assert row(db, ok).status == "completed" and calls(db, ok)[-1] == ["lab.promote", 72, True]
    assert json.loads(row(db, ok).world_json)["promoted"] == [72]
    # validation: the ordinary Boolean is refused at the privileged port
    hit = [e for e in errs(promote(False)) if e["code"] == "missing_grant"]
    assert [(e["path"], e["node"], e["port"]) for e in hit] == [("nodes.promote.in.approved", "promote", "approved")]
    assert hit[0].get("repair")
    eng = Engine(db)
    with pytest.raises(DefinitionError):
        catalogue.start_fixture(eng, GENERIC, promote(False), inputs={"latencyUs": 72, "goalUs": 80})
    # dispatch: the same graph past the validator halts before the action, although the value is true
    monkeypatch.setattr(grammar._V, "authority", lambda self: None)
    rid = await run_lab(db, promote(False), {"latencyUs": 72, "goalUs": 80})
    assert (row(db, rid).status, out(db, rid)["exitReason"]) == ("failed", "missing_grant")
    assert values(db, rid, "plain") == [(0, True)]
    assert calls(db, rid) == [["lab.verify", 72, 80]] and "promoted" not in json.loads(row(db, rid).world_json)
    assert versions(db, rid, "promoted") == []


def test_control_nodes_take_no_handler_skill_or_authority():
    for kind, node in (("decision", "compare"), ("branch", "route"), ("merge", "merge")):
        for extra in ("handler", "role", "skill"):
            d = branch_merge()
            d["nodes"][node][extra] = "lab.fast"
            assert (f"nodes.{node}.{extra}", "unknown_field") in codes(d), (kind, extra)
    d = copy.deepcopy(fork_join())
    d["nodes"]["join"]["handler"] = "lab.fast"
    assert ("nodes.join.handler", "unknown_field") in codes(d)


# =========================================================================== through the product's API
W = "/api/v1/workflows"


async def install(api, tid: str) -> dict:
    r = await api.post(f"{W}/templates/{tid}")
    assert r.status_code == 201, r.text
    return r.json()["definition"]


async def run_api(api, wf: str, body: dict | None = None, status: int = 201) -> dict:
    r = await api.post(f"{W}/{wf}/runs?wait=true", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


async def steps_api(api, rid: str) -> list[tuple]:
    got = (await api.get(f"{W}/runs/{rid}")).json()
    return [(t["kind"], t["iteration"], t["node"], t["outcome"]) for t in got["transitions"] if t["kind"] != "start"]


def problems(r) -> list[dict]:
    return r.json()["error"]["details"]["problems"]


async def n_runs(api) -> int:
    return len((await api.get(f"{W}/runs/list")).json()["runs"])


PART_E = [("enter", 1, "measure", None),
          ("node", 1, "measure", "done"), ("node", 1, "compare", "done"), ("node", 1, "route", "false"),
          ("repeat", 2, "measure", None),
          ("node", 2, "measure", "done"), ("node", 2, "compare", "done"), ("node", 2, "route", "true"),
          ("exit", 2, "route", "target_met"), ("end", 0, "finish", "completed")]


async def test_can08_shared_identity_layout_only_and_a_disconnected_input(running_app):
    h = await running_app()
    api = h.api
    d = await install(api, "latency-canvas")
    wf = f"{W}/latency-canvas"
    # one more consumer of `verified`: a second Decision in the round (verified <= start)
    d2 = copy.deepcopy(d)
    tune = d2["nodes"]["tune"]
    tune["data"]["improved"] = {"type": "Boolean"}
    tune["nodes"]["measure"]["next"]["done"] = {"node": "check"}
    tune["nodes"]["check"] = {"kind": "decision", "op": "lte", "in": {"left": "verified", "right": "start"},
                              "out": {"value": "improved"}, "next": {"done": {"node": "compare"}}}
    r = await api.put(wf, json={"definition": d2, "baseRevision": 1})
    assert r.status_code == 200 and r.json()["created"] and r.json()["definition"]["revision"] == 2, r.text
    run = await run_api(api, "latency-canvas")
    assert (run["status"], run["exitReason"], run["revision"]) == ("completed", "target_met", 2)
    data = (await api.get(f"{W}/runs/{run['id']}/data")).json()["versions"]
    ver = [v for v in data if v["data"] == "verified"]
    assert [(v["iteration"], v["value"]) for v in ver] == [(1, 76), (2, 69)]  # still one version per round
    for v in ver:  # both Decisions read that one version (and the Loop's feedback / result)
        readers = {(c["node"], c["port"]) for c in v["consumers"]}
        assert {("tune/check", "left"), ("tune/compare", "left")} <= readers, readers
    assert ("tune", "slots.baseline.feedback.measure") in {(c["node"], c["port"]) for c in ver[0]["consumers"]}
    assert ("tune", "publish.target_met.latency") in {(c["node"], c["port"]) for c in ver[1]["consumers"]}

    # fold and expand every value, move a node: layout only
    ids = ["start", "goal", "last", "why", "final", "status", "current", "round", "verified", "saved", "met", "selected", "improved"]
    for folded in (False, True):
        lay = {"nodes": {"tune/measure": {"x": 40, "y": 60}, "nope": {"x": 1, "y": 1}},
               "data": {i: {"folded": folded, "x": 10, "y": 20} for i in ids} | {"ghost": {"folded": False}},
               "view": {"mode": "data", "zoom": 1.5, "x": 3, "y": 4}}
        assert (await api.put(f"{wf}/layout", json={"layout": lay})).status_code == 200
        got = (await api.get(wf)).json()
        assert got["definition"]["revision"] == 2 and [x["revision"] for x in got["revisions"]] == [1, 2]
        assert got["layout"]["nodes"] == {"tune/measure": {"x": 40.0, "y": 60.0}}  # unknown paths are dropped
        assert set(got["layout"]["data"]) == set(ids) and {v["folded"] for v in got["layout"]["data"].values()} == {folded}
        assert got["layout"]["view"] == {"mode": "data", "zoom": 1.5, "x": 3, "y": 4}
    same = await api.put(wf, json={"definition": got["definition"], "layout": {"nodes": {"finish": {"x": 5, "y": 6}}}, "baseRevision": 2})
    assert same.status_code == 200 and not same.json()["created"] and same.json()["definition"]["revision"] == 2
    exp = (await api.get(f"{wf}/export")).json()
    assert exp["definition"] == got["definition"] and "layout" not in json.dumps(exp["definition"])
    assert exp["layout"]["nodes"] == {"finish": {"x": 5.0, "y": 6.0}}
    assert (await api.put(f"{wf}/layout", json={"layout": {"nodes": [1]}})).json()["error"]["code"] == "BAD_LAYOUT"

    # disconnect the other consumer: Compare loses its required left input
    d3 = copy.deepcopy(got["definition"])
    del d3["nodes"]["tune"]["nodes"]["compare"]["in"]["left"]
    r = await api.put(wf, json={"definition": d3, "baseRevision": 2})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_DEFINITION", r.text
    hit = [p for p in problems(r) if p["path"].startswith("nodes.tune.nodes.compare")]
    assert [(p["code"], p["node"], p["port"]) for p in hit] == [("missing_port", "tune/compare", "left")] and hit[0]["repair"], r.text
    # it is kept as a draft with that diagnostic; nothing runs from it; the head revision is untouched
    dr = await api.put(f"{wf}/draft", json={"definition": d3, "baseRevision": 2})
    assert dr.status_code == 200 and not dr.json()["valid"], dr.text
    assert [p["code"] for p in dr.json()["errors"] if p["path"].startswith("nodes.tune.nodes.compare")] == ["missing_port"]
    got = (await api.get(wf)).json()
    assert got["definition"]["revision"] == 2 and got["draft"]["token"] == dr.json()["token"] and not got["draft"]["valid"]
    before = await n_runs(api)
    again = await run_api(api, "latency-canvas")  # the head still runs; the draft never does
    assert again["revision"] == 2 and await n_runs(api) == before + 1


def _dup_cases(text: str) -> str:
    return text.replace('"false": {"repeat": "measure"}', '"true": {"repeat": "measure"}')


async def test_can09_broken_imports_are_refused_with_path_and_repair(running_app):
    h = await running_app()
    api = h.api
    for name, (change, code) in CAN09.items():
        d = _canvas()
        d["id"] = "broken-" + name.replace(" ", "-")
        if name == "wrong unit":
            d["registry"] = LAB
        change(d)
        r = await api.post(f"{W}/import", json={"text": json.dumps(d)})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_DEFINITION", (name, r.text)
        hit = [p for p in problems(r) if p.get("code") == code]
        assert hit and hit[0]["path"].startswith("nodes.tune") and hit[0].get("repair"), (name, r.text)
        v = (await api.post(f"{W}/validate", json={"definition": d})).json()
        assert not v["valid"] and code in [p.get("code") for p in v["errors"]]
        assert (await api.get(f"{W}/{d['id']}")).status_code == 404
        assert (await api.post(f"{W}/{d['id']}/runs?wait=true", json={})).status_code == 404
    # duplicate cases: the same case key twice in the file (a JSON object would silently keep the last)
    src = (canvas.DIR / "latency-canvas.json").read_text()
    text = _dup_cases(src).replace('"id": "latency-canvas"', '"id": "broken-duplicate-cases"')
    assert text != src and text.count('"true":') == 2
    r = await api.post(f"{W}/import", json={"text": text})
    assert r.status_code == 400, r.text
    p = problems(r)
    assert [(x["path"], x["code"], x["node"]) for x in p] == [("nodes.tune.nodes.route.next.true", "duplicate_case", "tune/route")]
    assert p[0]["repair"]
    assert not (await api.post(f"{W}/validate", json={"text": text})).json()["valid"]
    assert (await api.get(f"{W}/broken-duplicate-cases")).status_code == 404
    # … and a Merge with two rows for one case
    d = branch_merge()
    text = json.dumps(d).replace('"false": {"result": "slow_r"}', '"true": {"result": "slow_r"}')
    r = await api.post(f"{W}/import", json={"text": text})
    assert r.status_code == 400 and problems(r)[0]["path"] == "nodes.merge.cases.true", r.text
    assert problems(r)[0]["code"] == "duplicate_case"
    assert await n_runs(api) == 0
    lst = (await api.get(W)).json()["workflows"]
    assert not [w for w in lst if w["id"].startswith("broken") or w["id"] == "lab"]


async def test_can13_an_input_change_keeps_the_revision_a_route_edit_creates_one(running_app):
    h = await running_app()
    api = h.api
    d = await install(api, "latency-canvas")
    wf = f"{W}/latency-canvas"
    a = await run_api(api, "latency-canvas")
    b = await run_api(api, "latency-canvas", {"inputs": {"goalUs": 76}})  # only the threshold
    assert (a["revision"], b["revision"]) == (1, 1) and (b["status"], b["exitReason"]) == ("completed", "target_met")
    assert await steps_api(api, a["id"]) == PART_E and len(await steps_api(api, b["id"])) == 6
    got = (await api.get(wf)).json()
    assert [x["revision"] for x in got["revisions"]] == [1] and got["definition"] == d
    # the false route edited in a draft: nothing changes until it is published
    d2 = copy.deepcopy(d)
    d2["nodes"]["tune"]["nodes"]["route"]["next"]["false"] = {"exit": "budget_exhausted"}
    dr = await api.put(f"{wf}/draft", json={"definition": d2, "baseRevision": 1})
    assert dr.status_code == 200 and dr.json()["valid"], dr.text
    assert (await api.get(wf)).json()["definition"]["revision"] == 1
    assert (await run_api(api, "latency-canvas"))["revision"] == 1
    pub = await api.put(wf, json={"definition": d2, "baseRevision": 1})
    assert pub.status_code == 200 and pub.json()["created"] and pub.json()["definition"]["revision"] == 2
    assert (await api.get(f"{wf}/draft")).json()["error"]["code"] == "NO_DRAFT"  # publishing consumed the draft
    c = await run_api(api, "latency-canvas")
    assert (c["revision"], c["status"], c["exitReason"]) == (2, "partial", "budget_exhausted")
    assert await steps_api(api, c["id"]) == [("enter", 1, "measure", None), ("node", 1, "measure", "done"),
                                             ("node", 1, "compare", "done"), ("node", 1, "route", "false"),
                                             ("exit", 1, "route", "budget_exhausted"), ("end", 0, "finish", "partial")]
    # the original revision: still stored, still runs the same, and its finished run replays from its own pin
    assert (await api.get(f"{wf}?revision=1")).json()["definition"] == d
    old = await run_api(api, "latency-canvas", {"revision": 1})
    assert old["revision"] == 1 and await steps_api(api, old["id"]) == PART_E
    ra = (await api.get(f"{W}/runs/{a['id']}")).json()
    assert ra["definition"] == d and ra["revision"] == 1
    rp = (await api.get(f"{W}/runs/{a['id']}/replay?iteration=1")).json()
    assert rp["revision"] == 1 and rp["nodes"]["tune/route"]["outcome"] == "false" and rp["round"]["end"]["kind"] == "repeat"
    # a stale writer (still on revision 1) is refused; nothing is stored
    r = await api.put(wf, json={"definition": d, "baseRevision": 1})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION", r.text
    assert [x["revision"] for x in (await api.get(wf)).json()["revisions"]] == [1, 2]


async def test_replay_through_the_api(running_app):
    h = await running_app()
    api = h.api
    await install(api, "latency-canvas")
    run = await run_api(api, "latency-canvas", {"fixture": "latency-goal-68"})
    assert (run["status"], run["exitReason"]) == ("partial", "budget_exhausted")
    base = f"{W}/runs/{run['id']}/replay"
    two = (await api.get(f"{base}?iteration=2")).json()
    assert two["round"]["end"] == {"kind": "exit", "reason": "budget_exhausted", "repeat": None, "deniedRepeat": "measure", "limit": 2}
    assert two["nodes"]["finish"]["state"] == "ran" and two["viewer"] == "author"
    one = (await api.get(f"{base}?iteration=1&loop=tune")).json()
    assert one["nodes"]["finish"]["state"] == "later" and one["data"]["current"]["value"] == 100
    for q, code, status in (("?iteration=3", "NO_ITERATION", 404), ("?iteration=1&loop=x", "NO_LOOP", 404),
                            ("?as=nobody", "BAD_VIEWER", 400)):
        r = await api.get(base + q)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text
    assert (await api.get(f"{W}/runs/nope/replay")).status_code == 404


async def test_vis03_a_disconnected_draft_persists_cannot_run_and_runs_once_repaired(running_app):
    h = await running_app()
    api = h.api
    d = _canvas()
    d["id"] = "my-canvas"
    del d["nodes"]["tune"]["nodes"]["measure"]["in"]["round"]  # a required port left unconnected
    wf = f"{W}/my-canvas"
    r = await api.put(f"{wf}/draft", json={"definition": d, "baseRevision": 0, "layout": {"nodes": {"tune/measure": {"x": 1, "y": 2}}}})
    assert r.status_code == 200 and not r.json()["valid"], r.text
    tok = r.json()["token"]
    bad = [p for p in r.json()["errors"] if p["path"].startswith("nodes.tune.nodes.measure")]
    assert [(p["code"], p.get("port")) for p in bad] == [("missing_port", "round")] and bad[0].get("repair")
    # it is listed and reopens as a draft; there is no revision; dispatch is refused
    row = [w for w in (await api.get(W)).json()["workflows"] if w["id"] == "my-canvas"]
    assert len(row) == 1 and row[0]["revision"] is None and row[0]["draft"] is True
    got = (await api.get(wf)).json()
    assert got["definition"] is None and got["revisions"] == [] and got["draft"]["definition"] == d
    assert got["draft"]["layout"]["nodes"] == {"tune/measure": {"x": 1.0, "y": 2.0}}
    r = await api.post(f"{wf}/runs?wait=true", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DRAFT_ONLY", r.text
    assert [p["code"] for p in problems(r)] == [p["code"] for p in got["draft"]["errors"]]
    assert (await api.put(wf, json={"definition": d, "baseRevision": 0})).status_code == 400
    assert await n_runs(api) == 0
    # two editors: the one holding the old token is refused and the stored draft is not replaced
    d_ok = copy.deepcopy(d)
    d_ok["nodes"]["tune"]["nodes"]["measure"]["in"]["round"] = "round"
    for token in (None, "stale-token"):
        r = await api.put(f"{wf}/draft", json={"definition": d_ok, "token": token})
        assert r.status_code == 409 and r.json()["error"]["code"] == "DRAFT_CONFLICT", r.text
    assert (await api.get(f"{wf}/draft")).json()["definition"] == d
    # repaired: the diagnostic clears, it publishes as revision 1 and runs
    r = await api.put(f"{wf}/draft", json={"definition": d_ok, "token": tok})
    assert r.status_code == 200 and r.json()["valid"] and r.json()["errors"] == [] and r.json()["token"] != tok
    pub = await api.put(wf, json={"definition": d_ok, "baseRevision": 0})
    assert pub.status_code == 200 and pub.json()["definition"]["revision"] == 1, pub.text
    got = (await api.get(wf)).json()
    assert got["draft"] is None and got["errors"] == []
    assert got["layout"]["nodes"] == {"tune/measure": {"x": 1.0, "y": 2.0}}  # publishing kept the draft's placement
    run = await run_api(api, "my-canvas", {"inputs": {"startUs": 100, "goalUs": 70}})
    assert (run["status"], run["exitReason"], run["revision"], run["fixture"]) == \
        ("completed", "target_met", 1, "release:canvas-fixture@1")
    assert await steps_api(api, run["id"]) == PART_E
    # a draft that was published elsewhere is gone for the editor that still holds its token
    r = await api.put(f"{wf}/draft", json={"definition": d_ok, "token": tok})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DRAFT_CONFLICT"
    for body, code in (({"definition": dict(d_ok, id="other")}, "ID_MISMATCH"), ({"definition": dict(d_ok, schemaVersion=9)}, "BAD_SCHEMA")):
        assert (await api.put(f"{wf}/draft", json=body)).json()["error"]["code"] == code
    assert (await api.put(f"{W}/Bad%20Id/draft", json={"definition": dict(d_ok, id="Bad Id")})).json()["error"]["code"] == "BAD_ID"
    # publishing assigns the revision: a draft that names none is not faulted for it
    bare = {k: v for k, v in d_ok.items() if k != "revision"}
    r = await api.put(f"{wf}/draft", json={"definition": bare})
    assert r.status_code == 200 and r.json()["valid"] and r.json()["baseRevision"] == 1, r.text
    assert (await api.delete(f"{wf}/draft")).status_code == 200
    # deleting the workflow removes its draft and layout too
    await api.put(f"{wf}/draft", json={"definition": d, "baseRevision": 1})
    assert (await api.delete(wf)).status_code == 200
    assert (await api.get(wf)).status_code == 404 and (await api.get(f"{wf}/draft")).status_code == 404


async def test_dat07_fold_pin_and_expose_one_of_100_counters(running_app):
    h = await running_app()
    api = h.api
    d = await install(api, "counter-fold")
    wf = f"{W}/counter-fold"
    assert list(d["nodes"]["pick_first"]["in"]) == ["source", "id"] and len(d["data"]) == 4
    base = await run_api(api, "counter-fold")
    assert base["status"] == "completed" and base["fixture"] == "counters-100"
    data = (await api.get(f"{W}/runs/{base['id']}/data")).json()["versions"]
    coll = [v for v in data if v["data"] == "counters"]
    assert len(coll) == 1 and len(coll[0]["value"]["counters"]) == 100  # one collection value, not 100
    # pinning a row is layout: no revision
    lay = {"data": {"counters": {"folded": True, "pinned": ["c042"], "x": 1, "y": 2}}}
    assert (await api.put(f"{wf}/layout", json={"layout": lay})).status_code == 200
    got = (await api.get(wf)).json()
    assert got["layout"]["data"]["counters"] == {"folded": True, "pinned": ["c042"], "x": 1.0, "y": 2.0}
    assert got["definition"] == d and [x["revision"] for x in got["revisions"]] == [1]
    # exposing the pinned row: previewed, then committed as a new revision with ONE visible typed projection
    body = {"source": "counters", "field": "counters", "row": "c042", "consumer": "report.counter", "revision": 1}
    pre = await api.post(f"{wf}/expose", json=body | {"dryRun": True})
    assert pre.status_code == 200 and not pre.json()["created"], pre.text
    assert (await api.get(wf)).json()["definition"]["revision"] == 1
    r = await api.post(f"{wf}/expose", json=body)
    assert r.status_code == 201 and r.json()["created"] and r.json()["definition"]["revision"] == 2, r.text
    d2, added = r.json()["definition"], r.json()["added"]
    assert d2 == dict(pre.json()["definition"], revision=2) and added == pre.json()["added"]
    new_nodes, new_data = set(d2["nodes"]) - set(d["nodes"]), set(d2["data"]) - set(d["data"])
    assert len(new_nodes) == 1 and len(new_data) == 2  # the projection task; the row id literal and its typed output
    pick = d2["nodes"][next(iter(new_nodes))]
    assert pick["kind"] == "task" and pick["handler"] == "lab.pick_counter" and pick["in"]["source"] == "counters"
    lit = d2["data"][pick["in"]["id"]]
    assert lit == {"type": "CounterId", "literal": "c042"} and d2["data"][pick["out"]["counter"]] == {"type": "Counter"}
    assert d2["nodes"]["report"]["in"]["counter"] == pick["out"]["counter"]
    assert d2["data"]["counters"] == d["data"]["counters"]  # the collection is still one data node
    assert sum(len(n.get("in") or {}) for n in d2["nodes"].values()) == 5  # no port per row
    run = await run_api(api, "counter-fold")
    assert run["revision"] == 2 and run["status"] == "completed"
    out_ = (await api.get(f"{W}/runs/{run['id']}")).json()["output"]["outputs"]
    assert out_["counter"]["id"] == "c042"
    data = (await api.get(f"{W}/runs/{run['id']}/data")).json()["versions"]
    assert len([v for v in data if v["data"] == "counters"]) == 1
    # the layout (the pin) survived the new revision; the old revision still reports the first row
    assert (await api.get(wf)).json()["layout"]["data"]["counters"]["pinned"] == ["c042"]
    old = await run_api(api, "counter-fold", {"revision": 1})
    assert (await api.get(f"{W}/runs/{old['id']}")).json()["output"]["outputs"]["counter"]["id"] == "c000"
    # access and types are checked before anything is written
    for change, status, code in (({"field": "audit"}, 403, "ACCESS_DENIED"), ({"field": "nope"}, 400, "NO_FIELD"),
                                 ({"source": "nope"}, 400, "NO_DATA"), ({"consumer": "report.nope"}, 400, "NO_CONSUMER"),
                                 ({"consumer": "pick_first.id"}, 400, "TYPE_MISMATCH")):
        r = await api.post(f"{wf}/expose", json=body | {"revision": 2} | change)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), r.text
    r = await api.post(f"{wf}/expose", json=body)  # made on revision 1: stale
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_REVISION", r.text
    assert [x["revision"] for x in (await api.get(wf)).json()["revisions"]] == [1, 2]


async def test_run01_three_workflows_one_scheduler(running_app):
    """The profile sample (schema 3, agent), the latency canvas (schema 3, control nodes) and the count loop (schema 2,
    authored) through the product's run entry point: one engine, one transition log, one operation ledger."""
    from tests.backend.test_workflows_engine4 import counting_graph, counting_registry

    h = await running_app()
    api = h.api
    from backend.app.workflows.routes import engine

    eng = engine(h.ctx)
    eng.releases["test@1"] = counting_registry()
    await install(api, "profile-analysis")
    await install(api, "latency-canvas")
    r = await api.put(f"{W}/cfg02-count", json={"definition": counting_graph("a"), "baseRevision": 0})
    assert r.status_code == 200, r.text
    r = await api.put(f"{W}/cfg02-count", json={"definition": counting_graph("b"), "baseRevision": 1})
    assert r.json()["definition"]["revision"] == 2

    async def twice(wf: str, body: dict) -> tuple[dict, dict]:
        a, b = await run_api(api, wf, body), await run_api(api, wf, body)
        ta, tb = await steps_api(api, a["id"]), await steps_api(api, b["id"])
        assert ta == tb and (a["status"], a["exitReason"], a["revision"]) == (b["status"], b["exitReason"], b["revision"])
        return a, (await api.get(f"{W}/runs/{a['id']}")).json()

    p, pd = await twice("profile-analysis", {"fixture": "profile-initial"})
    assert (p["status"], p["revision"], p["release"]) == ("completed", 1, "profile-demo@1")
    assert [t["node"] for t in pd["transitions"] if t["kind"] in ("node", "end")] == ["project", "analyze", "finish"]
    c, cd = await twice("latency-canvas", {})
    assert (c["status"], c["exitReason"], c["revision"], c["release"]) == ("completed", "target_met", 1, "canvas-fixture@1")
    assert await steps_api(api, c["id"]) == PART_E and cd["output"]["outputs"] == {"final": 69, "status": "completed"}
    one, od = await twice("cfg02-count", {"revision": 1, "inputs": {"start": 0, "limit": 6}})
    two, td = await twice("cfg02-count", {"revision": 2, "inputs": {"start": 0, "limit": 6}})
    assert (one["status"], one["revision"], od["output"]["count"]) == ("completed", 1, 6)
    assert (two["status"], two["revision"], td["output"]["count"]) == ("completed", 2, 7)
    seq = lambda x: [t["node"] for t in x["transitions"] if t["handler"] and t["kind"] != "end"]  # noqa: E731
    assert seq(od) == ["a", "b", "c", "a", "b", "c"] and seq(td) == ["a", "b", "c", "b", "c", "b", "c"]
    # one scheduler: every run is a row of the same table, driven by the same engine, with its own log and ledger
    with h.ctx.db.read() as s:
        runs = {r.id: r for r in s.scalars(select(WfRun))}
        assert len(runs) == 8 and {r.release for r in runs.values()} == {"profile-demo@1", "canvas-fixture@1", "test@1"}
        assert {r.mode for r in runs.values()} == {"fixture"}
        for rid in runs:
            assert s.scalar(select(WfTransition.id).where(WfTransition.run_id == rid).limit(1)) is not None
            assert s.scalar(select(WfOperation.op_id).where(WfOperation.run_id == rid).limit(1)) is not None
    assert engine(h.ctx) is eng
    listed = (await api.get(f"{W}/runs/list")).json()["runs"]
    assert {x["workflow"] for x in listed} == {"profile-analysis", "latency-canvas", "cfg02-count"}


def test_run01_the_automated_entry_point_runs_every_release():
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    p = subprocess.run([sys.executable, "-m", "backend.app.workflows", "run-fixtures", "--release", "all", "--json"],
                       cwd=root, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    got = {r["fixture"]: r for r in json.loads(p.stdout)}
    assert all(r["ok"] for r in got.values()) and {r["release"] for r in got.values()} >= {
        "reference@4", "reference@1", "profile-demo@1", "canvas-fixture@1", "skill-probe@1", LAB}
    for name, status, reason in (("profile-initial", "completed", None), ("latency-default", "completed", "target_met"),
                                 ("latency-goal-76", "completed", "target_met"), ("latency-goal-68", "partial", "budget_exhausted"),
                                 ("probe-default", "completed", "target_met"), ("counters-100", "completed", None)):
        assert name in got and got[name]["ok"] and got[name]["status"] == status, got.get(name)
        if reason:
            assert got[name]["exitReason"] == reason
