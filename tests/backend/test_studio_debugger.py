"""The Agent Studio debugger (MS1 D01–D03) on the reused engine: Step Into / Over / Out, gates and their commands,
the run-wide hold, after-phase rules committed with their checkpoint, crash faults, cuts (pin, compare, watch, find
producer, history), the way back to a draft and run comparison. Graphs are authored by hand in blank projects; the
harness alone knows the oracles."""
import asyncio
import json

import pytest
from sqlalchemy import func, select

from backend.app.errors import ApiError
from backend.app.models import WfData, WfReturn, WfRun, WfTransition, WfWait
from backend.app.workflows import engine as engmod
from backend.app.workflows.native import calls
from backend.app.studio import debug, runs, service
from backend.app.studio.host import Crash
from studio_support import (Studio, TAKE_IFACE, TAKE_SKILL, approval_graph, call, leaf, loop_graph,
                            w_graph)


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


def counter_inputs(st, count=11, small=2, large=None):
    ins = {"count": st.input("count", "Integer", count), "small": st.input("small", "Integer", small)}
    if large is not None:
        ins["large"] = st.input("large", "Integer", large)
    return ins


def pair(st, rid):
    out = st.outputs(rid)
    return out["left"], out["taken"]


def workflow_w(st):
    a = st.take_agent()
    return a, st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))


def plan(st, *rules):
    return runs.create_plan(st.host, st.actor, {"project": st.project, "rules": list(rules)})["plan"]


def cmd(st, rid, gate, command="continue", mode=None, actor=None, **extra):
    body = {"command": command, "gate": gate["gate"] if isinstance(gate, dict) else gate, **extra}
    if mode:
        body["mode"] = mode
    return asyncio.run(debug.command(st.host, actor or st.actor, rid, body))


def count(st, sql, *args):
    return st.r(lambda db: db.execute(sql, args).fetchone()[0])


def engine_count(st, model, **where):
    with st.host.db.read() as s:
        q = select(func.count()).select_from(model)
        for k, v in where.items():
            q = q.where(getattr(model, k) == v)
        return s.scalar(q)


def dispatches(st):
    return count(st, "SELECT count(*) FROM dispatch_record")


def fork_calls(w_left, w_right):
    """A Fork whose two arms each call a workflow (left: L, right: R); the Join reads L's result and the End returns
    L's left with R's taken."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Fork", "returns": ["completed"],
        "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                 "opened": {"type": "ArmList"}, "arrived": {"type": "ArmList"},
                 "l_left": {"type": "Integer"}, "l_taken": {"type": "Integer"},
                 "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"},
                 "o_left": {"type": "Integer"}, "o_taken": {"type": "Integer"}},
        "nodes": {
            "Fork": {"kind": "fork", "arms": [{"id": "left", "node": "L"}, {"id": "right", "node": "R"}],
                     "out": {"openedArms": "opened"}, "join": "Join"},
            "L": call(w_left)({"remaining": "count", "width": "small"}, {"left": "l_left", "taken": "l_taken"},
                              {"done": {"node": "Join"}}),
            "R": call(w_right)({"remaining": "count", "width": "small"}, {"left": "r_left", "taken": "r_taken"},
                               {"done": {"node": "Join"}}),
            "Join": {"kind": "join", "fork": "Fork", "in": {"left": "l_left"}, "out": {"completedArms": "arrived"},
                     "next": {"done": {"node": "Done"}}},
            "Done": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "l_left", "taken": "r_taken"},
                     "out": {"left": "o_left", "taken": "o_taken"}},
        }}


def loop_w(st):
    _, W = workflow_w(st)
    return W, st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))


# ---------------------------------------------------------------- NATIVE/STEP: into, over, out, stop
def test_native_step_into_over_out_and_stop_at_the_workbench_boundaries(st):
    W, wf = loop_w(st)
    p = plan(st, {"id": "outer", "kind": "break", "site": "Loop/A", "round": 2})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=p)
    g = st.run(rid)["gate"]
    assert (g["site"], g["round"], g["run"], g["scope"]["kind"]) == ("Loop/A", 2, rid, "invocation")
    assert g["inputs"] == {"remaining": 7, "width": 2} and g["modes"]["out"] is False
    # Into a workflow Agent: the first activation of the child it calls
    r = cmd(st, rid, g, "step", "into")
    g = r["gate"]
    child = st.host.engine.load(g["run"])
    assert child.parent == rid and runs.author_path(child.call_path) == "Loop[2]/A"
    assert (g["site"], g["phase"], g["reasons"], g["scope"]["callPath"]) == ("A", "step", ["step"], "Loop[2]/A")
    assert r["step"]["state"] == "held" and r["step"]["mode"] == "into"
    # Over a leaf: the next activation of the same invocation, showing the leaf's committed result
    g = cmd(st, rid, g, "step", "over")["gate"]
    assert (g["run"], g["site"]) == (child.id, "Pass") and g["stepResult"] == {"left": 5, "taken": 2}
    # Out across the child return: the caller's next activation after it consumed the sealed result
    g = cmd(st, rid, g, "step", "out")["gate"]
    assert (g["run"], g["site"], g["round"]) == (rid, "Loop/B", 2)
    assert st.host.engine.load(child.id).status == "completed"
    returns = [e for e in st.events(rid) if e["kind"] == "return" and e["run"] == rid and e["round"] == 2]
    assert [e["node"] for e in returns] == ["A"]
    # Over a call: the child runs to its return without stopping inside it
    before_b = count(st, "SELECT count(*) FROM gate")
    g = cmd(st, rid, g, "step", "over")["gate"]
    assert (g["run"], g["site"], g["round"]) == (rid, "Loop/Zero", 2)
    assert count(st, "SELECT count(*) FROM gate") == before_b + 1  # nothing held inside B's child
    # Into a leaf: the successor, with the leaf's result
    g = cmd(st, rid, g, "step", "into")["gate"]
    assert g["site"] == "Loop/Empty" and g["stepResult"] == {"value": False}
    # Out at the root is refused and the gate stays held
    with pytest.raises(ApiError) as e:
        cmd(st, rid, g, "step", "out")
    assert (e.value.status, e.value.code) == (409, "step_out_at_root")
    assert st.run(rid)["gate"]["gate"] == g["gate"]
    # Stop ends the run; the step intent reports the terminal reason
    r = cmd(st, rid, g, "stop")
    assert (r["status"], st.run(rid)["exitReason"]) == ("failed", "cancelled") and r["gate"] is None
    for got in (r["step"], debug.step_status(st.host, st.actor, rid)):
        assert (got["state"], got["status"], got["exitReason"], got["site"]) == ("ended", "failed", "cancelled",
                                                                               "Loop/Empty")


def test_native_step_a_rule_at_one_call_site_leaves_the_other_untouched(st):
    W, wf = loop_w(st)
    p = plan(st, {"id": "only", "kind": "break", "site": "A", "call": "Loop[2]/A"})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=p)
    g = st.run(rid)["gate"]
    assert runs.author_path(st.host.engine.load(g["run"]).call_path) == "Loop[2]/A"
    assert cmd(st, rid, g)["status"] == "completed"
    assert count(st, "SELECT count(*) FROM gate") == 1
    assert pair(st, rid) == (0, 1)


# ---------------------------------------------------------------- V14/B2 and NATIVE/INSPECT: the chain and the pin
def b2_plan(st, W):
    return plan(st, {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A", "workflow": W["revision"]},
                {"id": "keep", "kind": "assert", "site": "A", "call": "Loop[2]/A", "expr": "left >= 6"})


def test_v14_b2_break_assert_chain_pin_and_limit_two(st):
    W, wf = loop_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=b2_plan(st, W))
    g = st.run(rid)["gate"]
    assert (g["rule"], g["phase"], g["site"], g["scope"]["callPath"]) == ("stop", "before", "A", "Loop[2]/A")
    assert g["inputs"] == {"remaining": 7, "width": 2}
    # the stop is before dispatch: nothing of this activation is committed or visible there
    held = debug.cut(st.host, st.actor, rid)
    assert not [v for v in held["versions"] if v["run"] == g["run"] and v["source"] == "output"]
    assert dispatches(st) == 2  # Round 1: the leaf in the child of A and of B; nothing of Round 2 yet
    # the chain from Round 2's input 7 back through Round 1 B's parent output and its sealed child result
    rem2 = next(v for v in held["versions"] if v["run"] == rid and v["data"] == "rem" and v["round"] == 2)
    assert rem2["value"] == 7
    chain = debug.producer(st.host, st.actor, rid, rem2["version"], held["cut"])["chain"]
    assert [(c["callPath"], c["data"], c["round"], c["how"]) for c in chain[:4]] == [
        ("", "rem", 2, "copy"), ("", "b_left", 1, "projection"), ("Loop[1]/B", "left", 0, "result"),
        ("Loop[1]/B", "p_left", 0, "computed")]
    assert [c["value"] for c in chain[:4]] == [7, 7, 7, 7]
    assert (chain[0]["control"]["kind"], chain[0]["control"]["after"]["node"],
            chain[0]["control"]["after"]["outcome"]) == ("repeat", "Empty", "false")
    seal = chain[1]["child"]
    assert seal["status"] == "completed" and seal["run"] == chain[2]["run"] and len(seal["seal"]) == 64
    assert chain[1]["control"]["kind"] == "return" and chain[2]["control"]["kind"] == "end"
    assert [i["data"] for i in chain[3]["inputs"]] == ["a_left", "a_taken"]
    # pin that cut, run to completion: later outputs stay absent there
    pinned = debug.pin(st.host, st.actor, rid, {"cursor": held["cursor"], "focus": rem2["version"]})
    r = cmd(st, rid, g)
    assert r["status"] == "completed" and pair(st, rid) == (0, 1)
    v = runs.verdicts(st.host, st.actor, rid)
    assert [(x["rule"], x["verdict"], x["operands"]["left"]) for x in v] == [("keep", "fail", 5)]
    assert count(st, "SELECT count(*) FROM gate") == 1  # B never triggered A's rule
    again = debug.cut(st.host, st.actor, rid, pinned["cut"])
    assert again["versions"] == pinned["versions"] and again["events"] == pinned["events"]
    assert again["focus"] == rem2["version"] and again["newer"] > 0 and not again["live"]
    assert not [x for x in again["versions"] if x["round"] >= 2 and x["data"] not in ("rem", "round")]
    assert not [x for x in again["versions"] if x["data"] in ("o_left", "o_taken")] and again["verdicts"] == []
    # a separate revision with limit two, run without the debugging rules
    two = st.edit(wf["revision"], lambda b: b["nodes"]["Loop"].update(maxIterations=2))
    r2 = st.launch(two["revision"], counter_inputs(st))
    assert st.run(r2)["status"] == "partial" and pair(st, r2) == (3, 2)
    assert {e["round"] for e in st.events(r2) if e["run"] == r2 and e["kind"] == "node"} == {1, 2}
    assert count(st, "SELECT count(*) FROM gate") == 1


def test_native_inspect_cut_producer_and_watch_read_committed_authorized_data(st):
    W, wf = loop_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=b2_plan(st, W))
    held = debug.cut(st.host, st.actor, rid)
    # control: the Branch outcome that repeated the Loop is the control cause of Round 2's slot
    is_zero = next(v for v in held["versions"] if v["data"] == "is_zero" and v["round"] == 1)
    chain = debug.producer(st.host, st.actor, rid, is_zero["version"], held["cut"])["chain"]
    assert chain[0]["how"] == "computed" and chain[0]["value"] is False
    assert [(i["data"], i["value"]) for i in chain[0]["inputs"]] == [("b_left", 7), ("zero", 0)]
    assert chain[0]["control"]["after"]["kind"] == "return"
    # a watch reads the committed value at the cut, pending when nothing is committed yet
    w = debug.watch(st.host, st.actor, rid, {"data": ["rem", "b_left", "o_left"], "cut": held["cut"]})["watches"]
    assert [(x["data"], x["state"], x.get("value")) for x in w] == [("rem", "committed", 7), ("b_left", "committed", 7),
                                                                     ("o_left", "pending", None)]
    # a watch never runs anything: no dispatch, no transition
    before = (dispatches(st), len(st.events(rid)))
    debug.watch(st.host, st.actor, rid, {"data": ["rem"]})
    assert (dispatches(st), len(st.events(rid))) == before
    # without read access: nothing about the run, not even that it exists
    for actor in ("someone-else",):
        with pytest.raises(ApiError) as e:
            debug.watch(st.host, actor, rid, {"data": ["rem"]})
        assert e.value.status == 404
    with pytest.raises(ApiError) as e:
        debug.cut(st.host, st.actor, rid, 10 ** 6)
    assert e.value.status == 404


# ---------------------------------------------------------------- V13/TXN-01: a Check publication commits whole
def txn01_run(st, W, wf, phase):
    p = plan(st, {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A"},
             {"id": "keep", "kind": "assert", "site": "A", "call": "Loop[2]/A", "expr": "left >= 6"},
             {"id": "look", "kind": "break", "site": "A", "call": "Loop[2]/A", "phase": "after"})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=p)
    g = st.run(rid)["gate"]
    st.host.faults.append({"crash": phase, "site": "A", "call": "Loop[2]/A", "kind": "node"})
    body = {"command": "continue", "gate": g["gate"], "requestId": f"go-{phase}"}
    with pytest.raises(Crash):
        asyncio.run(debug.command(st.host, st.actor, rid, body))
    return rid, g, body


def published(st, child):
    """What the check's activation (W's A in Loop[2]/A) published: its ports, its verdict, its route and its hold."""
    with st.host.db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == child, WfTransition.node == "A",
                                                        WfTransition.kind == "node")))
        ports = sorted(r.port for r in s.scalars(select(WfData).where(WfData.run_id == child, WfData.node == "A",
                                                                      WfData.source == "output")))
    verdicts = st.r(lambda db: [r[0] for r in db.execute("SELECT verdict FROM check_result WHERE run_id=?", (child,))])
    holds = st.r(lambda db: [r[0] for r in db.execute(
        "SELECT rule_id FROM gate WHERE run_id=? AND phase='after'", (child,))])
    return {"ports": ports, "verdicts": verdicts, "routes": [json.loads(t.route_json or "{}").get("node") for t in trs],
            "holds": holds}


def test_v13_txn_01_kill_on_both_sides_of_a_check_publication_and_resend(st):
    W, wf = loop_w(st)
    for phase in ("before_commit", "after_commit"):
        rid, g, body = txn01_run(st, W, wf, phase)
        child = g["run"]
        seen = published(st, child)
        if phase == "before_commit":
            assert seen == {"ports": [], "verdicts": [], "routes": [], "holds": []}
        else:
            assert seen == {"ports": ["left", "taken"], "verdicts": ["fail"], "routes": ["Pass"], "holds": ["look"]}
        st.restart()
        # the original command, resent: its one receipt answers, and the run is driven from its checkpoint
        r = asyncio.run(debug.command(st.host, st.actor, rid, body))
        assert r["replayed"] is True and r["gate"]["rule"] == "look" and r["gate"]["phase"] == "after"
        assert published(st, child) == {"ports": ["left", "taken"], "verdicts": ["fail"], "routes": ["Pass"],
                                        "holds": ["look"]}
        assert count(st, "SELECT count(*) FROM request_receipt WHERE request_key=?", body["requestId"]) == 1
        # the same request id with another payload is a conflict and changes nothing
        with pytest.raises(ApiError) as e:
            asyncio.run(debug.command(st.host, st.actor, rid, dict(body, command="stop")))
        assert (e.value.status, e.value.code) == (409, "request_conflict")
        assert st.run(rid)["status"] == "waiting"
        r = cmd(st, rid, r["gate"])
        assert r["status"] == "completed" and pair(st, rid) == (0, 1)
        assert published(st, child)["verdicts"] == ["fail"]


# ---------------------------------------------------------------- V13/TXN-02: a sealed child and two consumers
def test_v13_txn_02_crash_after_seal_race_two_consumers_and_restart(st):
    import threading
    from backend.app.studio.host import Host

    W, wf = loop_w(st)
    st.host.faults.append({"crash": "after_commit", "site": "End", "call": "Loop[1]/A", "kind": "end"})
    rid = st.launch(wf["revision"], counter_inputs(st), drive=False)
    with pytest.raises(Crash):
        st.drive(rid)
    with st.host.db.read() as s:
        child = s.scalar(select(WfRun).where(WfRun.parent_id == rid))
        assert child.status == "completed" and child.output_json  # sealed
        assert s.get(WfReturn, child.id) is None  # never consumed
    stale = st.host.engine.load(rid)
    st.restart()
    other = Host(st.path)  # a second process on the same store: separate connections, separate locks
    try:
        got: list = []

        def consume(eng):
            got.append(asyncio.run(calls.deliver(eng, child.id)))
        ts = [threading.Thread(target=consume, args=(e,)) for e in (st.host.engine, other.engine)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        assert sorted(got) == [False, True]
        # the stale consumer (the caller as read before the crash) has no authority to commit
        with pytest.raises(engmod.Conflict):
            calls._consume(other.engine, stale, calls._Child(child.id, rid, child.call_key or "", child.call_path,
                                                             "completed", None, json.loads(child.output_json),
                                                             json.loads(child.definition_json)), None, stale)
    finally:
        other.close()
    with st.host.db.read() as s:
        assert s.scalar(select(func.count()).select_from(WfReturn).where(WfReturn.child_run_id == child.id)) == 1
        outs = list(s.scalars(select(WfData).where(WfData.run_id == rid, WfData.source == "call", WfData.iteration == 1,
                                                   WfData.node == "Loop/A")))
        assert sorted(r.port for r in outs) == ["left", "taken"]  # one parent output set
        rets = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid, WfTransition.kind == "return",
                                                         WfTransition.op_id == child.call_key)))
        assert len(rets) == 1 and json.loads(rets[0].route_json)["node"] == "B"  # one continuation
    asyncio.run(st.host.engine.recover())
    assert st.run(rid)["status"] == "completed" and pair(st, rid) == (0, 1)
    assert dispatches(st) == 6 and engine_count(st, WfRun, parent_id=rid) == 6  # no repeated child work
    assert engine_count(st, WfReturn, parent_run_id=rid) == 6


# ---------------------------------------------------------------- V14/C4: every failure point, no duplicate
C4_POINTS = [("", "Loop/A", "call"), ("Loop[2]/A", "End", "end"), ("", "Loop/A", "return"), ("", "Loop/B", "return"),
             ("", "Loop/A", "repeat"), ("", "Loop/Empty", "node"), ("", "End", "end")]


def test_v14_c4_restart_at_every_failure_point_duplicates_nothing(st):
    W, wf = loop_w(st)
    for phase in ("before_commit", "after_commit"):
        for call_path, site, kind in C4_POINTS:
            st.host.faults.append({"crash": phase, "site": site, "call": call_path, "kind": kind})
            rid = st.launch(wf["revision"], counter_inputs(st), drive=False)
            with pytest.raises(Crash):
                st.drive(rid)
            st.restart()
            runs.recover(st.host)
            asyncio.run(st.host.engine.recover())
            st.drive(rid)
            where = (phase, site, kind)
            assert st.run(rid)["status"] == "completed" and pair(st, rid) == (0, 1), where
            with st.host.db.read() as s:
                kids = list(s.scalars(select(WfRun).where(WfRun.parent_id == rid)))
                trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid)))
                outs = list(s.scalars(select(WfData).where(WfData.run_id == rid, WfData.source.in_(("call", "output")))))
            assert len(kids) == 6 and len({k.call_key for k in kids}) == 6, where  # no duplicate child
            assert engine_count(st, WfReturn, parent_run_id=rid) == 6, where  # one continuation per call
            keys = [(r.data_id, r.iteration) for r in outs]
            assert len(keys) == len(set(keys)), where  # no duplicate output
            assert sorted(t.iteration for t in trs if t.kind in ("enter", "repeat")) == [1, 2, 3], where  # Rounds
            assert len([t for t in trs if t.kind == "return"]) == 6 and len([t for t in trs if t.kind == "end"]) == 1
            assert not [t for t in trs if t.kind == "duplicate"], where
    # history pages never end inside a commit, however small the page
    cuts = debug._commits(debug._load(st.host, rid)[1])
    assert len(set(cuts.values())) < len(cuts)  # some checkpoints commit several transitions (a call and its child)
    after, pages = 0, 0
    while True:
        page = runs.events(st.host, st.actor, rid, after=after, limit=1)
        if not page:
            break
        assert cuts[page[-1]["cursor"]] == page[-1]["cursor"] and cuts[page[0]["cursor"]] >= page[0]["cursor"]
        after, pages = page[-1]["cursor"], pages + 1
    assert pages == len(set(cuts.values()))
    for cursor in cuts:  # a cut inside a checkpoint shows the whole checkpoint
        assert debug.cut(st.host, st.actor, rid, cursor)["commit"] == cuts[cursor]


# ---------------------------------------------------------------- V13/BRK-01: one hit, before dispatch, retry policy
def op_dispatches(st, op):
    return count(st, "SELECT count(*) FROM dispatch_record WHERE op_id=?", op)


def test_v13_brk_01_before_breakpoint_hits_once_and_retries_only_per_attempt(st):
    W, wf = loop_w(st)
    rule = {"id": "check", "kind": "break", "site": "A", "call": "Loop[2]/A", "workflow": W["revision"],
            "expr": "remaining == 7 && width == 2"}
    for per_attempt in (False, True):
        st.host.faults.append({"site": "A", "call": "Loop[2]/A", "transient": 1})
        p = plan(st, dict(rule, perAttempt=per_attempt), {"id": "never", "kind": "break", "site": "A",
                                                          "call": "Loop[2]/A", "expr": "remaining == 8"})
        rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=p)
        g = st.run(rid)["gate"]
        held = st.host.engine.load(g["run"])
        op = st.host.engine.op_id(held)
        # the matched operation, bound, before dispatch: its inputs, no output anywhere in the views
        assert (g["rule"], g["reasons"], g["callPath"], g["attempt"]) == ("check", ["check"], "Loop[2]/A", 1)
        assert g["inputs"] == {"remaining": 7, "width": 2} and op_dispatches(st, op) == 0
        assert runs._node_outputs(st.host, held.id, op) == {} and "stepResult" not in g
        assert not [v for v in debug.cut(st.host, st.actor, rid)["versions"] if v["run"] == held.id
                    and v["source"] == "output"]
        # the siblings (W's A under Loop[1]/A, Loop[1]/B, Loop[2]/B, Loop[3]/...) never hit
        r = cmd(st, rid, g)
        if per_attempt:
            g2 = r["gate"]
            assert (g2["run"], g2["rule"], g2["attempt"], g2["site"]) == (held.id, "check", 2, "A")
            assert op_dispatches(st, op) == 1  # the failed first attempt; the retry is held before its dispatch
            r = cmd(st, rid, g2)
        assert r["status"] == "completed" and pair(st, rid) == (0, 1)
        atts = [a for a in runs.usage(st.host, st.actor, rid)["attempts"] if a["op"] == op]
        assert [(a["attemptNo"], a["state"]) for a in atts] == [(1, "transient"), (2, "succeeded")]
        gates = st.r(lambda db: db.execute("SELECT rule_id, run_id FROM gate WHERE json_extract(command,'$.root')=?",
                                           (rid,)).fetchall())
        assert [tuple(x) for x in gates] == [("check", held.id)] * (2 if per_attempt else 1)


# ---------------------------------------------------------------- V13/BRK-03: Workbench §3 boundaries
class Clock:
    def __init__(self):
        from datetime import datetime, timezone
        self.t = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)

    def now(self):
        return self.t

    def advance(self, seconds):
        from datetime import timedelta
        self.t += timedelta(seconds=seconds)


def timeout(st, rid):
    """Time the run's due waits out on its clock, then drive it (the engine does not drive a native timeout)."""
    asyncio.run(st.host.engine.tick())
    st.drive(rid)


def kinds(st, rid):
    return [(e["kind"], e["node"]) for e in st.events(rid)]


def approval_debug(st, rules, clock=None):
    if not hasattr(st, "_review"):
        a = st.take_agent()
        st._review = st.freeze(st.draft("workflow", "Review", approval_graph(a["agent"]["revision"])))
    wf = st._review
    ins = {**counter_inputs(st), "subject": st.input("subject", "Text", "ship it")}
    if clock is not None:
        st.host.clock = clock
    return st.launch(wf["revision"], ins, mode="debug", plan=plan(st, *rules))


def test_v13_brk_03_into_over_a_retrying_leaf_and_out_across_the_return(st):
    W, wf = loop_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug",
                    plan=plan(st, {"id": "outer", "kind": "break", "site": "Loop/A", "round": 2}))
    g = st.run(rid)["gate"]
    # Into a workflow Agent: the first eligible child entry, before its dispatch
    g = cmd(st, rid, g, "step", "into")["gate"]
    child = st.host.engine.load(g["run"])
    op = st.host.engine.op_id(child)
    assert (g["site"], g["callPath"], op_dispatches(st, op)) == ("A", "Loop[2]/A", 0)
    # Over a retrying leaf: the retry is part of the same operation; the stop is the successor, with its result
    st.host.faults.append({"site": "A", "call": "Loop[2]/A", "transient": 1})
    g = cmd(st, rid, g, "step", "over")["gate"]
    assert (g["run"], g["site"], g["stepResult"]) == (child.id, "Pass", {"left": 5, "taken": 2})
    atts = [a for a in runs.usage(st.host, st.actor, rid)["attempts"] if a["op"] == op]
    assert [(a["attemptNo"], a["state"]) for a in atts] == [(1, "transient"), (2, "succeeded")]
    # Out across the child return: the parent's successor, after it consumed the result
    r = cmd(st, rid, g, "step", "out")
    g = r["gate"]
    assert (g["run"], g["site"], g["round"]) == (rid, "Loop/B", 2) and r["step"]["state"] == "held"
    assert engine_count(st, WfReturn, child_run_id=child.id) == 1
    assert cmd(st, rid, g)["status"] == "completed" and pair(st, rid) == (0, 1)


def test_v13_brk_03_an_earlier_rule_interrupts_and_clears_the_step(st):
    W, wf = loop_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug",
                    plan=plan(st, {"id": "outer", "kind": "break", "site": "Loop/A", "round": 2},
                              {"id": "inner", "kind": "break", "site": "Pass", "call": "Loop[2]/A"}))
    g = st.run(rid)["gate"]
    r = cmd(st, rid, g, "step", "over")  # Over the call: the rule inside the child stops first
    g = r["gate"]
    assert (g["rule"], g["site"], g["callPath"]) == ("inner", "Pass", "Loop[2]/A")
    assert g["interrupted"]["mode"] == "over" and g["interrupted"]["by"] == "inner"
    assert (r["step"]["state"], r["step"]["by"]) == ("interrupted", "inner")
    # the step is cleared: continuing never stops at the boundary it aimed for (Loop/B)
    r = cmd(st, rid, g)
    assert r["status"] == "completed" and r["gate"] is None
    assert count(st, "SELECT count(*) FROM gate") == 2


def test_v13_brk_03_a_wait_suspends_the_step_keeps_its_deadline_across_restart(st):
    for outcome in ("event", "timeout"):
        clock = Clock()
        rid = approval_debug(st, [{"id": "ask", "kind": "break", "site": "Approve"}], clock)
        g = st.run(rid)["gate"]
        assert g["site"] == "Approve" and g["scope"] == {"kind": "arm", "fork": "Fork", "arm": "review", "callPath": ""}
        r = cmd(st, rid, g, "step", "over")
        assert r["status"] == "waiting" and r["gate"] is None
        with st.host.db.read() as s:
            w = s.scalar(select(WfWait).where(WfWait.run_id == rid, WfWait.status == "active"))
        assert r["step"]["state"] == "waiting" and r["step"]["deadline"] == w.deadline
        assert w.deadline == clock.now().timestamp() + 86400
        # the pause holds no worker: nothing runs, no operation is left started but the Wait itself
        assert st.r(lambda db: db.execute("SELECT count(*) FROM gate WHERE state='held'").fetchone()[0]) == 0
        st.restart()
        st.host.clock = clock
        clock.advance(3600)
        asyncio.run(st.host.engine.recover())
        status = debug.step_status(st.host, st.actor, rid)
        assert (status["state"], status["deadline"]) == ("waiting", w.deadline)
        with st.host.db.read() as s:
            assert s.get(WfWait, w.id).deadline == w.deadline
        if outcome == "event":
            res = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w.id, "value": True,
                                                                   "requestId": st.key("ok")}))
            g = st.run(rid)["gate"]
            assert res["state"] == "won" and (g["site"], g["reasons"]) == ("Record", ["step"])
        else:
            clock.advance(86400 - 3600 - 1)
            timeout(st, rid)  # one second before the original deadline: nothing moves
            assert ("timeout", "Approve") not in kinds(st, rid)
            clock.advance(1)
            timeout(st, rid)
            g = st.run(rid)["gate"]
            assert ("timeout", "Approve") in [(e["kind"], e["node"]) for e in st.events(rid)]
            assert (g["site"], g["reasons"]) == ("Join", ["step"])
        assert debug.step_status(st.host, st.actor, rid)["state"] == "held"
        assert cmd(st, rid, g)["status"] == "completed" and pair(st, rid) == (9, 2)


# ---------------------------------------------------------------- V13/BRK-04: competing, replayed, expired, revoked
def brk04_run(st):
    W, wf = (st._loop if hasattr(st, "_loop") else loop_w(st))
    st._loop = (W, wf)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug",
                    plan=plan(st, {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A"}))
    g = st.run(rid)["gate"]
    return rid, g, st.host.engine.op_id(st.host.engine.load(g["run"]))


def test_v13_brk_04_competing_replayed_expired_and_revoked_commands(st, monkeypatch):
    # competing resumes of one gate: one releases it and dispatches once, the other is told it was consumed
    rid, g, op = brk04_run(st)
    bodies = [{"command": "continue", "gate": g["gate"], "requestId": f"race-{i}"} for i in (1, 2)]

    async def race():
        return await asyncio.gather(*(debug.command(st.host, st.actor, rid, b) for b in bodies), return_exceptions=True)
    got = asyncio.run(race())
    won = [x for x in got if isinstance(x, dict)]
    lost = [x for x in got if isinstance(x, ApiError)]
    assert len(won) == 1 and [(e.status, e.code) for e in lost] == [(409, "gate_consumed")]
    assert won[0]["status"] == "completed" and op_dispatches(st, op) == 1
    # the successful request, replayed: the same receipt, no second dispatch
    first = bodies[got.index(won[0])]
    again = asyncio.run(debug.command(st.host, st.actor, rid, first))
    assert again["replayed"] is True and (again["gate"], again["status"]) == (None, "completed")
    assert {k: again[k] for k in ("run", "command")} == {k: won[0][k] for k in ("run", "command")}
    assert op_dispatches(st, op) == 1
    # a second hold expires at equality: the command stops the run, dispatches nothing, and stays expired on replay
    st.host.gate_ttl = 30.0
    t0 = 1_800_000_000.0
    monkeypatch.setattr(service, "now", lambda: t0)
    rid2, g2, op2 = brk04_run(st)
    assert g2["expiresAt"] == t0 + 30.0
    monkeypatch.setattr(service, "now", lambda: t0 + 30.0)
    body = {"command": "continue", "gate": g2["gate"], "requestId": "late-1"}
    for _ in range(2):
        with pytest.raises(ApiError) as e:
            asyncio.run(debug.command(st.host, st.actor, rid2, body))
        assert (e.value.status, e.value.code) == (409, "gate_expired")
    r = st.run(rid2)
    assert (r["status"], r["exitReason"], r["gate"]) == ("failed", "cancelled", None) and op_dispatches(st, op2) == 0
    assert st.r(lambda db: db.execute("SELECT state FROM gate WHERE gate_id=?", (g2["gate"],)).fetchone()[0]) == "fenced"
    st.host.gate_ttl = None
    # a third hold: the reviewer may debug, then loses that right, then every right
    rid3, g3, op3 = brk04_run(st)
    rv = service.REVIEWER
    st.w(service.set_grant, st.actor, st.project, rv, "debug", True)
    status = debug.step_status(st.host, rv, rid3)
    assert status is None and debug.held_gates(st.host, rid3)[0]["gate"] == g3["gate"]
    st.w(service.set_grant, st.actor, st.project, rv, "debug", False)
    with pytest.raises(ApiError) as e:
        cmd(st, rid3, g3, actor=rv, requestId="rv-1")
    assert e.value.status == 403 and not e.value.details
    for c in ("read", "approve", "answer"):
        st.w(service.set_grant, st.actor, st.project, rv, c, False)
    reads = [lambda: cmd(st, rid3, g3, actor=rv, requestId="rv-1"), lambda: debug.cut(st.host, rv, rid3),
             lambda: debug.step_status(st.host, rv, rid3), lambda: debug.watch(st.host, rv, rid3, {"data": ["rem"]}),
             lambda: runs.get_run(st.host, rv, rid3), lambda: runs.verdicts(st.host, rv, rid3)]
    for i, read in enumerate(reads):
        with pytest.raises(ApiError) as e:
            read()
        assert (e.value.status, e.value.details) == (404, {}), i
        assert rid3 not in str(e.value) and g3["gate"] not in str(e.value)
    assert op_dispatches(st, op3) == 0 and st.run(rid3)["gate"]["gate"] == g3["gate"]  # nothing moved


# ---------------------------------------------------------------- V13/BRK-05: scopes, siblings, the run-wide hold


def test_v13_brk_05_fork_scopes_sibling_and_the_run_wide_hold(st):
    rid = approval_debug(st, [{"id": "fork", "kind": "break", "site": "Fork"}])
    g = st.run(rid)["gate"]
    assert g["scope"] == {"kind": "invocation", "callPath": "", "depth": 1}
    # Into the Fork: the first newly enabled arm, before its dispatch, labelled with its arm
    g = cmd(st, rid, g, "step", "into")["gate"]
    assert (g["site"], g["scope"]) == ("A", {"kind": "arm", "fork": "Fork", "arm": "check", "callPath": ""})
    assert dispatches(st) == 0
    # Over in the selected arm while the sibling arm reaches its Wait: the sibling is not forced, the Join waits
    r = cmd(st, rid, g, "step", "over")
    assert r["gate"] is None and r["status"] == "waiting" and r["step"]["state"] == "waiting"
    assert ("wait", "Approve") in kinds(st, rid) and ("node", "Join") not in kinds(st, rid)
    wait = st.run(rid)["waits"][0]
    # the run-wide hold: labelled, reporting the work already in flight (the sibling's open Wait)
    h = debug.hold_run(st.host, st.actor, rid, {"requestId": "hold-1"})
    assert h["scope"] == {"kind": "run"} and [(x["node"], x["handler"]) for x in h["inFlight"]] == [
        ("Approve", "core.approval@1")]
    assert debug.hold_run(st.host, st.actor, rid, {"requestId": "hold-1"})["replayed"] is True
    with pytest.raises(ApiError) as e:
        debug.hold_run(st.host, st.actor, rid, {"requestId": "hold-2"})
    assert (e.value.status, e.value.code) == (409, "hold_exists")
    # the approval still settles, but nothing new is dispatched while the hold is on
    res = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": wait["wait"], "value": True, "requestId": "ok-1"}))
    assert res["state"] == "won" and ("resume", "Approve") in kinds(st, rid)
    assert ("node", "Record") not in kinds(st, rid) and st.host.world.sink.records([rid]) == []
    held = st.run(rid)
    assert [x["scope"] for x in held["gates"]] == [{"kind": "run"}]
    assert held["gate"]["modes"] == {"continue": True}
    with pytest.raises(ApiError) as e:
        cmd(st, rid, held["gate"], "step", "into")
    assert e.value.status == 409
    # released: the sibling arm records, then one Join after both arrivals, where the step stops
    r = cmd(st, rid, held["gate"])
    g = r["gate"]
    assert (g["site"], g["reasons"], g["scope"]["kind"]) == ("Join", ["step"], "invocation")
    assert kinds(st, rid).count(("node", "Record")) == 1 and ("node", "Join") not in kinds(st, rid)
    r = cmd(st, rid, g)
    assert r["status"] == "completed" and pair(st, rid) == (9, 2)
    assert kinds(st, rid).count(("node", "Join")) == 1 and len(st.host.world.sink.records([rid])) == 1


# ---------------------------------------------------------------- V13/TXN-04: parallel arms and their Join
def fork_w(st, bad_right=False):
    if not hasattr(st, "_w"):
        st._w = workflow_w(st)[1]
    W = R = st._w
    if bad_right:
        b = st.agent("Bad", TAKE_IFACE, TAKE_SKILL, settings={"permanentFailure": True})
        R = st.freeze(st.draft("workflow", "WBad", w_graph(b["agent"]["revision"])))
    return st.freeze(st.draft("workflow", "Both" + ("Bad" if bad_right else ""), fork_calls(W, R)))


def child_at(st, rid, path):
    with st.host.db.read() as s:
        return next(r for r in s.scalars(select(WfRun).where(WfRun.parent_id == rid))
                    if runs.author_path(r.call_path) == path)


def test_v13_txn_04_paused_arm_duplicates_racing_arrivals_and_a_failed_group(st):
    import threading
    from backend.app.studio.host import Host

    wf = fork_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug",
                    plan=plan(st, {"id": "pause", "kind": "break", "site": "A", "call": "R"}))
    g = st.run(rid)["gate"]
    left, right = child_at(st, rid, "L"), child_at(st, rid, "R")
    assert g["run"] == right.id and g["scope"]["callPath"] == "R"
    # the other arm finished and its result was consumed; the Join did not run early
    assert st.host.engine.load(left.id).status == "completed" and engine_count(st, WfReturn, child_run_id=left.id) == 1
    assert ("node", "Join") not in kinds(st, rid) and st.run(rid)["status"] == "waiting"
    # reopen, then deliver duplicates of the consumed arm, one of them conflicting with its seal
    st.restart()
    asyncio.run(st.host.engine.recover())
    assert asyncio.run(calls.deliver(st.host.engine, left.id)) is False
    with st.host.db.write() as s:
        row = s.get(WfRun, left.id)
        forged = json.loads(row.output_json)
        forged["outputs"]["left"] = 99
        row.output_json = json.dumps(forged)
    assert asyncio.run(calls.deliver(st.host.engine, left.id)) is False
    with st.host.db.read() as s:
        assert s.get(WfReturn, left.id).duplicates == 2
        assert sorted(json.loads(r.value_json) for r in s.scalars(select(WfData).where(
            WfData.run_id == rid, WfData.data_id == "l_left"))) == [9]
    assert ("node", "Join") not in kinds(st, rid)
    # race the final arrival from two processes: one consumption, then one Join and one successor
    with st.host.db.write() as s:
        s.get(WfRun, left.id).output_json = json.dumps(dict(forged, outputs=dict(forged["outputs"], left=9)))
    st.host.faults.append({"crash": "after_commit", "site": "End", "call": "R", "kind": "end"})
    with pytest.raises(Crash):
        cmd(st, rid, g)
    st.restart()
    assert engine_count(st, WfReturn, child_run_id=right.id) == 0 and ("node", "Join") not in kinds(st, rid)
    other = Host(st.path)
    try:
        got = []
        ts = [threading.Thread(target=lambda e=e: got.append(asyncio.run(calls.deliver(e, right.id))))
              for e in (st.host.engine, other.engine)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
    finally:
        other.close()
    assert sorted(got) == [False, True]
    st.drive(rid)
    assert st.run(rid)["status"] == "completed"
    assert pair(st, rid) == (9, 2) and engine_count(st, WfReturn, child_run_id=right.id) == 1
    seq = [k for k in kinds(st, rid) if k[0] in ("return", "node", "end")]
    assert seq.count(("node", "Join")) == 1 and seq.count(("end", "Done")) == 1
    assert seq.index(("node", "Join")) > max(i for i, k in enumerate(seq) if k[0] == "return")
    assert seq.index(("end", "Done")) == seq.index(("node", "Join")) + 1
    # a fresh run whose right arm fails: the group fails and the paused left arm's late work is fenced
    bad = fork_w(st, bad_right=True)
    rid2 = st.launch(bad["revision"], counter_inputs(st), mode="debug",
                     plan=plan(st, {"id": "pause", "kind": "break", "site": "A", "call": "L"}))
    r = st.run(rid2)
    lchild = child_at(st, rid2, "L")
    assert (r["status"], r["exitReason"]) == ("failed", "provider_failed")
    with st.host.db.read() as s:
        row = s.get(WfRun, lchild.id)
        assert (row.status, row.exit_reason) == ("blocked", "fenced")
    late = cmd(st, rid2, r["gate"] or debug.held_gates(st.host, rid2)[0])
    assert late["status"] == "failed"
    assert op_dispatches(st, st.host.engine.op_id(st.host.engine.load(lchild.id))) == 0
    assert ("node", "Join") not in kinds(st, rid2)


# ---------------------------------------------------------------- V13/TRC-08: one arm waits, the other finishes
def arm_history(c, arm):
    return [(e["kind"], e["node"], e["outcome"]) for e in c["events"] if (e.get("arm") or {}).get("arm") == arm]


def test_v13_trc_08_arm_histories_wait_event_or_timeout_and_one_join(st):
    for outcome in ("event", "timeout"):
        clock = Clock()
        start = clock.now().timestamp()
        rid = approval_debug(st, [{"id": "none", "kind": "break", "site": "Nowhere"}], clock)
        waiting = debug.cut(st.host, st.actor, rid)
        assert arm_history(waiting, "check") == [("node", "A", "done")]  # finished without waiting on the sibling
        assert arm_history(waiting, "review") == [("wait", "Approve", None)]
        assert not [e for e in waiting["events"] if e["node"] == "Join"]
        a_left = next(v for v in waiting["versions"] if v["data"] == "a_left")
        assert a_left["value"] == 9 and [i["data"] for i in debug.producer(
            st.host, st.actor, rid, a_left["version"])["chain"][0]["inputs"]] == ["count", "small"]
        with st.host.db.read() as s:
            w = s.scalar(select(WfWait).where(WfWait.run_id == rid, WfWait.status == "active"))
        assert w.deadline == start + 86400  # the original deadline, kept across a restart
        st.restart()
        st.host.clock = clock
        asyncio.run(st.host.engine.recover())
        with st.host.db.read() as s:
            assert s.get(WfWait, w.id).deadline == start + 86400
        if outcome == "event":
            clock.advance(600)
            asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w.id, "value": True, "requestId": st.key("ok")}))
            review = [("wait", "Approve", None), ("resume", "Approve", "approved"), ("node", "Record", "done")]
        else:
            clock.advance(86400)
            timeout(st, rid)
            review = [("wait", "Approve", None), ("timeout", "Approve", "timeout")]
        done = debug.cut(st.host, st.actor, rid)
        assert st.run(rid)["status"] == "completed" and pair(st, rid) == (9, 2)
        assert arm_history(done, "check") == [("node", "A", "done")] and arm_history(done, "review") == review
        joins = [e for e in done["events"] if e["node"] == "Join"]
        assert len(joins) == 1 and joins[0]["cursor"] > max(e["cursor"] for e in done["events"] if e.get("arm"))
        assert len(st.host.world.sink.records([rid])) == (1 if outcome == "event" else 0)
        # the waiting view, read again: still nothing committed after it
        again = debug.cut(st.host, st.actor, rid, waiting["cut"])
        assert again["versions"] == waiting["versions"] and again["newer"] > 0
        assert not [v for v in again["versions"] if v["data"] in ("reviewer", "receipt", "arrived", "r_left")]


# ---------------------------------------------------------------- V13/TRC-09 and V13/UIX-04: pinned and live views
def test_v13_trc_09_pinned_round_1_before_compare_stays_stable_then_follow(st):
    W, wf = loop_w(st)
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug",
                    plan=plan(st, {"id": "compare", "kind": "break", "site": "Loop/Zero", "round": 1},
                              {"id": "later", "kind": "break", "site": "Loop/A", "round": 3}))
    g = st.run(rid)["gate"]
    pinned = debug.pin(st.host, st.actor, rid, {})
    data = {v["data"] for v in pinned["versions"] if v["run"] == rid}
    assert {"rem", "a_left", "b_left"} <= data and not data & {"is_zero", "case"}  # no future Boolean or branch
    old_head = pinned["head"]
    # the worker advances (to Round 3); a late command from the old view is refused and changes nothing
    g = cmd(st, rid, g)["gate"]
    assert g["site"] == "Loop/A" and g["round"] == 3
    with pytest.raises(ApiError) as e:
        cmd(st, rid, g, head=old_head, requestId="late")
    assert (e.value.status, e.value.code) == (409, "stale_head") and e.value.details["head"] > old_head
    assert st.run(rid)["gate"]["gate"] == g["gate"]
    again = debug.cut(st.host, st.actor, rid, pinned["cut"])
    assert {k: again[k] for k in ("events", "versions", "positions", "verdicts", "commit")} == {
        k: pinned[k] for k in ("events", "versions", "positions", "verdicts", "commit")}
    assert again["newer"] > 0 and not again["live"]  # only the new-activity indication changed
    # step forward through history: the compare's own checkpoint, its Boolean and nothing after it
    nxt = debug.history(st.host, st.actor, rid, pinned["cut"], "next")
    assert nxt["commit"] > pinned["commit"]
    new = [v for v in nxt["versions"] if v["version"] not in {x["version"] for x in pinned["versions"]}]
    assert [(v["data"], v["value"]) for v in new] == [("is_zero", False)]
    assert debug.history(st.host, st.actor, rid, nxt["cut"], "prev")["commit"] == pinned["commit"]
    assert dispatches(st) == 4  # history moves no worker
    # follow mode: the latest consistent position
    live = debug.cut(st.host, st.actor, rid)
    assert live["live"] and live["newer"] == 0 and live["commit"] == live["head"]
    root = next(p for p in live["positions"] if p["run"] == rid)
    assert (root["round"], root["kind"]) == (3, "repeat")
    assert cmd(st, rid, g, head=live["head"])["status"] == "completed"


def test_v13_uix_04_panes_agree_at_the_pinned_failed_event_while_an_arm_advances(st):
    rid = approval_debug(st, [{"id": "big", "kind": "assert", "site": "A", "expr": "left >= 10"}])
    c = debug.cut(st.host, st.actor, rid)
    failed = next(v for v in c["verdicts"] if v["verdict"] == "fail")
    pinned = debug.pin(st.host, st.actor, rid, {"cursor": failed["cursor"]})
    focus = next(v for v in pinned["versions"] if v["data"] == "a_left")
    pinned = debug.pin(st.host, st.actor, rid, {"cursor": failed["cursor"], "focus": focus["version"]})

    def panes(c):
        """The three focused views at one cut: data (versions), computation (activations), control (routes)."""
        return {"data": sorted((v["data"], v["round"], json.dumps(v["value"])) for v in c["versions"]),
                "computation": [(e["node"], e["attempt"], e["outcome"]) for e in c["events"] if e["kind"] == "node"],
                "control": [(e["node"], (e["route"] or {}).get("node")) for e in c["events"] if e["route"]],
                "checks": [(v["rule"], v["verdict"]) for v in c["verdicts"]]}
    p0 = panes(pinned)
    assert p0["checks"] == [("big", "fail")] and ("A", 1, "done") in p0["computation"]
    assert all(e["cursor"] <= pinned["commit"] for e in pinned["events"])
    assert all(v["cursor"] <= pinned["commit"] for v in pinned["versions"])
    assert all(p["event"] <= pinned["commit"] for p in pinned["positions"])
    # another arm advances (the approval arrives, the run completes); an old reply is delayed and lands late
    w = st.run(rid)["waits"][0]
    asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-1"}))
    late = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-1"}))
    assert late["replayed"] is True
    again = debug.cut(st.host, st.actor, rid, pinned["cut"])
    assert panes(again) == p0 and again["focus"] == focus["version"] and again["cut"] == pinned["cut"]
    assert again["newer"] > pinned["newer"] > 0  # the wait came after the failed event, then the rest of the run
    # live returns only when asked for
    live = debug.cut(st.host, st.actor, rid)
    assert live["live"] and live["focus"] is None and panes(live) != p0


# ---------------------------------------------------------------- V13/TRC-10 and V13/OBS-02: run comparison
def plan_type(v2):
    def f(fid, t, label=None):
        return {"id": fid, "type": t, "required": True, "nullable": False, "visibility": "public",
                **({"label": label} if label else {})}
    fields = [f("steps", {"ref": "Integer"}, "Step count" if v2 else "Steps"),
              f("gap", {"kind": "scalar", "base": "integer", "unit": "ms" if v2 else "s"}), f("ok", {"ref": "Boolean"})]
    return {"type": {"kind": "record", "fields": fields + ([f("extra", {"ref": "Integer"})] if v2 else [])}}


def with_pass(b):
    """A pass-through between B and Zero inside the Loop (new work in the revision)."""
    lp = b["nodes"]["Loop"]
    lp["data"] |= {"c_left": {"type": "Integer"}, "c_taken": {"type": "Integer"}}
    lp["nodes"]["B"]["next"] = {"done": {"node": "Pass"}}
    lp["nodes"]["Pass"] = {"kind": "task", "handler": "core.pair-pass@1", "in": {"left": "b_left", "taken": "b_taken"},
                           "out": {"left": "c_left", "taken": "c_taken"}, "next": {"done": {"node": "Zero"}}}


def test_v13_trc_10_rounds_and_revisions_align_by_stable_id(st):
    t1 = st.component("type", "Plan", plan_type(False))
    a = st.take_agent()
    g = loop_graph(leaf(a["agent"]["revision"]))
    g["data"]["plan"] = {"type": "Plan", "input": "plan"}
    wa = st.freeze(st.draft("workflow", "Cmp", g))
    check = {"id": "some-left", "kind": "assert", "site": "Loop/B", "phase": "after", "expr": "left >= 1"}
    ra = st.launch(wa["revision"], {**counter_inputs(st), "plan": st.input("plan", "Plan", {"steps": 0, "gap": 5,
                                                                                            "ok": False})},
                   mode="debug", plan=plan(st, check))
    # two local Rounds of one run, aligned by data id: false and zero kept exactly
    c = debug.compare_runs(st.host, st.actor, {"a": {"run": ra, "loop": "Loop", "round": 1},
                                               "b": {"run": ra, "loop": "Loop", "round": 2}})
    by = {e["data"]: e for e in c["rounds"]}
    assert (by["rem"]["a"]["value"], by["rem"]["b"]["value"]) == (11, 7) and not by["rem"]["same"]
    assert by["is_zero"]["same"] and by["is_zero"]["a"]["value"] is False and by["is_zero"]["b"]["value"] is False
    assert by["b_taken"]["same"] and c["work"] == []  # the same plan in both Rounds
    assert c["firstRoundDifference"] == {"loop": None, "round": 0, "data": "round", "path": "", "change": "changed",
                                         "a": 1, "b": 2}
    # a revision: an added and a relabelled field, a changed unit, new work in the Loop; a run that ends sooner
    st.edit(t1["revision"], lambda b: b.update(plan_type(True)))
    wb = st.edit(wa["revision"], with_pass)
    rb = st.launch(wb["revision"], {**counter_inputs(st, count=2), "plan": st.input(
        "plan", "Plan", {"steps": 0, "gap": 5, "ok": False, "extra": 0})}, mode="debug", plan=plan(st, check))
    c = debug.compare_runs(st.host, st.actor, {"a": ra, "b": rb})
    d = {e["data"]: e for e in c["data"]}
    assert d["plan"]["changes"] == [{"path": "extra", "change": "added", "b": 0},
                                    {"path": "gap", "change": "unit", "a": "s", "b": "ms"}]  # 5 s is not 5 ms
    assert [x for x in d["plan"]["typeChanges"] if x["change"] == "label"] == [
        {"path": "steps", "change": "label", "a": "Steps", "b": "Step count"}]  # one field across the rename
    assert c["types"] == [{"type": "Plan", "changes": d["plan"]["typeChanges"]}]
    assert type(d["plan"]["changes"][0]["b"]) is int and d["small"]["same"]
    work = {(w["node"], w["round"]): w for w in c["work"]}
    assert work[("Loop/Pass", 1)]["change"] == "added" and work[("Loop/Pass", 1)]["a"] is None
    assert (work[("Loop/A", 2)]["change"], work[("Loop/A", 2)]["skippedIn"]) == ("skipped", "b")
    assert not [w for w in c["work"] if w["node"] == "Loop/Pass" and w["change"] == "skipped"]
    empty = work[("Loop/Empty", 1)]
    assert (empty["change"], empty["a"]["route"], empty["b"]["route"]) == ("route", {"repeat": "A"}, {"exit": "empty"})
    rnd = {(e["loop"], e["round"], e["data"]): e for e in c["rounds"]}
    z = rnd[("Loop", 1, "is_zero")]
    assert z["changes"] == [{"path": "", "change": "changed", "a": False, "b": True}]
    assert rnd[("Loop", 2, "rem")]["changes"] == [{"path": "", "change": "removed", "a": 7}]
    # the verified result: the same check, pass in one run and fail in the other
    v = {(x["rule"], x["occurrence"]): x for x in c["verdicts"]}
    assert (v[("some-left", 1)]["a"]["verdict"], v[("some-left", 1)]["b"]["verdict"]) == ("pass", "fail")
    assert not v[("some-left", 1)]["same"] and v[("some-left", 3)]["b"] is None
    assert c["status"] == {"a": ["completed", "empty"], "b": ["completed", "empty"]}
    # an unreadable side is not found, and says nothing about the other
    with pytest.raises(ApiError) as e:
        debug.compare_runs(st.host, "someone-else", {"a": ra, "b": rb})
    assert e.value.status == 404


FLOOR_SKILL = TAKE_SKILL.replace("[remaining, width]", "[remaining, width, floor]").replace(
    'left: "remaining - min(remaining, width)"', 'left: "max(remaining - min(remaining, width), floor)"')


def test_v13_obs_02_the_changed_projection_and_first_differing_value(st):
    a = st.take_agent()
    wa = st.freeze(st.draft("workflow", "Profile", loop_graph(leaf(a["agent"]["revision"]))))
    ra = st.launch(wa["revision"], counter_inputs(st))
    before = debug.cut(st.host, st.actor, ra)
    # adopt a revised Agent at B that also reads a floor (L2), mapped from a new run input
    f = st.agent("Floor", {**TAKE_IFACE, "inputs": {**TAKE_IFACE["inputs"], "floor": "Integer"}}, FLOOR_SKILL)

    def adopt(b):
        b["data"]["floor"] = {"type": "Integer", "input": "floor"}
        b["nodes"]["Loop"]["nodes"]["B"] |= {"handler": "agent." + f["agent"]["revision"]}
        b["nodes"]["Loop"]["nodes"]["B"]["in"]["floor"] = "floor"
    wb = st.edit(wa["revision"], adopt)
    rb = st.launch(wb["revision"], {**counter_inputs(st), "floor": st.input("floor", "Integer", 1)})
    assert (pair(st, ra), pair(st, rb)) == ((0, 1), (1, 0))
    c = debug.compare_runs(st.host, st.actor, {"a": ra, "b": rb})
    proj = {(p["node"], p["side"]): p["changes"] for p in c["projections"]}
    assert proj[("Loop/B", "in")] == [{"port": "floor", "change": "added", "a": None, "b": "floor"}]
    assert set(proj) == {("Loop/B", "in"), ("Loop/B", "handler")}
    assert c["firstRoundDifference"] == {"loop": "Loop", "round": 3, "data": "b_left", "path": "", "change": "changed",
                                         "a": 0, "b": 1}
    inputs = {x["node"]: x for x in c["agentInputs"]}
    assert inputs["Loop/B#1"]["a"] == {"remaining": 9, "width": 2}
    assert inputs["Loop/B#1"]["b"] == {"remaining": 9, "width": 2, "floor": 1}
    # the original, reviewed after the adoption: still without L2, exactly as it was committed
    after = debug.cut(st.host, st.actor, ra)
    assert after["versions"] == before["versions"] and after["events"] == before["events"]
    assert not [v for v in after["versions"] if v["data"] == "floor"]
    assert "floor" not in json.dumps(runs.get_run(st.host, st.actor, ra))


# ---------------------------------------------------------------- NATIVE/RECOVER: duplicates and stale attempts
def test_native_recover_duplicate_resume_or_receipt_adds_no_work_and_a_stale_attempt_cannot_commit(st):
    from backend.app.workflows.native import runtime

    a = st.take_agent("Flat take")
    wf = st.freeze(st.draft("workflow", "Flat", loop_graph(leaf(a["agent"]["revision"]))))
    rid = st.launch(wf["revision"], counter_inputs(st), drive=False)
    asyncio.run(st.host.engine.drive(rid, max_steps=2))
    stale = st.host.engine.load(rid)  # a worker's view of Loop[1]/B, taken before another worker advanced the run
    assert (stale.loop, stale.iteration, stale.node) == ("Loop", 1, "B")
    st.drive(rid)
    trs, done = engine_count(st, WfTransition, run_id=rid), dispatches(st)
    with pytest.raises(engmod.Conflict):
        asyncio.run(runtime.step(st.host.engine, stale))
    assert (engine_count(st, WfTransition, run_id=rid), dispatches(st), pair(st, rid)) == (trs, done, (0, 1))
    # a duplicate child receipt: each sealed return is consumed once; a redelivery is counted and adds nothing
    W, nested = loop_w(st)
    rid2 = st.launch(nested["revision"], counter_inputs(st))
    with st.host.db.read() as s:
        kids = [k.id for k in s.scalars(select(WfRun).where(WfRun.parent_id == rid2))]
    trs, outs = engine_count(st, WfTransition, run_id=rid2), engine_count(st, WfData, run_id=rid2)
    assert [asyncio.run(calls.deliver(st.host.engine, k)) for k in kids] == [False] * 6
    with st.host.db.read() as s:
        assert [s.get(WfReturn, k).duplicates for k in kids] == [1] * 6
    with st.host.db.read() as s:
        added = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid2)
                               .order_by(WfTransition.seq)))[trs:]
    assert [t.kind for t in added] == ["duplicate"] * 6 and all(t.route_json is None for t in added)  # audited only
    assert engine_count(st, WfData, run_id=rid2) == outs and st.run(rid2)["status"] == "completed"
    assert pair(st, rid2) == (0, 1) and engine_count(st, WfRun, parent_id=rid2) == 6
    # a duplicate resume: the replayed reply answers from its receipt, another reply finds the wait closed
    st._review = st.freeze(st.draft("workflow", "Review", approval_graph(a["agent"]["revision"])))
    rid3 = approval_debug(st, [{"id": "none", "kind": "break", "site": "Nowhere"}])
    w = st.run(rid3)["waits"][0]
    body = {"wait": w["wait"], "value": True, "requestId": "yes-1"}
    first = asyncio.run(runs.reply(st.host, st.actor, rid3, body))
    assert (first["state"], first["status"]) == ("won", "completed")
    assert asyncio.run(runs.reply(st.host, st.actor, rid3, body))["replayed"] is True
    with pytest.raises(ApiError) as e:
        asyncio.run(runs.reply(st.host, st.actor, rid3, {"wait": w["wait"], "value": False, "requestId": "no-1"}))
    assert (e.value.status, e.value.code) == (409, "wait_closed")
    assert kinds(st, rid3).count(("resume", "Approve")) == 1 and kinds(st, rid3).count(("node", "Record")) == 1
    assert len(st.host.world.sink.records([rid3])) == 1 and pair(st, rid3) == (9, 2)


# ---------------------------------------------------------------- the debugger's HTTP routes
async def test_debugger_routes_step_inspect_compare_and_return_to_draft(running_app):
    from backend.app.studio import store

    h = await running_app()
    api = h.api
    # the health names the step modes the commands route accepts (the Designer enables Into / Over / Out from it)
    assert (await api.get("/api/v1/studio/health")).json()["debugger"] == {"stepModes": ["into", "over", "out"]}
    assert (await api.post("/api/v1/studio/stores/dbg/init")).status_code == 200
    st = Studio(store.store_path("dbg", h.ctx.settings.state_dir))
    try:
        st.new_project("Blank")
        W, wf = loop_w(st)
        p = plan(st, {"id": "outer", "kind": "break", "site": "Loop/A", "round": 2})
        base = "/api/v1/studio/stores/dbg"

        async def launch(tag):
            r = await api.post(f"{base}/runs?wait=true", json={"project": st.project, "revision": wf["revision"],
                                                                "inputs": counter_inputs(st), "mode": "debug",
                                                                "plan": p, "requestId": tag})
            assert r.status_code == 201, r.text
            return r.json()["run"]
        rid = await launch("http-1")
        run = f"{base}/runs/{rid}"
        g = (await api.get(f"{run}/gates")).json()["gates"][0]
        assert (g["site"], g["round"], g["modes"]["out"]) == ("Loop/A", 2, False)
        r = await api.post(f"{run}/step", json={"gate": g["gate"], "mode": "out", "requestId": "s-0"})
        assert (r.status_code, r.json()["error"]["code"]) == (409, "step_out_at_root")
        r = await api.post(f"{run}/step", json={"gate": g["gate"], "mode": "sideways", "requestId": "s-1"})
        assert r.status_code == 400
        r = await api.post(f"{run}/step", json={"gate": g["gate"], "mode": "into", "requestId": "s-2"})
        assert r.status_code == 200 and r.json()["gate"]["callPath"] == "Loop[2]/A"
        assert (await api.get(f"{run}/step")).json()["step"]["state"] == "held"
        live = (await api.get(f"{run}/cut")).json()
        pinned = (await api.post(f"{run}/pin", json={"cursor": live["cursor"]})).json()
        assert (await api.get(f"{run}/cut", params={"at": pinned["cut"]})).json()["versions"] == pinned["versions"]
        prev = (await api.get(f"{run}/history", params={"at": pinned["cut"], "direction": "prev"})).json()
        cmp = (await api.get(f"{run}/cuts/compare", params={"a": prev["cut"], "b": pinned["cut"]})).json()
        assert cmp["events"] and all(e["cursor"] > prev["commit"] for e in cmp["events"])
        watched = (await api.post(f"{run}/watch", json={"data": ["rem", "nothing"]})).json()["watches"]
        assert [(w["data"], w["state"]) for w in watched] == [("rem", "committed"), ("nothing", "pending")]
        b_left = next(v for v in live["versions"] if v["data"] == "b_left")
        chain = (await api.get(f"{run}/producer/{b_left['version']}")).json()["chain"]
        assert chain[0]["data"] == "b_left"
        draft = await api.post(f"{run}/draft", json={"requestId": "d-1"})
        assert draft.status_code == 201 and draft.json()["fromRevision"] == wf["revision"]
        g = (await api.get(f"{run}/gates")).json()["gates"][0]
        r = await api.post(f"{run}/commands", json={"command": "continue", "gate": g["gate"], "requestId": "c-1"})
        assert r.json()["status"] == "completed"
        other = await launch("http-2")
        g = (await api.get(f"{base}/runs/{other}/gates")).json()["gates"][0]
        await api.post(f"{base}/runs/{other}/commands", json={"command": "continue", "gate": g["gate"],
                                                              "requestId": "c-2"})
        c = (await api.post(f"{base}/compare", json={"a": rid, "b": other})).json()
        assert all(e["same"] for e in c["data"] if e["data"] not in ("count", "small")) and c["work"] == []
        hold = await api.post(f"{base}/runs/{other}/hold", json={"requestId": "h-1"})
        assert hold.status_code == 409  # an ended run has nothing to hold
    finally:
        st.close()


async def test_the_run_stream_reports_each_hold_and_release_that_moves_no_status(running_app, monkeypatch):
    """A follower (the Designer's Follow live) hears a gate held at a later node as a `status` event, though the run
    stays `running` from one hold to the next."""
    from backend.app.studio import store

    h = await running_app()
    api = h.api
    assert (await api.post("/api/v1/studio/stores/dbg/init")).status_code == 200
    st = Studio(store.store_path("dbg", h.ctx.settings.state_dir))
    try:
        st.new_project("Blank")
        W, wf = loop_w(st)
        p = plan(st, {"id": "r2", "kind": "break", "site": "Loop/A", "round": 2},
                 {"id": "r3", "kind": "break", "site": "Loop/A", "round": 3})
        base = "/api/v1/studio/stores/dbg"
        r = await api.post(f"{base}/runs?wait=true", json={"project": st.project, "revision": wf["revision"],
                                                            "inputs": counter_inputs(st), "mode": "debug", "plan": p,
                                                            "requestId": "follow-1"})
        assert r.status_code == 201, r.text
        run = f"{base}/runs/{r.json()['run']}"
        polled: list[list[str]] = []
        held_ids = debug.held_ids
        monkeypatch.setattr(debug, "held_ids", lambda host, rid: polled.append(held_ids(host, rid)) or polled[-1])

        async def heard(gate):
            for _ in range(200):
                if polled and polled[-1] == [gate]:
                    return
                await asyncio.sleep(0.05)
            raise AssertionError(f"the stream never polled the hold {gate}: {polled}")

        async def follow():
            async with api.c.stream("GET", f"{run}/stream") as resp:
                return [x async for x in resp.aiter_lines()]
        stream = asyncio.create_task(follow())
        g2 = (await api.get(f"{run}/gates")).json()["gates"][0]
        assert (g2["site"], g2["round"]) == ("Loop/A", 2)
        await heard(g2["gate"])
        r = await api.post(f"{run}/commands", json={"command": "continue", "gate": g2["gate"], "requestId": "c-2"})
        assert r.status_code == 200, r.text
        g3 = (await api.get(f"{run}/gates")).json()["gates"][0]
        assert (g3["site"], g3["round"], (await api.get(run)).json()["status"]) == ("Loop/A", 3, "running")
        await heard(g3["gate"])
        r = await api.post(f"{run}/commands", json={"command": "continue", "gate": g3["gate"], "requestId": "c-3"})
        assert r.json()["status"] == "completed"
        lines = await asyncio.wait_for(stream, 30)
        said = [json.loads(lines[i + 1][6:]) for i, x in enumerate(lines) if x == "event: status"]
        # (a poll between a release and the next hold may also report the run running unheld)
        assert [(s["status"], s["held"]) for s in said if s["held"]] == [("running", [g2["gate"]]), ("running", [g3["gate"]])]
        assert (said[-1]["status"], said[-1]["held"]) == ("completed", [])
        assert [x for x in lines if x.startswith("event: ")][-1] == "event: end"
    finally:
        st.close()


def store_fingerprint(path):
    """Every row of the store file and every file beside it (the package copies, the tokens): what a write changes."""
    import hashlib
    import sqlite3

    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        rows = list(con.iterdump())
    finally:
        con.close()
    files = {str(p.relative_to(path.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(path.parent.rglob("*")) if p.is_file() and p != path
             and not p.name.endswith(("-wal", "-shm", "-journal"))}
    return rows, files


async def test_the_read_only_post_routes_check_compare_and_navigate_write_nothing(running_app):
    """POST check, compare and navigate are reads with a body: valid or refused, nothing in the store changes."""
    from backend.app.studio import store

    h = await running_app()
    api = h.api
    assert (await api.post("/api/v1/studio/stores/dbg/init")).status_code == 200
    path = store.store_path("dbg", h.ctx.settings.state_dir)
    st = Studio(path)
    try:
        st.new_project("Blank")
        W, wf = loop_w(st)
        base = "/api/v1/studio/stores/dbg"
        rids = []
        for tag in ("ro-1", "ro-2"):
            r = await api.post(f"{base}/runs?wait=true", json={"project": st.project, "revision": wf["revision"],
                                                                "inputs": counter_inputs(st), "requestId": tag})
            assert r.status_code == 201, r.text
            rids.append(r.json()["run"])
        rid, other = rids
        events = (await api.get(f"{base}/runs/{rid}/cut")).json()["events"]
        a_event = next(e for e in events if e["node"] == "A" and e["round"] == 2)
        before = store_fingerprint(path)
        answers = []

        async def post(url, body):
            r = await api.post(url, json=body)
            assert r.status_code < 500, r.text
            answers.append(r.status_code)
            return r.json()
        check = f"{base}/projects/{st.project}/check"
        await post(check, {"kind": "workflow", "body": loop_graph(call(W))})
        await post(check, {"kind": "workflow", "body": {"nodes": 5}})
        await post(check, {"kind": "nothing", "body": {}})
        await post(f"{base}/compare", {"a": rid, "b": other})
        await post(f"{base}/compare", {"a": {"run": rid, "loop": "Loop", "round": 1},
                                       "b": {"run": other, "loop": "Loop", "round": 2}})
        await post(f"{base}/compare", {"a": rid, "b": "run-nope"})
        nav = f"{base}/runs/{rid}/navigate"
        sel = (await post(nav, {"event": a_event["cursor"]}))["token"]
        for cmd_ in ("view", "producer", "previousRound", "nextRound", "parent", "live", "back"):
            got = await post(nav, {"command": cmd_, "selection": sel, "view": "data", "port": "remaining"})
            sel = got.get("token", sel)
        await post(nav, {"command": "sideways"})
        assert 200 in answers and any(c >= 400 for c in answers)
        assert store_fingerprint(path) == before
    finally:
        st.close()
