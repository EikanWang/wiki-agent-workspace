"""NATIVE/RECOVER: the Runtime §6 fault cases on the reused engine. A second host on the same store file stands for
another worker process. Faults are injected where a worker would see them: inside an adapter call (a sibling's
return, a stop, a clock at the lease), in a reply's durable order and in the grants between a pause and its resume.
Graphs are authored by hand in blank projects, and the harness alone knows the oracles."""
import asyncio
import collections
import dataclasses
import json
import threading
import types

import pytest
from sqlalchemy import select

from backend.app.errors import ApiError
from backend.app.models import WfData, WfOperation, WfRun, WfTransition, WfWait
from backend.app.studio import access, forks, runs, service
from backend.app.studio.host import Host
from backend.app.workflows.adapters import TransientError
from backend.app.workflows.native import runtime
from studio_support import (Studio, TAKE_SKILL, agent_node, approval_graph, call, leaf, loop_graph, s1_graph,
                            w_graph)
from test_studio_compose import chain_graph, model_calls, pair_inputs, publish_unchecked
from test_studio_debugger import cmd, counter_inputs, fork_calls, kinds, op_dispatches, plan
from test_studio_isolation import Lab, attempts, grant, single_body, skill_text, tool_calls
from test_studio_perf_recovery import Clock
from test_studio_perf_rounds import Diag, end


@pytest.fixture
def lab():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


def run_rows(st):
    return st.r(lambda db: db.execute("SELECT count(*) FROM run_meta").fetchone()[0])


def refused_launch(st, rev, inputs, actor=None):
    was, st.actor = st.actor, actor or st.actor
    try:
        with pytest.raises(ApiError) as e:
            st.launch(rev, inputs)
    finally:
        st.actor = was
    return e.value


def ops(st, rid):
    with st.host.db.read() as s:
        return {o.node: (o.status, o.attempts) for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))}


def versions_of(st, rid, data):
    with st.host.db.read() as s:
        return [v.value_json for v in s.scalars(select(WfData).where(WfData.run_id == rid, WfData.data_id == data))]


@pytest.fixture
def adapter(monkeypatch):
    """Run `during(hc, res)` inside each leaf's adapter call, after the provider answered and before the worker
    commits (what another worker, a stop or the clock does while this one holds the operation)."""
    real = runtime._agent
    hooks = []

    async def wrapped(engine, hc, values, key, policy):
        res = await real(engine, hc, values, key, policy)
        for h in list(hooks):
            got = await h(hc, res)
            res = got if got is not None else res
        return res
    monkeypatch.setattr(runtime, "_agent", wrapped)
    return hooks


# ---------------------------------------------------------------- bindings: depth nine, a denied grant, an alias
def test_recover_depth_nine_a_denied_sibling_grant_and_an_older_ancestor_alias_are_refused_before_launch(lab):
    st = lab
    a = st.take_agent()
    W = st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))
    # the shared child first through a short path, then at depth nine (stored past validation)
    short = st.freeze(st.draft("workflow", "Short", chain_graph(W)))
    assert st.run(st.launch(short["revision"], pair_inputs(st)))["status"] == "completed"
    level = W
    for k in range(2, 9):
        level = st.freeze(st.draft("workflow", f"Level {k}", chain_graph(level)))
    nine = publish_unchecked(st, st.draft("workflow", "Level 9", chain_graph(level))["definition"], chain_graph(level))
    calls0, rows0 = model_calls(st), run_rows(st)
    e = refused_launch(st, nine["revision"], pair_inputs(st))
    assert (e.status, e.code) == (422, "depth_exceeded") and "reaches 9" in e.details["diagnostics"][0]["message"]
    assert (model_calls(st), run_rows(st)) == (calls0, rows0)
    # an alias to an older ancestor revision: A r2 → X r1 → A r1 is a cycle through the definition, whatever the revision
    A = st.freeze(st.draft("workflow", "A", chain_graph(W)))
    X = st.freeze(st.draft("workflow", "X", chain_graph(A)))
    A2 = publish_unchecked(st, A["definition"], chain_graph(X))
    e = refused_launch(st, A2["revision"], pair_inputs(st))
    assert (e.status, e.code) == (422, "call_cycle")
    assert "A r2 → X r1 (at nodes.C.workflow) → A r1" in e.details["diagnostics"][0]["message"]
    assert (model_calls(st), run_rows(st)) == (calls0, rows0)
    # two sibling calls, one of them bound to a definition whose grant the launching principal lacks
    V = st.freeze(st.draft("workflow", "V", w_graph(a["agent"]["revision"])))

    def siblings(first, second, name):
        g = chain_graph(first)
        g["data"] |= {"d_left": {"type": "Integer"}, "d_taken": {"type": "Integer"}}
        g["nodes"]["C"]["next"] = {"completed": {"node": "D"}}
        g["nodes"]["D"] = call(second)({"remaining": "c_left", "width": "width"}, {"left": "d_left", "taken": "d_taken"},
                                       {"done": {"node": "End"}})
        g["nodes"]["End"]["in"] = {"left": "d_left", "taken": "d_taken"}
        return st.freeze(st.draft("workflow", name, g))
    mixed, same = siblings(W, V, "Mixed"), siblings(W, W, "Same")
    R = service.REVIEWER
    grant(st, R, "run", True)
    st.w(access.set_visibility, service.OWNER, st.project, R, V["definition"], False)
    e = refused_launch(st, mixed["revision"], pair_inputs(st), actor=R)
    assert (e.status, e.code, e.location) == (422, "binding_denied", "nodes.D.workflow")
    shown = e.message + json.dumps(e.details)  # nothing behind the site is named
    assert '"V"' not in shown and V["revision"] not in shown and V["definition"] not in shown
    assert (model_calls(st), run_rows(st)) == (calls0, rows0)
    # the two permitted sibling calls at a valid depth run as two independent invocations
    st.actor = R
    try:
        rid = st.launch(same["revision"], pair_inputs(st))
    finally:
        st.actor = service.OWNER
    r = st.run(rid)
    kids = sorted((i for i in r["invocations"] if i["depth"] == 2), key=lambda i: runs.author_path(i["callPath"]))
    assert r["status"] == "completed" and st.outputs(rid) == {"left": 7, "taken": 2}
    assert [runs.author_path(i["callPath"]) for i in kids] == ["C", "D"] and len({i["run"] for i in kids}) == 2
    got = [{v["data"]: v["value"] for v in runs.data(st.host, st.actor, rid, i["run"])["versions"]
            if v["data"] in ("remaining", "left")} for i in kids]
    assert got == [{"remaining": 11, "left": 9}, {"remaining": 9, "left": 7}]


# ---------------------------------------------------------------- the head advances during an adapter call
def mixed_fork(st):
    """Fork: arm left calls W (its child is driven by whichever worker gets to it), arm right is the leaf itself."""
    a = st.take_agent()
    W = st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))
    g = fork_calls(W, W)
    g["nodes"]["R"] = agent_node(a["agent"]["revision"], {"remaining": "count", "width": "small"},
                                 {"left": "r_left", "taken": "r_taken"}, {"done": {"node": "Join"}})
    return st.freeze(st.draft("workflow", "Mixed", g))


def sibling_returns(st, other):
    """The left arm's child, driven to its End and delivered by another worker while R's adapter call is open."""
    async def hook(hc, res):
        if hc.run.parent is not None or hc.node != "R" or other:
            return None
        with hc.engine.db.read() as s:
            kid = s.scalar(select(WfRun).where(WfRun.parent_id == hc.run.id))
        other.append(Host(st.path))
        before = hc.engine.load(hc.run.id).version
        await other[0].engine.drive(kid.id)
        assert hc.engine.load(hc.run.id).version > before == hc.run.version  # the head moved under the worker
        return None
    return hook


def test_recover_a_sibling_return_during_an_adapter_call_is_revalidated_without_a_second_provider_call(lab, adapter):
    st = lab
    wf = mixed_fork(st)
    other = []
    adapter.append(sibling_returns(st, other))
    try:
        rid = st.launch(wf["revision"], counter_inputs(st))
    finally:
        for h in other:
            h.close()
    assert other and st.run(rid)["status"] == "completed" and st.outputs(rid) == {"left": 9, "taken": 2}
    op = st.host.engine.op_id(dataclasses.replace(st.host.engine.load(rid), node="R", loop=None, iteration=0))
    # the first result was committed on the reread head: one attempt, one provider call, one output set
    assert ops(st, rid)["R"] == ("done", 1) and op_dispatches(st, op) == 1
    assert versions_of(st, rid, "r_left") == ["9"] and versions_of(st, rid, "l_left") == ["9"]
    seq = [k for k in kinds(st, rid) if k[1] in ("L", "R", "Join", "Done")]
    assert seq == [("call", "L"), ("return", "L"), ("node", "R"), ("node", "Join"), ("end", "Done")]


@pytest.mark.parametrize("reread", [False, True])
def test_recover_a_result_at_lease_expiry_is_retried_and_one_answered_before_it_commits_after_a_late_reread(
        lab, adapter, monkeypatch, reread):
    """A result at exactly the lease is expired: discarded, asked again. A result answered before the lease whose
    commit lost to a sibling's return is committed on the reread head even when the reread ends after the lease:
    the attempt was answered, so the commit never dispatches it again."""
    st = lab
    st.host.clock = clock = Clock()
    wf = mixed_fork(st)
    other = []
    if reread:
        # the sibling returns during the call; the lease runs out while the worker rereads the head
        adapter.append(sibling_returns(st, other))
        real = runtime._revalidate

        def late_reread(a, h, hc, key):
            clock.t = hc.lease
            return real(a, h, hc, key)
        monkeypatch.setattr(runtime, "_revalidate", late_reread)
    else:
        async def at_lease(hc, res):
            if hc.node == "R" and hc.op_attempt == 1:
                clock.t = hc.lease  # the result arrives exactly at the deadline: expired
        adapter.append(at_lease)
    try:
        rid = st.launch(wf["revision"], counter_inputs(st))
    finally:
        for h in other:
            h.close()
    assert st.run(rid)["status"] == "completed" and st.outputs(rid) == {"left": 9, "taken": 2}
    op = f"{rid}:-:0:R"
    with st.host.db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.op_id == op).order_by(WfTransition.seq)))
    if reread:
        # the answered attempt committed once: no retry, one provider call, one output version
        assert other and [(t.kind, t.attempt) for t in trs] == [("node", 1)]
        assert versions_of(st, rid, "r_left") == ["9"] and op_dispatches(st, op) == 1 and ops(st, rid)["R"] == ("done", 1)
        return
    assert [(t.kind, t.attempt) for t in trs] == [("retry", 1), ("node", 2)]
    timeout = json.loads(trs[0].decision_json)["timeout"]
    assert timeout["discarded"] is True and timeout["arrivedAt"] == timeout["deadline"]
    # the expired result wrote nothing: one output version, from the second attempt; two provider calls in all
    assert versions_of(st, rid, "r_left") == ["9"] and op_dispatches(st, op) == 2 and ops(st, rid)["R"] == ("done", 2)


def commit_error(st, node, exc):
    """Raise `exc` inside the checkpoint transaction that commits `node`'s result (once): a commit-time error."""
    real, raised = st.host.engine.on_commit, []

    def hook(s, run, transitions, *rest):
        if not raised and any(t.get("kind") == "node" and t.get("node") == node for t in transitions):
            raised.append(node)
            raise exc
        return real(s, run, transitions, *rest)
    st.host.engine.on_commit = hook
    return raised


@pytest.mark.parametrize("exc", [
    TransientError("the store was busy"),
    runtime.AttemptTimeout(types.SimpleNamespace(now=lambda: 61.0, op_attempt=1), 0.0, 60, None, {}),
    RuntimeError("a defect in the commit")], ids=["transient", "attempt-timeout", "defect"])
def test_recover_an_error_raised_while_committing_an_answered_attempt_never_dispatches_it_again(lab, exc):
    """TransientError, AttemptTimeout or anything else raised by the commit of an answered attempt: the run fails
    handler_error with nothing of the result written; the provider was called once and no retry was recorded."""
    st = lab
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Flat", s1_graph(a["agent"]["revision"])))
    raised = commit_error(st, "B", exc)
    rid = st.launch(wf["revision"], counter_inputs(st, large=5))
    op = f"{rid}:-:0:B"
    r = st.run(rid)
    assert raised == ["B"] and (r["status"], r["exitReason"]) == ("failed", "handler_error")
    assert op_dispatches(st, op) == 1 and ops(st, rid)["B"] == ("failed", 1)
    with st.host.db.read() as s:
        kinds_ = [t.kind for t in s.scalars(select(WfTransition).where(WfTransition.op_id == op))]
    assert "retry" not in kinds_ and "node" not in kinds_ and versions_of(st, rid, "b_left") == []
    st.drive(rid)  # driving again does not ask again
    assert op_dispatches(st, op) == 1


# ---------------------------------------------------------------- a pure call's stale result and a wrong unit
MICROS = {"type": {"kind": "scalar", "base": "integer", "unit": "µs"}}


def timed_flow(st):
    st.component("type", "Micros", MICROS)
    iface = {"inputs": {"remaining": "Integer", "width": "Integer"}, "outputs": {"left": "Micros", "taken": "Micros"},
             "outcomes": {"done": ["left", "taken"]}}
    a = st.agent("Timed", iface, TAKE_SKILL)
    g = {"schemaVersion": 4, "registry": "studio@1", "entry": "T", "returns": ["completed"],
         "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                  "t_left": {"type": "Micros"}, "t_taken": {"type": "Micros"},
                  "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"}},
         "nodes": {"T": agent_node(a["agent"]["revision"], {"remaining": "count", "width": "small"},
                                   {"left": "t_left", "taken": "t_taken"}, {"done": {"node": "End"}}),
                   "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "count", "taken": "small"},
                           "out": {"left": "r_left", "taken": "r_taken"}}}}
    return st.freeze(st.draft("workflow", "Timed flow", g))


def test_recover_a_result_in_the_wrong_unit_is_refused_without_a_retry(lab, adapter):
    st = lab
    wf = timed_flow(st)
    reported = {}

    async def in_unit(hc, res):
        return dataclasses.replace(res, units=dict(reported))
    adapter.append(in_unit)
    reported.update(left="ms")  # the worker measured in milliseconds; the port is microseconds
    rid = st.launch(wf["revision"], counter_inputs(st))
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "unit_mismatch")
    assert st.outputs(rid)["diagnostics"] == [{"code": "unit_mismatch", "message": "ms is not µs", "path": "left"}]
    assert ops(st, rid)["T"][1] == 1 and op_dispatches(st, f"{rid}:-:0:T") == 1  # no retry, no conversion
    assert [(e["kind"], e["node"], e["attempt"]) for e in st.events(rid)] == [("start", "T", 1), ("fail", "T", 1)]
    assert versions_of(st, rid, "t_left") == []
    reported.clear()
    reported.update(left="µs", taken="µs")
    rid = st.launch(wf["revision"], counter_inputs(st))
    assert st.run(rid)["status"] == "completed" and versions_of(st, rid, "t_left") == ["9"]


# ---------------------------------------------------------------- a human Wait: restart, replay, subject, equality
def deadline_of(st, rid):
    with st.host.db.read() as s:
        return s.scalar(select(WfWait.deadline).where(WfWait.run_id == rid, WfWait.status == "active"))


def reply(st, rid, value, key, actor=service.REVIEWER, wait=None):
    w = wait or st.run(rid)["waits"][0]["wait"]
    return asyncio.run(runs.reply(st.host, actor, rid, {"wait": w, "value": value, "requestId": key}))


def test_recover_a_wait_across_restart_one_receipt_no_stale_grant_and_durable_order_picks_the_winner(lab):
    st = lab
    st.host.clock = clock = Clock()
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Review", approval_graph(a["agent"]["revision"])))

    def start(subject):
        return st.launch(wf["revision"], {**counter_inputs(st), "subject": st.input("subject", "Text", subject)})
    rid = start("release 1")
    wid = st.run(rid)["waits"][0]["wait"]
    # restart during the wait: a new worker on the same store finds the same wait and its deadline
    deadline = deadline_of(st, rid)
    st.restart()
    st.host.clock = clock
    runs.recover(st.host)
    asyncio.run(st.host.engine.recover())
    assert st.run(rid)["waits"][0]["wait"] == wid and deadline_of(st, rid) == deadline
    first = reply(st, rid, True, "approve-1")
    assert (first["state"], first["status"]) == ("won", "completed")
    # the replayed decision answers from its receipt: no second continuation, one authorized record
    again = reply(st, rid, True, "approve-1", wait=wid)
    assert again["replayed"] is True and again["admission"] == first["admission"]
    assert kinds(st, rid).count(("resume", "Approve")) == 1 and kinds(st, rid).count(("node", "Record")) == 1
    assert len(st.host.world.sink.records([rid])) == 1
    # the same decision for another subject is not a grant: refused, the new wait stays open and nothing is recorded
    rid2 = start("release 2")
    wid2 = st.run(rid2)["waits"][0]["wait"]
    with pytest.raises(ApiError) as e:
        reply(st, rid2, True, "approve-1", wait=wid2)
    assert (e.value.status, e.value.code) == (409, "request_conflict")
    assert st.run(rid2)["status"] == "waiting" and st.run(rid2)["waits"][0]["wait"] == wid2
    assert ("node", "Record") not in kinds(st, rid2) and st.host.world.sink.records([rid2]) == []
    # a reply and the timeout at deadline equality: the durable order decides, and reversing it reverses the winner
    clock.t = deadline_of(st, rid2)
    won = reply(st, rid2, True, "approve-2")  # committed at the deadline, before the timeout
    assert won["state"] == "won" and asyncio.run(runs.tick(st.host)) == []
    assert [k for k in kinds(st, rid2) if k[1] == "Approve"] == [("wait", "Approve"), ("resume", "Approve")]
    assert len(st.host.world.sink.records([rid2])) == 1
    rid3 = start("release 3")
    clock.t = deadline_of(st, rid3)
    assert asyncio.run(runs.tick(st.host)) == [rid3]  # the timeout committed first, at the deadline
    with pytest.raises(ApiError) as e:
        reply(st, rid3, True, "approve-3", wait=wid_of(st, rid3))
    assert (e.value.status, e.value.code) == (409, "wait_closed")
    assert [k for k in kinds(st, rid3) if k[1] == "Approve"] == [("wait", "Approve"), ("timeout", "Approve")]
    assert st.run(rid3)["status"] == "completed" and st.host.world.sink.records([rid3]) == []


def wid_of(st, rid):
    with st.host.db.read() as s:
        return s.scalar(select(WfWait.id).where(WfWait.run_id == rid))


# ---------------------------------------------------------------- one more repeat at the cap
def test_recover_a_repeat_requested_at_the_cap_is_shown_denied_with_explicit_exit_publications(lab):
    st = lab
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Capped", loop_graph(leaf(a["agent"]["revision"]), limit=2)))
    rid = st.launch(wf["revision"], counter_inputs(st))
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("partial", "budget_exhausted") and st.outputs(rid) == {"left": 3, "taken": 2}
    last = [(e["kind"], e["node"], e["round"], e["outcome"], e["route"]) for e in st.events(rid)][-3:]
    assert last == [("node", "Empty", 2, "false", {"repeat": "A"}),  # the authored route asked for Round 3
                    ("exit", "Empty", 2, "budget_exhausted", {"node": "End"}),
                    ("end", "End", 0, "partial", None)]
    rv = runs.round_view(st.host, st.actor, rid)
    assert rv["iterations"] == [1, 2]
    assert rv["round"]["end"] == {"kind": "exit", "reason": "budget_exhausted", "repeat": None, "deniedRepeat": "A",
                                  "limit": 2}
    # the exit publishes its declared values explicitly, from Round 2
    ins = rv["nodes"]["End"]["inputs"]
    assert {p: (ins[p]["value"], ins[p]["producer"]["opId"]) for p in ("left", "taken", "reason")} == {
        "left": (3, f"{rid}:Loop:2:Empty"), "taken": (2, f"{rid}:Loop:2:Empty"),
        "reason": ("budget_exhausted", f"{rid}:Loop:2:Empty")}
    with st.host.db.read() as s:
        assert not list(s.scalars(select(WfOperation).where(WfOperation.run_id == rid, WfOperation.iteration == 3)))
        assert not list(s.scalars(select(WfData).where(WfData.run_id == rid, WfData.iteration == 3)))


# ---------------------------------------------------------------- revocation while paused, a stop while leased
def test_recover_a_grant_revoked_while_paused_blocks_the_read_and_the_dispatch_on_resume(lab):
    st = lab
    lb = Lab(st)
    read = lb.tool("Fixture read")
    reader = lb.agent("Reader", {"item": "Text"}, {"out": "Text"}, lb.skill("Reader skill", skill_text(
        "reader", {"out": "concat(r.status, '')"}, ["item"],
        steps=[{"call": "tool.read-echo@1", "args": {"query": "item"}, "as": "r"}])), tools=[read], required=[read])
    wf = lb.workflow("Read once", single_body(reader))
    rid = st.launch(wf["revision"], {"item": st.input("item", "Text", "x")}, mode="debug",
                    plan=plan(st, {"id": "before", "kind": "break", "site": "A"}))
    g = st.run(rid)["gate"]
    assert g["site"] == "A" and model_calls(st) == 0
    grant(st, "local-host", "read", False)  # the leaf's read grant, revoked while it is paused
    cmd(st, rid, g)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "access_denied")
    [att] = attempts(st, rid)
    assert att["invoked"] is False and tool_calls(st, rid) == []
    grant(st, "local-host", "read", True)


def test_recover_stopping_a_run_while_its_worker_is_leased_gives_no_late_success_and_keeps_the_last_value(lab, adapter):
    st = lab
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Flat", s1_graph(a["agent"]["revision"])))
    other = st.launch(wf["revision"], counter_inputs(st, large=5), drive=False)
    rid = st.launch(wf["revision"], counter_inputs(st, large=5), drive=False)
    stopped = []

    async def stop_during_b(hc, res):
        if hc.run.id == rid and hc.node == "B" and not stopped:
            stopped.append(runs.cancel(st.host, service.OWNER, rid))  # another actor's stop, while B's call is open
    adapter.append(stop_during_b)
    st.drive(rid)
    st.drive(other)
    assert stopped and stopped[0]["status"] == "failed"
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "cancelled")
    # B's provider answered, but nothing of it was committed: no route, no output, no End
    assert op_dispatches(st, f"{rid}:-:0:B") == 1
    assert ("node", "B") not in kinds(st, rid) and ("end", "End") not in kinds(st, rid)
    assert versions_of(st, rid, "b_left") == [] and versions_of(st, rid, "r_left") == []
    st.drive(rid)  # driving again does not revive it
    assert st.run(rid)["status"] == "failed" and op_dispatches(st, f"{rid}:-:0:B") == 1
    # the last verified value stays readable to who may read it
    seen = {v["data"]: v["value"] for v in runs.data(st.host, service.REVIEWER, rid)["versions"]}
    assert (seen["a_left"], seen["a_taken"]) == (9, 2) and "b_left" not in seen
    # the other run, driven by the same worker, is untouched
    assert st.run(other)["status"] == "completed" and st.outputs(other) == {"left": 7, "taken": 2}


# ---------------------------------------------------------------- a fork start raced by a replay and a recovery
def branch_rows(st, child):
    """The committed rows of a branch's run tree: its runs, transitions by kind, operations and data versions."""
    with st.host.db.read() as s:
        tree = [r.id for r in s.scalars(select(WfRun).where(WfRun.root_id == child))]
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id.in_(tree))))
        n_ops = len(list(s.scalars(select(WfOperation).where(WfOperation.run_id.in_(tree)))))
        n_data = len(list(s.scalars(select(WfData).where(WfData.run_id.in_(tree)))))
    entries = [t for t in trs if t.kind == "enter" and (t.note or "").startswith("branch of ")]
    return len(tree), len(entries), sorted(collections.Counter(t.kind for t in trs).items()), n_ops, n_data


def test_recover_a_replayed_fork_launch_and_a_recovery_racing_the_first_start_move_the_branch_once(monkeypatch):
    """While the first start of a confirmed branch is between its moved check and its move, a replay of the same
    launch and a recovery run on other threads and a recovery on the same one: the branch is moved once, every
    start returns the same branch, and it runs exactly like an undisturbed fork of the same Round."""
    d = Diag({1: [99, 76], 2: [69]}, outer=2, local=2, levels=3)
    st = d.st
    try:
        rid = d.launch(100)
        p = runs.fork_preview(st.host, st.actor, rid, {"round": 2})
        body = {"token": p["token"], "requestId": "race-1"}
        real, racers, got, inner = forks._move, [], [], []

        def move(host, owner, *rest):
            if not racers:
                racers.extend(threading.Thread(target=lambda f=f: got.append(f())) for f in (
                    lambda: runs.fork_launch(st.host, st.actor, rid, body)["run"], lambda: forks.recover(st.host)))
                for t in racers:
                    t.start()
                inner.extend(forks.recover(st.host))
            return real(host, owner, *rest)
        monkeypatch.setattr(forks, "_move", move)
        child = runs.fork_launch(st.host, st.actor, rid, body)["run"]
        for t in racers:
            t.join(60)
        assert racers and not any(t.is_alive() for t in racers)
        # the replay returns the same branch; the other recovery found it moved (or had nothing left to start)
        assert inner == [child] and child in got and all(x in (child, [], [child]) for x in got) and len(got) == 2
        assert branch_rows(st, child)[1] == 1 and forks.recover(st.host) == []
        monkeypatch.setattr(forks, "_move", real)
        st.drive(child)
        _, quiet = d.fork(rid, "race-2", round=2)
        assert branch_rows(st, child) == branch_rows(st, quiet) and end(st, child) == end(st, quiet)
    finally:
        st.close()
