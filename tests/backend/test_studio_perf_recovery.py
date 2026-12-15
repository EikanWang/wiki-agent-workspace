"""Crash, restart, retry and late delivery in the nested Round diagnostics of the performance pack (V13 DBG-15,
TXN-03, TRC-07, CAN-10, NLP-03), on real execution: a worker dies inside or right after an engine transaction (a
`SimulatedCrash`, which no handler may catch), a fresh host is built on the same store file and recovers, and the
test delivers the duplicate and late results itself. The fixtures are the ones of `test_studio_perf_rounds`."""
import asyncio
import datetime as dt
import json

import pytest

from backend.app.models import WfCharge, WfData, WfOperation, WfReturn, WfRun, WfTransition
from backend.app.studio import runs
from backend.app.workflows.fixtures import SimulatedCrash
from backend.app.workflows.native import calls, runtime
from backend.app.workflows.native.registry import NativeResult

from test_studio_perf_rounds import ASSERT_70, CHECK_FAULT, SEVEN, TWO, Diag, by_data, calls_of, check_ops, counts, end


class Clock:
    """The store's clock under test control: a retry delay or a slow attempt advances it, nothing sleeps."""

    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)

    def advance(self, seconds):
        self.t += seconds


def restart(d):
    """A new worker process on the same store: a fresh host, its launches and runs recovered from the file."""
    clock, faults = d.st.host.clock, d.st.host.test_faults
    host = d.st.restart()
    host.clock, host.test_faults = clock, faults
    runs.recover(host)
    asyncio.run(host.engine.recover())
    return host


def boundary_rows(d, rid):
    return d.st.r(lambda db: [tuple(r) for r in db.execute(
        "SELECT loop, round, transition_seq, digest FROM boundary WHERE run_id=? ORDER BY round", (rid,))])


def root_steps(d, rid, kinds):
    return [(e["kind"], e["round"]) for e in d.st.events(rid) if e["run"] == rid and e["kind"] in kinds]


def slot_versions(d, rid, data, it):
    with d.st.host.db.read() as s:
        return list(s.query(WfData).filter(WfData.run_id == rid, WfData.data_id == data, WfData.iteration == it))


def tree_state(d, rid):
    """Everything a replay could add: the run tree's transitions, operations, data versions and returns."""
    tree = [r.id for r in runs._tree(d.st.host, rid)]
    with d.st.host.db.read() as s:
        return (s.query(WfTransition).filter(WfTransition.run_id.in_(tree)).count(),
                s.query(WfOperation).filter(WfOperation.run_id.in_(tree)).count(),
                s.query(WfData).filter(WfData.run_id.in_(tree)).count(),
                s.query(WfReturn).filter(WfReturn.parent_run_id.in_(tree)).count(),
                s.query(WfCharge).filter(WfCharge.root_id == rid).count(), len(tree))


@pytest.fixture
def seven():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    d.st.host.clock = Clock()
    yield d
    d.st.close()


# ---------------------------------------------------------------- DBG-15 / TXN-03: crashes at the R7 entry
def test_a_crash_inside_the_r7_entry_leaves_r6_open_and_no_boundary_and_recovery_commits_exactly_one(seven):
    d, st = seven, seven.st
    rid = d.launch(130, rules=[ASSERT_70], drive=False)
    real = st.host.engine.on_round
    seen = []

    def dies(s, run, entry):
        real(s, run, entry)  # the boundary row is written in the entry transaction, then the worker dies
        if run.id == rid and entry["iteration"] == 7:
            seen.append(entry)
            raise SimulatedCrash("the worker dies while the R7 entry and its boundary commit")

    st.host.engine.on_round = dies
    with pytest.raises(SimulatedCrash):
        st.drive(rid)
    assert [e["loop"] for e in seen] == ["Tune"]
    # nothing of the entry is visible: R6 is still open, no R7 slot, no partial boundary
    assert [r[1] for r in boundary_rows(d, rid)] == [1, 2, 3, 4, 5, 6]
    head = st.run(rid)
    assert (head["status"], st.host.engine.load(rid).iteration) == ("running", 6)
    assert ("repeat", 7) not in root_steps(d, rid, ("repeat",))
    assert slot_versions(d, rid, "base", 7) == []
    r6 = next(c for c in calls_of(st, rid) if c[0] == 6)
    assert r6[2] == "completed"
    with st.host.db.read() as s:
        assert s.get(WfReturn, r6[1]) is not None  # the R6 body work is durable

    restart(d)
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    rows = boundary_rows(d, rid)
    assert [r[1] for r in rows] == [1, 2, 3, 4, 5, 6, 7] and len({r[1] for r in rows}) == len(rows)
    assert root_steps(d, rid, ("repeat",)).count(("repeat", 7)) == 1
    assert [c[0] for c in calls_of(st, rid)] == [1, 2, 3, 4, 5, 6, 7]  # R6 ran once, not again
    b7 = json.loads(st.r(lambda db: db.execute("SELECT state FROM boundary WHERE run_id=? AND round=7",
                                                 (rid,)).fetchone()[0]))
    (base7,) = slot_versions(d, rid, "base", 7)
    assert b7["iteration"] == 7 and b7["state"]["data"]["base"] == base7.id and json.loads(base7.value_json) == 76


def test_a_crash_after_the_r7_entry_commits_leaves_one_entry_one_slot_set_and_an_idempotent_replay(seven):
    d, st = seven, seven.st
    rid = d.launch(130, rules=[ASSERT_70], drive=False)
    eng = st.host.engine
    real = eng._commit
    first = {}

    def on_round_dies(s, run, entry):
        if run.id == rid and entry["iteration"] == 7 and "crashed" not in first:
            first["crashed"] = True
            raise SimulatedCrash("first crash: inside the R7 entry")
        runs.record_boundary(s, run, entry)

    eng.on_round = on_round_dies
    with pytest.raises(SimulatedCrash):
        st.drive(rid)
    assert [r[1] for r in boundary_rows(d, rid)] == [1, 2, 3, 4, 5, 6] and eng.load(rid).iteration == 6
    body = check_ops(st, rid)

    # the second worker commits the R7 entry and dies before it acknowledges (before its next step)
    clock = st.host.clock
    host = st.restart()
    host.clock = clock
    eng, real = host.engine, host.engine._commit
    acked = []

    def commit_then_die(run, **kw):
        real(run, **kw)
        if run.id == rid and any(t.get("kind") == "repeat" and t.get("iteration") == 7 for t in kw["transitions"]):
            acked.append(run.version + 1)
            raise SimulatedCrash("second crash: after the R7 entry committed, before its acknowledgement")

    eng._commit = commit_then_die
    runs.recover(host)
    with pytest.raises(SimulatedCrash):
        asyncio.run(eng.recover())
    assert len(acked) == 1
    assert root_steps(d, rid, ("repeat",)).count(("repeat", 7)) == 1
    assert len(slot_versions(d, rid, "base", 7)) == 1 and [r[1] for r in boundary_rows(d, rid)][-1] == 7
    assert eng.load(rid).iteration == 7 and eng.load(rid).version == acked[0]
    assert check_ops(st, rid) == body  # the R1-R6 body work is durable and not repeated

    restart(d)
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert root_steps(d, rid, ("repeat",)).count(("repeat", 7)) == 1 and len(slot_versions(d, rid, "base", 7)) == 1
    assert [r[1] for r in boundary_rows(d, rid)] == [1, 2, 3, 4, 5, 6, 7]
    assert {k: v for k, v in check_ops(st, rid).items() if k[0] <= 6} == body
    # replaying the recovery changes nothing
    settled, rows = tree_state(d, rid), counts(st)
    restart(d)
    st.drive(rid)
    assert tree_state(d, rid) == settled and counts(st) == rows
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})


# ---------------------------------------------------------------- TRC-07: three attempts, a crash after sealing
def test_three_attempts_of_one_check_a_crash_after_the_child_sealed_and_a_duplicate_return_change_nothing():
    fault = dict(CHECK_FAULT, id="fault-check-6-5-twice", body=dict(CHECK_FAULT["body"], transient=2))
    d = Diag(SEVEN, faults=[fault])
    st = d.st
    st.host.clock = Clock()
    try:
        rid = d.launch(130, drive=False)
        r6 = {}
        real = calls._consume

        def dies(engine, parent, child, arm, head):
            if parent.id == rid and parent.iteration == 6 and "id" not in r6:
                r6["id"] = child.id
                raise SimulatedCrash("the worker dies after the R6 child sealed, before the caller consumed it")
            return real(engine, parent, child, arm, head)

        calls._consume = dies
        try:
            with pytest.raises(SimulatedCrash):
                st.drive(rid)
        finally:
            calls._consume = real
        child = r6["id"]
        with st.host.db.read() as s:
            assert s.get(WfRun, child).status == "completed" and s.get(WfReturn, child) is None
        cursor_page = runs.events(st.host, st.actor, rid)
        cursor = cursor_page[-1]["cursor"]
        mine = [e for e in cursor_page if e["run"] == rid]
        assert (mine[-1]["kind"], mine[-1]["round"]) == ("call", 6)
        assert st.run(rid)["status"] == "waiting"

        restart(d)
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        # the duplicate return of the sealed R6 result is recorded and applies nothing
        settled = tree_state(d, rid)
        assert asyncio.run(calls.deliver(st.host.engine, child)) is False
        dup = [e for e in st.events(rid) if e["run"] == rid and e["kind"] == "duplicate"]
        call6 = next(e for e in st.events(rid) if e["run"] == rid and e["kind"] == "call" and e["round"] == 6)
        assert [(e["op"], e["note"]) for e in dup] == [(call6["op"], "a duplicate return of a consumed child result: "
                                                                     "not applied")]
        assert tree_state(d, rid)[1:] == settled[1:] and tree_state(d, rid)[0] == settled[0] + 1
        assert root_steps(d, rid, ("return",)).count(("return", 6)) == 1
        assert root_steps(d, rid, ("repeat",)).count(("repeat", 7)) == 1
        with st.host.db.read() as s:
            assert [r.duplicates for r in s.query(WfReturn).filter(WfReturn.child_run_id == child)] == [1]
        # the earlier cursor still shows the caller waiting on the call
        assert [e for e in runs.events(st.host, st.actor, rid) if e["cursor"] <= cursor] == cursor_page
        # one logical Check, three attempts on identical inputs, one output set
        op = check_ops(st, rid)[(6, 5)]
        att = [e for e in st.events(rid) if e["op"] == op]
        assert [(e["kind"], e["attempt"]) for e in att] == [("retry", 1), ("retry", 2), ("node", 3)]
        with st.host.db.read() as s:
            o = s.get(WfOperation, op)
            assert (o.attempts, o.status) == (3, "done")
            dec = [json.loads(t.decision_json) for t in s.query(WfTransition).filter(WfTransition.op_id == op)
                   .order_by(WfTransition.seq)]
            assert s.query(WfCharge).filter(WfCharge.op_id == op).count() == 1
        assert dec[0]["inputs"] == dec[1]["inputs"] == dec[2]["inputs"]
        local = [v for v in runs.data(st.host, st.actor, rid, child)["versions"] if v["iteration"] == 5]
        assert [v["value"] for v in local if v["data"] == "c_verified"] == [76]
        assert len([v for v in local if v["data"] in ("c_verified", "c_saved", "ok")]) == 3
    finally:
        st.close()


# ---------------------------------------------------------------- CAN-10: a delayed R1 value after entering R2
def test_a_delayed_round_one_return_after_the_feedback_commit_and_a_crash_never_replaces_the_round_two_input():
    d = Diag(TWO, outer=2, local=2, levels=3)
    st = d.st
    try:
        rid = d.launch(100, drive=False)
        eng, real = st.host.engine, st.host.engine._commit

        def dies(run, **kw):
            real(run, **kw)
            if run.id == rid and any(t.get("kind") == "repeat" and t.get("iteration") == 2 for t in kw["transitions"]):
                raise SimulatedCrash("the worker dies after the feedback commit of Round 2")

        eng._commit = dies
        with pytest.raises(SimulatedCrash):
            st.drive(rid)
        root = by_data(st, rid)
        assert root[("base", 2)]["value"] == 76 and [c[0] for c in calls_of(st, rid)] == [1]
        r1 = calls_of(st, rid)[0][1]

        host = st.restart()
        # the first Round's result is delivered again after Round 2 was entered: recorded, never applied
        assert asyncio.run(calls.deliver(host.engine, r1)) is False
        call1 = next(e for e in st.events(rid) if e["run"] == rid and e["kind"] == "call" and e["round"] == 1)
        assert [e["op"] for e in st.events(rid) if e["run"] == rid and e["kind"] == "duplicate"] == [call1["op"]]
        runs.recover(host)
        asyncio.run(host.engine.recover())
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        assert asyncio.run(calls.deliver(host.engine, r1)) is False
        root = by_data(st, rid)
        assert len(slot_versions(d, rid, "base", 2)) == 1 and root[("base", 2)]["value"] == 76
        assert root[("base", 2)]["producer"]["from"] == {"data": "e_verified", "version": root[("e_verified", 1)]["id"]}
        # Round 2 runs once: one candidate, and the Measure of its patch sees 76 and Round 2 once
        assert [c[0] for c in calls_of(st, rid)] == [1, 2]
        r2 = calls_of(st, rid)[1][1]
        (cand,) = [c for _n, c, _s, _x in calls_of(st, r2)]
        measures = [e for e in st.events(rid) if e["run"] == r2 and e["kind"] == "node" and e["node"] == "Measure"]
        assert len(measures) == 1 and measures[0]["note"] == "69 us at R2.1 for sync@2.1"
        with st.host.db.read() as s:
            t = s.query(WfTransition).filter(WfTransition.run_id == r2, WfTransition.seq == measures[0]["seq"]).one()
            dec = json.loads(t.decision_json)
            seen = {p: json.loads(s.get(WfData, a["version"]).value_json) for p, a in dec["inputs"].items()}
        assert dec["base"] == 76 and seen == {"base": 76, "outer": 2, "round": 1, "plan": "sync", "patch": "sync@2.1"}
        assert {e["node"] for e in st.events(rid) if e["run"] == cand and e["kind"] == "node"} == {"Analyst", "Engineer"}
        # every input of the Round 2 call is a Round 2 version (no Round 1 value stands in for one)
        call2 = next(e for e in st.events(rid) if e["run"] == rid and e["kind"] == "call" and e["round"] == 2)
        with st.host.db.read() as s:
            ct = s.query(WfTransition).filter(WfTransition.run_id == rid, WfTransition.seq == call2["seq"]).one()
        used = json.loads(ct.decision_json)["inputs"]
        assert used["base"]["version"] == root[("base", 2)]["id"] and used["outer"]["version"] == root[("outer", 2)]["id"]
        assert used["base"]["version"] not in (root[("e_verified", 1)]["id"], root[("base", 1)]["id"])
    finally:
        st.close()


# ---------------------------------------------------------------- NLP-03: a timed-out attempt delivered late
def test_a_timed_out_check_attempt_is_retried_and_its_late_result_is_discarded():
    slow = {"id": "slow-check-6-5", "kind": "fault", "body": {"target": "check", "outer": 6, "round": 5, "slow": 1,
                                                              "seconds": 120}}
    d = Diag(SEVEN, faults=[slow])
    st = d.st
    st.host.clock = Clock()
    try:
        rid = d.launch(130)
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        op = check_ops(st, rid)[(6, 5)]
        att = [e for e in st.events(rid) if e["op"] == op]
        assert [(e["kind"], e["attempt"]) for e in att] == [("retry", 1), ("node", 2)]
        with st.host.db.read() as s:
            trs = list(s.query(WfTransition).filter(WfTransition.op_id == op).order_by(WfTransition.seq))
            dec = [json.loads(t.decision_json) for t in trs]
        timeout = dec[0]["timeout"]
        assert (timeout["attempt"], timeout["limitSeconds"], timeout["elapsedSeconds"], timeout["discarded"]) == \
            (1, 60, 120, True)
        assert timeout["arrivedAt"] > timeout["deadline"] and dec[0]["inputs"] == dec[1]["inputs"] == timeout["inputs"]
        child = trs[0].run_id
        before = tree_state(d, rid), runs.data(st.host, st.actor, rid, child)
        late = runtime.late_result(st.host.engine, op, 1, NativeResult("done", {"verified": 76, "saved": 4,
                                                                                 "accepted": True}))
        assert (late["recorded"], late["discarded"], late["operation"]) == (True, True, {"status": "done", "attempts": 2})
        again = runtime.late_result(st.host.engine, op, 1, NativeResult("done", {"verified": 76}))
        assert again["recorded"] is False
        with pytest.raises(ValueError):
            runtime.late_result(st.host.engine, op, 3, NativeResult("done", {}))
        # one recorded late step; no data, Round, return or charge was added and nothing was overwritten
        after = tree_state(d, rid)
        assert after[0] == before[0][0] + 1 and after[1:] == before[0][1:]
        assert runs.data(st.host, st.actor, rid, child) == before[1]
        assert [e["kind"] for e in st.events(rid) if e["op"] == op] == ["retry", "node", "late"]
        local = [v for v in runs.data(st.host, st.actor, rid, child)["versions"] if v["iteration"] == 5]
        assert [v["value"] for v in local if v["data"] == "c_verified"] == [76]
        with st.host.db.read() as s:
            assert s.query(WfCharge).filter(WfCharge.op_id == op).count() == 1
        assert sorted(k for k in check_ops(st, rid) if k[0] == 6) == [(6, 1), (6, 2), (6, 3), (6, 4), (6, 5)]
        assert [c[0] for c in calls_of(st, rid)] == [1, 2, 3, 4, 5, 6, 7]
    finally:
        st.close()
