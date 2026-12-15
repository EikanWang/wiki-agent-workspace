"""Agent Studio control flow and composition (MS1 C03, C04; V13 WFA-08..11, CAN-04..07, CMP-05/07/08/10/11; V14 C1)
on real runs of the reused engine. Every graph is hand-built in an empty project through the ordinary service; the
oracles are the acceptance texts' values."""
import asyncio
import datetime as dt
import json

import pytest
from sqlalchemy import select

from backend.app.errors import ApiError
from backend.app.models import WfCharge, WfReturn, WfTransition, WfWait
from backend.app.studio import compose, host as hostmod, runs, service
from backend.app.workflows.adapters import AmbiguousEffect
from backend.app.workflows.native import calls as ncalls
from studio_support import (Studio, TAKE_IFACE, TAKE_SKILL, agent_node, approval_graph, call, enclosing_graph, leaf,
                            loop_graph, w_graph)


class Clock:
    """The store's clock under test control (wait deadlines are read on it)."""

    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)


class Crash(BaseException):
    """The worker process dies here (not an error any handler may catch)."""


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    s.clock = Clock()
    s.host.clock = s.clock
    yield s
    s.close()


def restart(st):
    st.restart()
    st.host.clock = st.clock


def ints(st, **values):
    return {k: st.input(k, "Integer", v) for k, v in values.items()}


def texts(st, **values):
    return {k: st.input(k, "Text", v) for k, v in values.items()}


def transitions(st, rid, **where):
    with st.host.db.read() as s:
        rows = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
    return [t for t in rows if all(getattr(t, k) == v for k, v in where.items())]


def versions(st, rid, run=None):
    return runs.data(st.host, st.actor, rid, run)["versions"] if run else runs.data(st.host, st.actor, rid)["versions"]


def kinds(st, rid, run=None):
    return [(e["kind"], e["node"], e["outcome"]) for e in st.events(rid) if e["run"] == (run or rid)]


def counts(st):
    return st.r(lambda db: {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                            for t in ("dispatch_record", "run_meta", "definition", "draft", "wf_runs")})


def reply(st, rid, wait, value, key, actor=None):
    return asyncio.run(runs.reply(st.host, actor or st.actor, rid, {"wait": wait, "value": value, "requestId": key}))


def event(st, rid, subject, value, reply_id):
    return asyncio.run(st.host.engine.deliver_event(runs.REPLY_EVENT, {"waitKey": subject, "value": value,
                                                                       "replyId": reply_id, "actor": st.actor},
                                                    f"fixture:{rid}"))


# ---------------------------------------------------------------- graphs
def branch_graph():
    """Decision x == 0, Branch: true adds small (T), false takes the max (F); a Merge picks the selected arm's value."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Dec", "returns": ["completed"],
            "data": {"x": {"type": "Integer", "input": "x"}, "small": {"type": "Integer", "input": "small"},
                     "zero": {"type": "Integer", "literal": 0}, "is_zero": {"type": "Boolean"},
                     "case": {"type": "Text"}, "t_val": {"type": "Integer"}, "f_val": {"type": "Integer"},
                     "m_val": {"type": "Integer"}, "r": {"type": "Integer"}},
            "nodes": {
                "Dec": {"kind": "decision", "op": "eq", "in": {"left": "x", "right": "zero"}, "out": {"value": "is_zero"},
                        "next": {"done": {"node": "Br"}}},
                "Br": {"kind": "branch", "in": {"selector": "is_zero"}, "out": {"selected": "case"},
                       "next": {"true": {"node": "T"}, "false": {"node": "F"}}},
                "T": {"kind": "task", "handler": "core.add@1", "in": {"left": "x", "right": "small"},
                      "out": {"value": "t_val"}, "next": {"done": {"node": "M"}}},
                "F": {"kind": "task", "handler": "core.max@1", "in": {"left": "x", "right": "small"},
                      "out": {"value": "f_val"}, "next": {"done": {"node": "M"}}},
                "M": {"kind": "merge", "branch": "Br", "cases": {"true": {"value": "t_val"}, "false": {"value": "f_val"}},
                      "out": {"value": "m_val"}, "next": {"done": {"node": "End"}}},
                "End": {"kind": "end", "handler": "core.value-end@1", "in": {"value": "m_val"}, "out": {"value": "r"}}}}


def gate_graph(record=False):
    """A child that waits for an approval of its subject (and records an approved one when `record`), returning the
    subject."""
    nxt = {"node": "Record"} if record else {"node": "End"}
    nodes = {"Approve": {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "subject"},
                         "out": {"reviewer": "reviewer"},
                         "next": {"approved": nxt, "refused": {"node": "End"}, "timeout": {"node": "End"}}},
             "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "subject"}, "out": {"text": "text"}}}
    data = {"subject": {"type": "Text", "input": "subject"}, "reviewer": {"type": "Text"}, "text": {"type": "Text"}}
    if record:
        nodes["Record"] = {"kind": "task", "handler": "core.record@1", "in": {"subject": "subject"},
                           "out": {"receipt": "receipt"}, "next": {"done": {"node": "End"}}}
        data["receipt"] = {"type": "Text"}
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Approve", "returns": ["completed"], "data": data,
            "nodes": nodes}


def record_graph():
    """A child whose only work is the protected action; it returns the receipt."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Record", "returns": ["completed"],
            "data": {"subject": {"type": "Text", "input": "subject"}, "receipt": {"type": "Text"},
                     "text": {"type": "Text"}},
            "nodes": {"Record": {"kind": "task", "handler": "core.record@1", "in": {"subject": "subject"},
                                 "out": {"receipt": "receipt"}, "next": {"done": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "receipt"},
                              "out": {"text": "text"}}}}


def single_call(child, port="subject"):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Call", "returns": ["completed"],
            "data": {"s": {"type": "Text", "input": port}, "t": {"type": "Text"}, "out": {"type": "Text"}},
            "nodes": {"Call": call(child)({"subject": "s"}, {"text": "t"}, {"done": {"node": "End"}}),
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "t"}, "out": {"text": "out"}}}}


def fork_graph(arm_a, arm_b, b_data):
    """A Fork of arm `a` (CallA) and arm `b`; the Join reads both arms' results; End returns arm a's text."""
    data = {"sa": {"type": "Text", "input": "sa"}, "opened": {"type": "ArmList"}, "arrived": {"type": "ArmList"},
            "ta": {"type": "Text"}, "out": {"type": "Text"}, **b_data}
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Fork", "returns": ["completed"], "data": data,
            "nodes": {
                "Fork": {"kind": "fork", "arms": [{"id": "a", "node": "CallA"}, {"id": "b", "node": arm_b[0]}],
                         "out": {"openedArms": "opened"}, "join": "Join"},
                "CallA": arm_a({"subject": "sa"}, {"text": "ta"}, {"done": {"node": "Join"}}),
                arm_b[0]: arm_b[1],
                "Join": {"kind": "join", "fork": "Fork", "in": {"a": "ta", "b": arm_b[2]},
                         "out": {"completedArms": "arrived"}, "next": {"done": {"node": "End"}}},
                "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "ta"}, "out": {"text": "out"}}}}


def two_gates(G):
    return fork_graph(call(G), ("CallB", call(G)({"subject": "sb"}, {"text": "tb"}, {"done": {"node": "Join"}}), "tb"),
                      {"sb": {"type": "Text", "input": "sb"}, "tb": {"type": "Text"}})


def relay(child, agent_rev):
    """W's interface (remaining, width → left, taken) with its first site calling `child`."""
    g = w_graph(agent_rev)
    a = g["nodes"]["A"]
    g["nodes"]["A"] = call(child)(a["in"], a["out"], a["next"])
    return g


def pair_graph(site_a, site_b):
    """A flat root of two sites A then B (B takes from what A left); End returns B's pair."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "A", "returns": ["completed"],
            "data": {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                     "a_left": {"type": "Integer"}, "a_taken": {"type": "Integer"},
                     "b_left": {"type": "Integer"}, "b_taken": {"type": "Integer"},
                     "r_left": {"type": "Integer"}, "r_taken": {"type": "Integer"}},
            "nodes": {"A": site_a({"remaining": "count", "width": "small"}, {"left": "a_left", "taken": "a_taken"},
                                  {"done": {"node": "B"}}),
                      "B": site_b({"remaining": "a_left", "width": "small"}, {"left": "b_left", "taken": "b_taken"},
                                  {"done": {"node": "End"}}),
                      "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "b_left", "taken": "b_taken"},
                              "out": {"left": "r_left", "taken": "r_taken"}}}}


def diags(v):
    return [(x["code"], x["path"], x["message"]) for x in v["diagnostics"]]


def refused_before_work(st, name, body):
    """Validation names the problem and freezing refuses it: no revision, no run, no dispatch."""
    d = st.draft("workflow", name, body)
    v = st.validate(d)
    before = counts(st)
    with pytest.raises(ApiError) as e:
        st.freeze(d)
    assert (e.value.status, e.value.code) == (422, "invalid")
    after = counts(st)
    assert (after["wf_runs"], after["dispatch_record"]) == (before["wf_runs"], before["dispatch_record"])
    return v


# ---------------------------------------------------------------- Decision, Branch, Merge (WFA-08, CAN-05, CAN-06)
def test_wfa08_can06_each_case_runs_one_arm_and_one_merge_of_that_arm(st):
    wf = st.freeze(st.draft("workflow", "Branching", branch_graph()))
    for x, arm, other, value in ((0, "T", "F", 2), (5, "F", "T", 5)):
        rid = st.launch(wf["revision"], ints(st, x=x, small=2))
        assert st.outputs(rid) == {"value": value}
        assert [n for k, n, _ in kinds(st, rid) if k == "node"] == ["Dec", "Br", arm, "M"]
        mine, theirs = ("t_val", "f_val") if arm == "T" else ("f_val", "t_val")
        vs = versions(st, rid)
        assert not [v for v in vs if v["data"] == theirs]  # the inactive consumer never ran
        [merged] = [v for v in vs if v["data"] == "m_val"]  # one version, produced by the Merge
        assert (merged["producer"]["node"], merged["value"]) == ("M", value)
        [m] = transitions(st, rid, node="M")
        assert set(json.loads(m.decision_json)["inputs"]) == {"value"}
        assert json.loads(m.decision_json)["inputs"]["value"]["data"] == mine  # only that arm's data


def test_wfa08_can05_a_missing_producer_or_an_unreachable_input_is_refused_before_dispatch(st):
    g = branch_graph()
    del g["nodes"]["F"]
    g["nodes"]["Br"]["next"]["false"] = {"node": "M"}
    v = refused_before_work(st, "No false producer", g)
    assert diags(v) == [
        ("unsatisfied_dependency", "nodes.M.cases.false.value",
         "M.value needs f_val (nothing), which is not committed on every path that reaches it when Br selects 'false'"),
        ("no_producer", "data.f_val", "f_val has no input, literal or producing output port")]
    g = branch_graph()
    g["nodes"]["End"]["in"]["value"] = "t_val"
    v = refused_before_work(st, "Unreachable input", g)
    assert diags(v) == [
        ("unsatisfied_dependency", "nodes.End.in.value",
         "End.value needs t_val (T.value), which is not committed on every path that reaches it: "
         "Dec (done) → Br (false) → F (done) → M (done) → End arrives without it")]


def test_native_control_an_unbounded_control_cycle_is_refused(st):
    g = branch_graph()
    g["nodes"]["T"]["next"]["done"] = {"node": "Dec"}
    v = refused_before_work(st, "Cycle", g)
    assert ("cycle", "nodes.Br", "the routes form a control cycle: Br → T → Dec → Br") in diags(v)


# ---------------------------------------------------------------- Fork and Join (WFA-09, CAN-04, CAN-07, CMP-08)
def test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order(st):
    G = st.freeze(st.draft("workflow", "Gate", gate_graph()))
    P = st.freeze(st.draft("workflow", "Two gates", two_gates(G)))
    results = []
    for first, second in (("b", "a"), ("a", "b")):
        rid = st.launch(P["revision"], texts(st, sa="ship A", sb="ship B"))
        r = st.run(rid)
        assert r["status"] == "waiting"
        ws = {w["callPath"]: w for w in r["waits"]}
        assert sorted(ws) == ["CallA", "CallB"]  # both children advanced to their Wait before any reply
        child = {runs.author_path(i["callPath"]): i["run"] for i in r["invocations"]}
        assert kinds(st, rid) == [("start", "Fork", None), ("node", "Fork", "opened"), ("call", "CallA", "started"),
                                  ("call", "CallB", "started")]
        arm = {"a": "CallA", "b": "CallB"}
        reply(st, rid, ws[arm[first]]["wait"], True, f"{first}-{rid}")
        # the reply resumed only its own child; the other still waits and nothing after the Join ran
        r = st.run(rid)
        assert [w["callPath"] for w in r["waits"]] == [arm[second]]
        assert ("end", "End", "completed") in kinds(st, rid, child[arm[first]])
        assert not [k for k in kinds(st, rid, child[arm[second]]) if k[0] == "end"]
        assert ("node", "Join", "done") not in kinds(st, rid)
        # restart after the first arm completed, then its duplicate notification before the second arrives
        restart(st)
        subject = "ship A" if first == "a" else "ship B"
        assert not event(st, rid, subject, True, f"dup-{rid}").get("resumed")
        st.drive(rid)
        assert st.run(rid)["status"] == "waiting" and ("node", "Join", "done") not in kinds(st, rid)
        res = reply(st, rid, st.run(rid)["waits"][0]["wait"], True, f"{second}-{rid}")
        assert res["status"] == "completed"
        ks = kinds(st, rid)
        assert ks.count(("node", "Join", "done")) == 1 and ks.count(("end", "End", "completed")) == 1
        assert [k for k in ks if k[0] == "call"] == [("call", "CallA", "started"), ("call", "CallB", "started")]
        assert sorted(k for k in ks if k[0] == "return") == [("return", "CallA", "completed"),
                                                            ("return", "CallB", "completed")]
        assert len([i for i in st.run(rid)["invocations"] if i["depth"] == 2]) == 2  # one call per activation
        [join] = transitions(st, rid, node="Join")
        [arrived] = [v for v in versions(st, rid) if v["data"] == "arrived"]
        # the Join's output and its route are one committed step
        assert (json.loads(join.route_json), arrived["producer"]["opId"]) == ({"node": "End"}, join.op_id)
        results.append((arrived["value"], st.outputs(rid)))
        restart(st)  # a replay after restart changes nothing
        st.drive(rid)
        assert kinds(st, rid) == ks
        # a duplicated return of the first child is recorded and continues nothing
        assert asyncio.run(ncalls.deliver(st.host.engine, child[arm[first]])) is False
        assert kinds(st, rid) == ks + [("duplicate", None, "completed")]
    assert results[0] == results[1] == (["a", "b"], {"text": "ship A"})


def test_wfa09_can07_a_failed_arm_fences_the_group_and_no_success_path_follows(st):
    G = st.freeze(st.draft("workflow", "Gate", gate_graph(record=True)))
    bad = st.agent("Bad", TAKE_IFACE, TAKE_SKILL, settings={"permanentFailure": True})["agent"]["revision"]
    g = fork_graph(call(G), ("B", agent_node(bad, {"remaining": "count", "width": "small"}, {"left": "l", "taken": "t"},
                                             {"done": {"node": "Join"}}), "l"),
                   {"count": {"type": "Integer", "input": "count"}, "small": {"type": "Integer", "input": "small"},
                    "l": {"type": "Integer"}, "t": {"type": "Integer"}})
    P = st.freeze(st.draft("workflow", "Failing arm", g))
    rid = st.launch(P["revision"], {**texts(st, sa="ship A"), **ints(st, count=11, small=2)})
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "provider_failed")
    [child] = [i for i in r["invocations"] if i["depth"] == 2]
    assert (child["status"], child["exitReason"]) == ("blocked", "fenced")
    assert r["waits"] == []
    with st.host.db.read() as s:
        assert list(s.scalars(select(WfWait).where(WfWait.run_id == child["run"]))) == []
    assert kinds(st, rid, child["run"]) == [("start", "Approve", None), ("block", "Approve", "fenced")]
    # a late approval reaches nothing: no Join, no End, no protected action
    assert event(st, rid, "ship A", True, "late").get("resumed") == []
    ks = kinds(st, rid)
    assert ("fail", "B", "provider_failed") in ks and not [k for k in ks if k[1] in ("Join", "End")]
    assert st.host.world.sink.records([rid, child["run"]]) == []
    assert "text" not in st.outputs(rid)


# ---------------------------------------------------------------- retry, repeat, budget (WFA-10, NATIVE/LOOP)
def test_wfa10_a_retry_in_an_inner_loop_keeps_its_operation_and_a_repeat_is_a_fresh_local_round(st):
    a = st.take_agent()
    W = st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))
    E = st.freeze(st.draft("workflow", "Enclosing", enclosing_graph(W)))
    wf = st.freeze(st.draft("workflow", "Outer", loop_graph(call(E, ("completed", "partial")))))
    base = st.launch(wf["revision"], ints(st, count=11, small=2))
    st.host.faults.append({"site": "A", "call": "Loop[1]/A → Local[1]/W", "transient": 1})
    rid = st.launch(wf["revision"], ints(st, count=11, small=2))
    st.host.faults.clear()
    assert st.outputs(rid) == st.outputs(base) == {"left": 0, "taken": 0}
    atts = runs.usage(st.host, st.actor, rid)["attempts"]
    [failed] = [x for x in atts if x["state"] == "transient"]
    same = [x for x in atts if x["op"] == failed["op"]]
    assert [(x["attemptNo"], x["state"]) for x in same] == [(1, "transient"), (2, "succeeded")]
    digests = st.r(lambda db: [r[0] for r in db.execute(
        "SELECT inputs_digest FROM dispatch_record WHERE op_id=? ORDER BY attempt_no", (failed["op"],))])
    assert len(digests) == 2 and digests[0] == digests[1]
    assert len(atts) == len(runs.usage(st.host, st.actor, base)["attempts"]) + 1  # the next attempt only
    # the retry happened in the first call of the inner Loop; its repeat is a fresh local Round (a new operation)
    inner = [e for e in st.events(rid) if runs.author_path(e["callPath"]) == "Loop[1]/A"]
    assert [(e["kind"], e["round"]) for e in inner if e["node"] == "W"] == [
        ("enter", 1), ("call", 1), ("return", 1), ("repeat", 2), ("call", 2), ("return", 2)]
    w_ops = [e["op"] for e in inner if e["kind"] == "call"]
    assert len(set(w_ops)) == 2 and [o.rsplit(":", 2)[-2] for o in w_ops] == ["1", "2"]
    assert [runs.author_path(i["callPath"]) for i in st.run(rid)["invocations"] if i["depth"] == 3][:2] == [
        "Loop[1]/A → Local[1]/W", "Loop[1]/A → Local[2]/W"]
    # parent numbering and the shared root budget are those of the run without the fault
    outer = lambda r: [(e["kind"], e["node"], e["round"]) for e in st.events(r) if e["run"] == r]  # noqa: E731
    assert outer(rid) == outer(base)
    assert runs.usage(st.host, st.actor, rid)["budget"] == runs.usage(st.host, st.actor, base)["budget"]


def test_native_loop_carried_versions_one_activation_per_retry_and_a_denied_repeat(st):
    a = st.take_agent()
    L = st.freeze(st.draft("workflow", "Two rounds", loop_graph(leaf(a["agent"]["revision"]), limit=2)))
    rid = st.launch(L["revision"], ints(st, count=11, small=2))
    assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("partial", "budget_exhausted")
    vs = {(v["iteration"], v["data"]): v for v in versions(st, rid)}
    # the slot of Round 2 is a new version carried from Round 1's B.left, and A of Round 2 read exactly it
    [rep] = transitions(st, rid, kind="repeat")
    slot = json.loads(rep.decision_json)["slots"]["remaining"]
    assert slot["version"] == vs[(2, "rem")]["id"] and slot["from"]["version"] == vs[(1, "b_left")]["id"]
    assert vs[(2, "rem")]["value"] == vs[(1, "b_left")]["value"] == 7
    [a2] = transitions(st, rid, node="A", iteration=2, kind="node")
    assert json.loads(a2.decision_json)["inputs"]["remaining"]["version"] == vs[(2, "rem")]["id"]
    # the requested route (repeat A) and the effective one (exit to End) of the denied repeat
    req = transitions(st, rid, node="Empty", iteration=2)
    assert [(t.kind, t.outcome, json.loads(t.route_json)) for t in req] == [
        ("node", "false", {"repeat": "A"}), ("exit", "budget_exhausted", {"node": "End"})]
    dec = json.loads(req[1].decision_json)
    assert (dec["reason"], dec["deniedRepeat"], dec["limit"]) == ("budget_exhausted", "A", 2)
    # a retried operation is one activation of the root budget
    def charges(r):
        with st.host.db.read() as s:
            return list(s.scalars(select(WfCharge.op_id).where(WfCharge.root_id == r)))
    st.host.faults.append({"site": "Loop/A", "transient": 2})
    again = st.launch(L["revision"], ints(st, count=11, small=2))
    st.host.faults.clear()
    assert sorted(o.split(":", 1)[1] for o in charges(again)) == sorted(o.split(":", 1)[1] for o in charges(rid))
    assert [x["state"] for x in runs.usage(st.host, st.actor, again)["attempts"]].count("transient") == 4


# ---------------------------------------------------------------- approval (WFA-11)
def test_wfa11_only_an_authorized_unexpired_decision_resumes_once(st):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Review", approval_graph(a["agent"]["revision"])))
    ins = lambda s: {**ints(st, count=11, small=2), **texts(st, subject=s)}  # noqa: E731

    # restart at the approval, then a principal without the approve grant is refused
    rid = st.launch(wf["revision"], ins("ship it"))
    restart(st)
    w = st.run(rid)["waits"][0]
    st.w(service.set_grant, st.actor, st.project, service.REVIEWER, "approve", False)
    with pytest.raises(ApiError) as e:
        reply(st, rid, w["wait"], True, "rv-1", actor=service.REVIEWER)
    assert e.value.status == 403 and st.run(rid)["status"] == "waiting"
    # a valid approval resumes once; the same approval again is refused; one protected action
    assert reply(st, rid, w["wait"], True, "ok-1")["status"] == "completed"
    with pytest.raises(ApiError) as e:
        reply(st, rid, w["wait"], True, "ok-2")
    assert (e.value.status, e.value.code) == (409, "wait_closed")
    assert [k for k in kinds(st, rid) if k[1] == "Approve"] == [("wait", "Approve", None),
                                                               ("resume", "Approve", "approved")]
    assert len(st.host.world.sink.records([rid])) == 1

    # a rejection follows its own route, with no protected action
    no = st.launch(wf["revision"], ins("hold it"))
    reply(st, no, st.run(no)["waits"][0]["wait"], False, "no-1")
    assert ("resume", "Approve", "refused") in kinds(st, no) and "Record" not in [k[1] for k in kinds(st, no)]
    assert st.host.world.sink.records([no]) == []

    # expiry follows the timeout route; the stale approval sent after it is refused
    late = st.launch(wf["revision"], ins("too late"))
    lw = st.run(late)["waits"][0]
    st.clock.t += 86400 - 1
    assert asyncio.run(runs.tick(st.host)) == [] and st.run(late)["status"] == "waiting"
    st.clock.t += 2
    assert asyncio.run(runs.tick(st.host)) == [late]
    assert st.run(late)["status"] == "completed"
    assert [k for k in kinds(st, late) if k[1] == "Approve"] == [("wait", "Approve", None),
                                                                ("timeout", "Approve", "timeout")]
    with pytest.raises(ApiError) as e:
        reply(st, late, lw["wait"], True, "stale-1")
    assert (e.value.status, e.value.code) == (409, "wait_closed")
    assert st.host.world.sink.records([late]) == []

    # continue at a breakpoint on the approval does not approve it
    plan = runs.create_plan(st.host, st.actor, {"project": st.project,
                                                "rules": [{"id": "b", "kind": "break", "site": "Approve"}]})
    dbg = st.launch(wf["revision"], ins("debug"), mode="debug", plan=plan["plan"])
    gate = st.run(dbg)["gate"]
    assert gate["site"] == "Approve"
    res = asyncio.run(runs.command(st.host, st.actor, dbg, {"command": "continue", "gate": gate["gate"]}))
    assert res["status"] == "waiting"
    r = st.run(dbg)
    assert [w["node"] for w in r["waits"]] == ["Approve"] and r["gate"] is None
    assert "resume" not in [k[0] for k in kinds(st, dbg)] and st.host.world.sink.records([dbg]) == []
    assert reply(st, dbg, r["waits"][0]["wait"], True, "dbg-1")["status"] == "completed"
    assert len(st.host.world.sink.records([dbg])) == 1


# ---------------------------------------------------------------- composition (CMP-05, 07, 10, 11)
def test_cmp05_a_cycle_through_another_definition_is_refused_with_its_path_and_siblings_are_separate(st):
    a = st.take_agent()["agent"]["revision"]
    B = st.freeze(st.draft("workflow", "B", w_graph(a)))
    C = st.freeze(st.draft("workflow", "C", relay(B, a)))
    A = st.freeze(st.draft("workflow", "A", relay(C, a)))
    cyc = st.draft_from(B["revision"])
    st.save(cyc, relay(A, a))
    v = st.validate(cyc)
    [d] = [x for x in v["diagnostics"] if x["code"] == "call_cycle"]
    # located at the draft's call site; every step names the definition, its revision and the site that calls it
    assert d["path"] == "nodes.A.workflow"
    assert d["cycle"] == [{"definition": A["definition"], "name": "A", "revision": 1, "site": "nodes.A.workflow"},
                          {"definition": C["definition"], "name": "C", "revision": 1, "site": "nodes.A.workflow"},
                          {"definition": B["definition"], "name": "B", "revision": 1, "site": "nodes.A.workflow"}]
    assert d["message"] == ("B would call itself through revision 1 of its own definition: B (this draft) → "
                            "A r1 (at nodes.A.workflow) → C r1 (at nodes.A.workflow) → B r1 (at nodes.A.workflow)")
    with pytest.raises(ApiError):
        st.freeze(cyc)
    # one child reused at two sibling sites: two invocations, each with its own inputs, state and result
    wf = st.freeze(st.draft("workflow", "Siblings", pair_graph(call(B), call(B))))
    rid = st.launch(wf["revision"], ints(st, count=11, small=2))
    assert st.outputs(rid) == {"left": 7, "taken": 2}
    kids = [i for i in st.run(rid)["invocations"] if i["depth"] == 2]
    assert [runs.author_path(i["callPath"]) for i in kids] == ["A", "B"] and len({i["run"] for i in kids}) == 2
    assert {i["workflow"] for i in kids} == {B["revision"]}
    got = [{v["data"]: v["value"] for v in versions(st, rid, i["run"]) if v["data"] in ("remaining", "left")}
           for i in kids]
    assert got == [{"remaining": 11, "left": 9}, {"remaining": 9, "left": 7}]


def test_cmp07_crashes_around_a_child_reuse_its_invocation_and_map_one_output_set(st, monkeypatch):
    a = st.take_agent()["agent"]["revision"]
    W = st.freeze(st.draft("workflow", "W", w_graph(a)))
    wf = st.freeze(st.draft("workflow", "Caller", pair_graph(call(W), leaf(a))))
    dispatches = lambda: st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record").fetchone()[0])  # noqa: E731

    # crash after the call committed its child, before the child ran
    rid = st.launch(wf["revision"], ints(st, count=11, small=2), drive=False)
    assert asyncio.run(st.host.engine.drive(rid, until=lambda r: r.status == "waiting")) == "waiting"
    [kid] = [i for i in st.run(rid)["invocations"] if i["depth"] == 2]
    restart(st)
    st.drive(rid)
    assert st.outputs(rid) == {"left": 7, "taken": 2}
    assert [i["run"] for i in st.run(rid)["invocations"] if i["depth"] == 2] == [kid["run"]]
    assert kinds(st, rid) == [("start", "A", None), ("call", "A", "started"), ("return", "A", "completed"),
                              ("node", "B", "done"), ("end", "End", "completed")]

    # crash after the child sealed its result, before the caller consumed it; then a duplicate return
    real, crashed = ncalls.deliver, []

    async def crash_once(engine, child, notify=False):
        if not crashed:
            crashed.append(child)
            raise Crash("the worker dies after the child sealed its result")
        return await real(engine, child, notify)
    monkeypatch.setattr(ncalls, "deliver", crash_once)
    rid2 = st.launch(wf["revision"], ints(st, count=11, small=2), drive=False)
    with pytest.raises(Crash):
        st.drive(rid2)
    monkeypatch.setattr(ncalls, "deliver", real)
    with st.host.db.read() as s:
        assert s.get(WfReturn, crashed[0]) is None  # sealed, not consumed
    before = dispatches()
    restart(st)
    st.drive(rid2)
    assert st.outputs(rid2) == {"left": 7, "taken": 2}
    assert dispatches() == before + 1  # only B ran; the sealed child was delivered, not rerun
    assert asyncio.run(ncalls.deliver(st.host.engine, crashed[0])) is False
    with st.host.db.read() as s:
        assert s.get(WfReturn, crashed[0]).duplicates == 1
    ks = kinds(st, rid2)
    assert ks.count(("return", "A", "completed")) == 1 and ks.count(("duplicate", None, "completed")) == 1
    mapped = [(v["data"], v["value"]) for v in versions(st, rid2) if v["data"] in ("a_left", "a_taken")]
    assert sorted(mapped) == [("a_left", 9), ("a_taken", 2)]  # one mapped output set


def test_cmp10_old_runs_keep_the_original_child_and_only_the_new_caller_uses_the_new_one(st):
    a = st.take_agent()["agent"]["revision"]
    W1 = st.freeze(st.draft("workflow", "W", w_graph(a)))
    old_caller = st.freeze(st.draft("workflow", "Old caller", pair_graph(call(W1), leaf(a))))
    body = {"project": st.project, "requestId": "old-run", "revision": old_caller["revision"], "mode": "normal",
            "inputs": ints(st, count=11, small=2)}
    old = runs.launch(st.host, st.actor, body)["run"]
    st.drive(old)
    looped = st.freeze(st.draft("workflow", "Old loop", loop_graph(call(W1))))
    old_loop = st.launch(looped["revision"], ints(st, count=11, small=2))
    start = lambda r: json.loads(transitions(st, r, kind="start")[0].decision_json)  # noqa: E731
    W2 = st.edit(W1["revision"], lambda b: b["nodes"]["Pass"].update(handler="core.pair-pass@1",
                                                                      next={"done": {"node": "End"}}) or
                 b["data"].update(note={"type": "Integer", "literal": 1}))
    assert W2["number"] == 2 and W2["revision"] != W1["revision"]
    new_caller = st.freeze(st.draft("workflow", "New caller", pair_graph(call(W2), leaf(a))))
    new = st.launch(new_caller["revision"], ints(st, count=11, small=2))
    again = st.launch(old_caller["revision"], ints(st, count=11, small=2))
    child = lambda r: [i["workflow"] for i in st.run(r)["invocations"] if i["depth"] == 2]  # noqa: E731
    assert (child(old), child(again), child(new)) == ([W1["revision"]], [W1["revision"]], [W2["revision"]])
    assert start(again)["digest"] == start(old)["digest"] != start(new)["digest"]
    # the replayed launch command is the old run, still resolving the original bytes
    assert runs.launch(st.host, st.actor, body)["run"] == old
    assert st.r(service.get_revision, st.actor, W1["revision"])["digest"] == W1["digest"]
    assert st.outputs(old) == st.outputs(new) == {"left": 7, "taken": 2}
    # a replay of the old run from its Round 2 boundary resolves the original child bytes too
    p = runs.fork_preview(st.host, st.actor, old_loop, {"round": 2})
    branch = runs.fork_launch(st.host, st.actor, old_loop, {"token": p["token"], "requestId": "replay-1"})["run"]
    st.drive(branch)
    assert st.outputs(branch) == st.outputs(old_loop)
    assert set(child(branch)) == set(child(old_loop)) == {W1["revision"]} and len(child(branch)) >= 1


def test_cmp11_depth_nine_is_refused_before_launch_excess_work_blocks_and_unknown_writes_propagate(st, monkeypatch):
    a = st.take_agent()["agent"]["revision"]
    chain = [st.freeze(st.draft("workflow", "W1", w_graph(a)))]
    for i in range(2, 9):
        chain.append(st.freeze(st.draft("workflow", f"W{i}", relay(chain[-1], a))))
    # W8 is eight levels deep (the root counts as 1): it runs
    rid = st.launch(chain[-1]["revision"], ints(st, remaining=11, width=2))
    assert st.outputs(rid) == {"left": 9, "taken": 2}
    assert max(i["depth"] for i in st.run(rid)["invocations"]) == 8
    v = refused_before_work(st, "W9", relay(chain[-1], a))
    [d] = [x for x in v["diagnostics"] if x["code"] == "depth_exceeded"]
    assert d["path"] == "nodes.A.workflow" and "makes the call depth 9, above the limit 8" in d["message"]

    # excess work: the root budget blocks the run and keeps its last verified state
    W = chain[0]
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    rid = st.launch(wf["revision"], ints(st, count=11, small=2), budget=5)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("blocked", "root_budget_exhausted")
    assert runs.usage(st.host, st.actor, rid)["budget"]["activations"] == {"limit": 5, "used": 5}
    lvs = st.outputs(rid)["lastVerifiedState"]
    assert set(lvs["data"]) >= {"count", "small"}

    # an unknown write in a child: the child and its caller block with effect_unknown, the write is not repeated
    P = st.freeze(st.draft("workflow", "Writes", single_call(st.freeze(st.draft("workflow", "Writer",
                                                                                 record_graph())))))
    real = hostmod.IsolatedSink.write

    async def crash_after_write(self, run_id, key, tool, body):
        await real(self, run_id, key, tool, body)
        raise Crash("the worker dies after the write, before the engine recorded it")

    async def ambiguous(self, key):
        raise AmbiguousEffect("the sink cannot tell whether the write happened")
    monkeypatch.setattr(hostmod.IsolatedSink, "write", crash_after_write)
    rid = st.launch(P["revision"], texts(st, subject="once"), drive=False)
    with pytest.raises(Crash):
        st.drive(rid)
    monkeypatch.setattr(hostmod.IsolatedSink, "write", real)
    monkeypatch.setattr(hostmod.IsolatedSink, "find", ambiguous)
    restart(st)
    st.drive(rid)
    r = st.run(rid)
    [kid] = [i for i in r["invocations"] if i["depth"] == 2]
    assert (r["status"], r["exitReason"]) == ("blocked", "effect_unknown")
    assert (kid["status"], kid["exitReason"]) == ("blocked", "effect_unknown")
    assert st.outputs(rid)["effectKey"].endswith(":Record#sink")
    restart(st)
    st.drive(rid)
    assert len(st.host.world.sink.records([rid, kid["run"]])) == 1 and st.run(rid)["status"] == "blocked"


# ---------------------------------------------------------------- transfer and the nested case (NATIVE/NEST, V14 C1)
def test_native_nest_an_authorized_round_trip_preserves_outcomes_and_bad_dependencies_are_refused_atomically(st):
    a = st.take_agent()["agent"]["revision"]
    W = st.freeze(st.draft("workflow", "W", w_graph(a)))
    E = st.freeze(st.draft("workflow", "Enclosing", enclosing_graph(W)))
    wf = st.freeze(st.draft("workflow", "Outer", loop_graph(call(E, ("completed", "partial")))))
    doc = st.r(compose.export_revision, st.actor, wf["revision"])
    # one document format: the revision is the root, its definition and every one it reaches up to the pinned revision
    assert doc["format"] == compose.FORMAT and doc["root"] == {"definition": wf["definition"], "revision": wf["revision"]}
    assert [(d["name"], [r["number"] for r in d["revisions"]]) for d in doc["definitions"]] == [
        ("Take skill", [1]), ("Take model", [1]), ("Take", [1]), ("W", [1]), ("Enclosing", [1]), ("Outer", [1])]
    before = counts(st)
    p = st.w(compose.preview_import, st.actor, {"project": st.project, "document": doc, "name": "Outer copy"})
    assert (p["valid"], p["diagnostics"]) == (True, []) and counts(st) == before  # a preview writes nothing
    assert [(x["site"], x["name"], x["number"]) for x in p["plan"]["dependencies"]] == [
        ("nodes.Loop/A.workflow", "Enclosing", 1), ("nodes.Loop/B.workflow", "Enclosing", 1)]
    got = st.w(compose.import_project, st.actor, {"project": st.project, "document": doc, "name": "Outer copy",
                                                   "requestId": "imp-1"})
    copy = st.freeze({"draft": got["draft"]})
    one, two = (st.launch(x["revision"], ints(st, count=11, small=2)) for x in (wf, copy))
    assert st.outputs(one) == st.outputs(two) == {"left": 0, "taken": 0}
    shape = lambda r: [(runs.author_path(i["callPath"]), i["status"], i["exitReason"])  # noqa: E731
                       for i in st.run(r)["invocations"]]
    assert shape(one) == shape(two)

    def refused(body, code, path, actor=None):
        before = counts(st)
        req = {"project": st.project, "requestId": st.key("imp"), **body}
        with pytest.raises(ApiError) as e:
            st.w(compose.import_project, actor or st.actor, req)
        assert (e.value.status, e.value.code) == (422, "import_invalid")
        assert (code, path) in [(x["code"], x["path"]) for x in e.value.details["diagnostics"]]
        assert counts(st) == before  # nothing of the import was written
        pv = st.w(compose.preview_import, actor or st.actor, req)  # the preview says the same and writes nothing
        assert (pv["valid"], pv["code"], pv["diagnostics"]) == (False, "import_invalid", e.value.details["diagnostics"])
        assert counts(st) == before
        return e.value.details["diagnostics"]

    def changed(fn):
        d = json.loads(json.dumps(doc))
        fn(d)
        d.pop("digest")
        return dict(d, digest=compose.digest_of(d))
    outer = lambda d: next(x for x in d["definitions"] if x["name"] == "Outer")["revisions"][0]["body"]  # noqa: E731
    # the document is signed: any change after export refuses it; an unsigned one is not imported into a project
    gone = changed(lambda d: outer(d)["nodes"]["Loop"]["nodes"]["A"]["workflow"].update(revision=7))
    refused({"document": dict(gone, digest=doc["digest"]), "name": "Gone"}, "digest_mismatch", "digest")
    refused({"document": {k: v for k, v in gone.items() if k != "digest"}, "name": "Gone"}, "digest_mismatch", "digest")
    # a missing pin: the re-signed document calls a revision this store does not have
    refused({"document": gone, "name": "Gone"}, "missing_pin", "nodes.Loop/A.workflow")
    # a pinned revision whose exported content was changed
    edited = changed(lambda d: next(x for x in d["definitions"] if x["name"] == "Enclosing")["revisions"][0][
        "body"]["nodes"]["Local"].update(maxIterations=2))
    refused({"document": edited, "name": "Edited"}, "dependency_changed", "nodes.Loop/A.workflow")
    refused({"document": doc, "name": "Outer"}, "name_taken", "name")
    # a cycle: imported as a new draft of W, the graph would call W through Enclosing (path and steps exact)
    ds = refused({"document": doc, "into": W["definition"]}, "call_cycle", "nodes.Loop/A.workflow")
    [cyc] = [x for x in ds if x["code"] == "call_cycle"]
    assert cyc["cycle"] == [
        {"definition": E["definition"], "name": "Enclosing", "revision": 1, "site": "nodes.Loop/A.workflow"},
        {"definition": W["definition"], "name": "W", "revision": 1, "site": "nodes.Local/W.workflow"}]
    # unauthorized: a principal who may edit the target project but not read the pinned revisions' project
    other = st.w(service.create_project, st.actor, "Other", "p-other")["project"]
    st.w(service.set_grant, st.actor, other, service.REVIEWER, "edit", True)
    st.w(service.set_grant, st.actor, st.project, service.REVIEWER, "read", False)
    ds = refused({"document": doc, "project": other}, "unauthorized_dependency", "nodes.Loop/A.workflow",
                 actor=service.REVIEWER)
    assert {(x["code"], x["path"]) for x in ds} == {("unauthorized_dependency", "nodes.Loop/A.workflow"),
                                                   ("unauthorized_dependency", "nodes.Loop/B.workflow")}
    # into another project the owner may read: pins never cross projects
    refused({"document": doc, "project": other, "name": "Outer"}, "foreign_dependency", "nodes.Loop/A.workflow")


def test_v14_c1_nested_reuse_b_left_three_then_zero_and_a_predecessor_reopens_with_its_shape(st):
    a = st.take_agent()["agent"]["revision"]
    W = st.freeze(st.draft("workflow", "W", w_graph(a)))
    layout = {"nodes": {"W": {"x": 40, "y": 80}, "Second": {"x": 200, "y": 80}}}
    d = st.draft("workflow", "Enclosing", enclosing_graph(W), layout=layout)
    E = st.freeze(d)
    assert st.r(service.get_revision, st.actor, E["revision"])["body"]["nodes"]["Local"]["maxIterations"] == 3
    wf = st.freeze(st.draft("workflow", "Outer", loop_graph(call(E, ("completed", "partial")))))
    rid = st.launch(wf["revision"], ints(st, count=11, small=2))
    r = st.run(rid)
    assert (r["status"], st.outputs(rid)) == ("completed", {"left": 0, "taken": 0})
    b_left = sorted((v["iteration"], v["value"]) for v in versions(st, rid) if v["data"] == "b_left")
    assert b_left == [(1, 3), (2, 0)]
    calls = [i for i in r["invocations"] if i["depth"] == 2]
    assert [runs.author_path(i["callPath"]) for i in calls] == ["Loop[1]/A", "Loop[1]/B", "Loop[2]/A", "Loop[2]/B"]
    assert {i["workflow"] for i in calls} == {E["revision"]}  # both outer sites reuse it
    for c in calls:
        local = [(e["kind"], e["round"]) for e in st.events(rid) if e["run"] == c["run"] and e["kind"] in ("enter", "exit")]
        assert local == [("enter", 1), ("exit", 2)] and (c["status"], c["exitReason"]) == ("completed", "done")
    # each selected inner result is the mapped output of exactly one outer Round and site
    mapped = {(v["iteration"], v["producer"]["node"]): v for v in versions(st, rid)
              if v["data"] in ("a_left", "b_left") and v["producer"].get("source") == "call"}
    assert sorted(mapped) == [(1, "Loop/A"), (1, "Loop/B"), (2, "Loop/A"), (2, "Loop/B")]
    for c in calls:
        rnd, site = runs.author_path(c["callPath"]).split("[")[1].split("]/")
        [sel] = [v for v in versions(st, rid, c["run"]) if (v["producer"] or {}).get("node") == "End"
                 and v["producer"].get("port") == "left"]
        out = mapped[(int(rnd), f"Loop/{site}")]
        assert (out["sha256"], out["producer"]["opId"]) == (sel["sha256"], f"{rid}:Loop:{rnd}:{site}")
    inner = [i for i in r["invocations"] if i["depth"] == 3]
    assert len(inner) == 8 and len({i["run"] for i in inner}) == 8
    assert sorted(runs.author_path(i["callPath"]) for i in inner) == sorted(
        f"Loop[{o}]/{s} → Local[{k}]/W" for o in (1, 2) for s in "AB" for k in (1, 2))
    # an exhausted local budget routes to partial
    E1 = st.edit(E["revision"], lambda b: b["nodes"]["Local"].update(maxIterations=1))
    wf1 = st.freeze(st.draft("workflow", "Outer one", loop_graph(call(E1, ("completed", "partial")), limit=1)))
    kids = [i for i in st.run(st.launch(wf1["revision"], ints(st, count=11, small=2)))["invocations"]
            if i["depth"] == 2]
    assert {(i["status"], i["exitReason"]) for i in kids} == {("partial", "budget_exhausted")}
    # reopening the predecessor revision reproduces its original shape
    old = st.draft_from(E["revision"])
    assert (old["body"], old["layout"]) == (enclosing_graph(W), layout)
    assert old["body"]["nodes"]["Local"]["maxIterations"] == 3


# ---------------------------------------------------------------- execution inputs (NATIVE/EXEC)
def test_native_exec_incompatible_units_unknown_pins_and_missing_sources_are_refused_with_a_location(st):
    a = st.take_agent()["agent"]["revision"]
    wf = st.freeze(st.draft("workflow", "Two", pair_graph(leaf(a), leaf(a))))
    # both inputs are frozen input versions before any work; a raw value or a missing input is refused
    ins = ints(st, count=11, small=2)
    body = {"project": st.project, "revision": wf["revision"], "mode": "normal", "inputs": ins, "requestId": "x-1"}
    for bad, where in (({**ins, "count": 11}, "inputs.count"), ({"count": ins["count"]}, "inputs.small")):
        before = counts(st)
        with pytest.raises(ApiError) as e:
            runs.launch(st.host, st.actor, dict(body, inputs=bad, requestId=st.key("bad")))
        assert (e.value.status, e.value.location) == (422, where) and counts(st) == before
    # one launch command replayed is one run, one operation per site
    rid = runs.launch(st.host, st.actor, body)["run"]
    st.drive(rid)
    assert runs.launch(st.host, st.actor, body)["run"] == rid
    st.drive(rid)
    assert st.r(lambda db: [tuple(r) for r in db.execute(
        "SELECT o.node, count(*) FROM dispatch_record d JOIN wf_operations o ON o.op_id=d.op_id WHERE d.run_id=? "
        "GROUP BY o.node ORDER BY o.node", (rid,))]) == [("A", 1), ("B", 1)]
    start = json.loads(transitions(st, rid, kind="start")[0].decision_json)
    assert set(start["inputs"]) == {"count", "small"}  # both committed as data versions at the start, before A
    assert transitions(st, rid, kind="start")[0].seq < transitions(st, rid, node="A", kind="node")[0].seq
    frozen = {k: st.r(service.input_version, st.actor, v)["value"] for k, v in ins.items()}
    assert {v["data"]: v["value"] for v in versions(st, rid) if v["data"] in ("count", "small")} == frozen
    before = counts(st)
    with pytest.raises(ApiError) as e:
        st.launch(wf["revision"], {"count": st.input("count", "Text", "eleven"), "small": st.input("small", "Integer", 2)})
    assert (e.value.status, e.value.location) == (422, "inputs.count")
    assert counts(st)["dispatch_record"] == before["dispatch_record"]
    # a value in milliseconds wired to a unitless Integer port: the units differ and nothing converts them
    st.component("type", "Millis", {"type": {"kind": "scalar", "base": "integer", "unit": "ms"}})
    g = pair_graph(leaf(a), leaf(a))
    g["data"]["count"]["type"] = "Millis"
    v = refused_before_work(st, "Units", g)
    assert [(c, p) for c, p, _ in diags(v)] == [("unit_mismatch", "nodes.A.in.remaining")]
    assert "the units differ and nothing converts them implicitly" in diags(v)[0][2]
    v = refused_before_work(st, "Unknown pin", pair_graph(leaf("rv_unknown"), leaf(a)))
    assert ("missing_pin", "nodes.A.handler") in [(c, p) for c, p, _ in diags(v)]
    g = pair_graph(leaf(a), leaf(a))
    del g["data"]["count"]["input"]
    v = refused_before_work(st, "No source", g)
    assert ("no_producer", "data.count") in [(c, p) for c, p, _ in diags(v)]
