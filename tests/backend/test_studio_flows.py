"""Agent Studio flows on the reused engine, authored from blank projects through the ordinary service (Unified Product
section 6; MS1 A03, A04, C01, C03, C04, D03, N03, T01). The harness alone knows the oracles."""
import asyncio
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import runs
from studio_support import (Studio, TAKE_IFACE, TAKE_SKILL, approval_graph, call, enclosing_graph, leaf, loop_graph,
                            s1_graph, w_graph)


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


def node_rounds(st, rid):
    return [(e["round"], e["node"]) for e in st.events(rid) if e["kind"] == "node" and e["run"] == rid]


# ---------------------------------------------------------------- 6A: flat root, rewire, reopen (A03, A04)
def test_a04_flat_counter_then_rewire_only_b_width(st):
    a = st.take_agent()
    w1 = st.freeze(st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"])))
    ins = counter_inputs(st, large=4)
    first = st.launch(w1["revision"], ins)
    assert st.run(first)["status"] == "completed"
    assert pair(st, first) == (7, 2)
    # A.taken is inspectable although nothing consumes it
    a_taken = [d for d in runs.data(st.host, st.actor, first)["versions"] if d["data"] == "a_taken"]
    assert [d["sha256"] is not None for d in a_taken] == [True]

    def rewire(body):
        body["nodes"]["B"]["in"]["width"] = "large"
    w2 = st.edit(w1["revision"], rewire)
    assert w2["number"] == 2 and w2["definition"] == w1["definition"]
    second = st.launch(w2["revision"], ins)
    assert pair(st, second) == (5, 4)
    # the original execution still reads (7, 2) with its original binding
    assert pair(st, first) == (7, 2)
    assert st.run(first)["revision"] == w1["revision"]
    # an editable draft from the original revision keeps B.width on small; the implementations stay the same
    d = st.draft_from(w1["revision"])
    assert d["body"]["nodes"]["B"]["in"]["width"] == "small"
    assert st.run(first)["release"] != st.run(second)["release"]
    # the provider, its implementation and the Agent, Skill and model pins are the same in both releases
    def closure(rid):
        rel = st.run(rid)["release"]
        return json.loads(st.r(lambda db: db.execute("SELECT closure FROM release_build WHERE release=?",
                                                     (rel,)).fetchone()[0]))
    c1, c2 = closure(first), closure(second)
    assert all(c1[k] == c2[k] and c1[k] for k in ("agents", "skills", "models", "caps"))
    assert c1["workflows"] != c2["workflows"]


def test_a03_one_launch_per_request_id_and_frozen_inputs(st):
    a = st.take_agent()
    w = st.freeze(st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"])))
    ins = counter_inputs(st, large=4)
    body = {"project": st.project, "revision": w["revision"], "inputs": ins, "requestId": "launch-1"}
    one = runs.launch(st.host, st.actor, body)
    again = runs.launch(st.host, st.actor, body)
    assert one["run"] == again["run"]
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, st.actor, dict(body, inputs={**ins, "small": ins["large"]}))
    assert e.value.status == 409
    # a run input is a frozen input version, never a raw value
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, st.actor, dict(body, requestId="launch-2", inputs={**ins, "count": 11}))
    assert e.value.status == 422 and e.value.location == "inputs.count"
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, st.actor, dict(body, requestId="launch-3", inputs={"count": ins["count"], "large": ins["large"]}))
    assert e.value.location == "inputs.small"


# ---------------------------------------------------------------- 6B: repetition, debug, retry (C03, D03)
def test_c03_loop_rounds_and_budget_partial(st):
    a = st.take_agent()
    w4 = st.freeze(st.draft("workflow", "Loop", loop_graph(leaf(a["agent"]["revision"]), limit=4)))
    rid = st.launch(w4["revision"], counter_inputs(st))
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("completed", "empty")
    assert pair(st, rid) == (0, 1)
    seen = {}
    for d in runs.data(st.host, st.actor, rid)["versions"]:
        if d["data"] in ("rem", "a_left", "b_left", "b_taken"):
            seen[(d["iteration"], d["data"])] = d
    assert len({it for it, _ in seen}) == 3
    w2 = st.edit(w4["revision"], lambda b: b["nodes"]["Loop"].update(maxIterations=2))
    rid2 = st.launch(w2["revision"], counter_inputs(st))
    r2 = st.run(rid2)
    assert (r2["status"], r2["exitReason"]) == ("partial", "budget_exhausted")
    assert pair(st, rid2) == (3, 2)
    assert max(it for it, _ in node_rounds(st, rid2)) == 2


def round_values(st, rid):
    """{round: (slot at entry, A.left, B.left, B.taken)} from the committed data versions."""
    vals = {}
    view = runs.data(st.host, st.actor, rid)["versions"]
    for round_ in sorted({d["iteration"] for d in view if d["iteration"]}):
        got = {d["data"]: d for d in view if d["iteration"] == round_}
        vals[round_] = tuple(got[k]["id"] for k in ("rem", "a_left", "b_left", "b_taken"))
    return vals


def workflow_w(st):
    a = st.take_agent()
    return a, st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))


def test_d03_breakpoint_at_one_call_site_and_failed_assertion(st):
    _, W = workflow_w(st)
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A", "workflow": W["revision"]},
        {"id": "keep", "kind": "assert", "site": "A", "call": "Loop[2]/A", "expr": "left >= 6"}]})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=plan["plan"])
    r = st.run(rid)
    gate = r["gate"]
    assert r["status"] == "waiting" and gate["rule"] == "stop" and gate["phase"] == "before"
    held = st.host.engine.load(gate["run"])
    assert runs.author_path(held.call_path) == "Loop[2]/A"
    assert runs._node_inputs(st.host, held) == {"remaining": 7, "width": 2}
    # a stale command (another gate id) changes nothing
    with pytest.raises(ApiError) as e:
        asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": "gt_other"}))
    assert e.value.status == 409
    res = asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": gate["gate"]}))
    assert res["status"] == "completed" and res["gate"] is None
    assert pair(st, rid) == (0, 1)
    v = runs.verdicts(st.host, st.actor, rid)
    assert [(x["rule"], x["verdict"], x["operands"]["left"]) for x in v] == [("keep", "fail", 5)]
    assert v[0]["run"] == gate["run"]
    # B never triggers A's rule: exactly one gate was held in the whole run tree
    gates = st.r(lambda db: db.execute("SELECT count(*) FROM gate").fetchone()[0])
    assert gates == 1


def test_d03_step_holds_again_before_the_next_activation(st):
    _, W = workflow_w(st)
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A"}]})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug", plan=plan["plan"])
    g = st.run(rid)["gate"]
    res = asyncio.run(runs.command(st.host, st.actor, rid, {"command": "step", "gate": g["gate"]}))
    nxt = res["gate"]
    assert nxt["phase"] == "step" and nxt["run"] == g["run"] and nxt["site"] == "Pass"
    res = asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": nxt["gate"]}))
    assert res["status"] == "completed" and pair(st, rid) == (0, 1)


def test_d03_a_normal_run_ignores_debug_rules(st):
    _, W = workflow_w(st)
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "stop", "kind": "break", "site": "A"}]})
    rid = st.launch(wf["revision"], counter_inputs(st))
    assert st.run(rid)["status"] == "completed" and st.run(rid)["gate"] is None


def test_d03_one_transient_fault_retries_the_same_operation(st):
    _, W = workflow_w(st)
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    st.host.faults.append({"site": "A", "call": "Loop[2]/A", "transient": 1})
    rid = st.launch(wf["revision"], counter_inputs(st), mode="debug")
    assert st.run(rid)["status"] == "completed" and pair(st, rid) == (0, 1)
    atts = runs.usage(st.host, st.actor, rid)["attempts"]
    failed = [a for a in atts if a["state"] == "transient"]
    assert len(failed) == 1
    same = [a for a in atts if a["op"] == failed[0]["op"]]
    assert [(a["attemptNo"], a["state"]) for a in same] == [(1, "transient"), (2, "succeeded")]
    # both attempts of the one operation were handed the same frozen inputs
    digests = st.r(lambda db: [r[0] for r in db.execute(
        "SELECT inputs_digest FROM dispatch_record WHERE op_id=? ORDER BY attempt_no", (failed[0]["op"],))])
    assert len(digests) == 2 and digests[0] == digests[1]
    assert len({a["op"] for a in atts}) == 6  # three outer Rounds, two sites, one call each
    retry = [e for e in st.events(rid) if e["kind"] == "retry"]
    assert len(retry) == 1 and retry[0]["op"] == failed[0]["op"]
    rounds = {e["round"] for e in st.events(rid) if e["run"] == rid and e["kind"] == "node"}
    assert rounds == {1, 2, 3}


def test_d03_a_permanent_failure_is_never_retried(st):
    b = st.agent("Bad", TAKE_IFACE, TAKE_SKILL, settings={"permanentFailure": True})
    w = st.freeze(st.draft("workflow", "S1", s1_graph(b["agent"]["revision"])))
    rid = st.launch(w["revision"], counter_inputs(st, large=4))
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "provider_failed")
    atts = runs.usage(st.host, st.actor, rid)["attempts"]
    assert [(a["attemptNo"], a["state"]) for a in atts] == [(1, "permanent")]


def test_d03_a_precondition_failure_is_terminal(st):
    a = st.take_agent()
    w = st.freeze(st.draft("workflow", "S1", s1_graph(a["agent"]["revision"])))
    rid = st.launch(w["revision"], counter_inputs(st, small=0, large=4))
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "precondition_failed")
    assert [a["state"] for a in runs.usage(st.host, st.actor, rid)["attempts"]] == ["invalid"]


# ---------------------------------------------------------------- 6C: nested calls (C01, C04)
def test_c04_nested_local_loops_start_at_round_one(st):
    _, W = workflow_w(st)
    E = st.freeze(st.draft("workflow", "Enclosing", enclosing_graph(W)))
    wf = st.freeze(st.draft("workflow", "Outer", loop_graph(call(E, ("completed", "partial")))))
    rid = st.launch(wf["revision"], counter_inputs(st))
    r = st.run(rid)
    assert r["status"] == "completed"
    calls = [i for i in r["invocations"] if i["depth"] == 2]
    assert [runs.author_path(i["callPath"]) for i in calls] == ["Loop[1]/A", "Loop[1]/B", "Loop[2]/A", "Loop[2]/B"]
    for c in calls:
        local = [e for e in st.events(rid) if e["run"] == c["run"] and e["kind"] in ("enter", "exit")]
        assert [(e["kind"], e["round"]) for e in local] == [("enter", 1), ("exit", 2)]
        assert c["status"] == "completed" and c["exitReason"] == "done"
    b_left = sorted((d["iteration"], json.loads(json.dumps(d))["id"]) for d in runs.data(st.host, st.actor, rid)["versions"]
                    if d["data"] == "b_left")
    assert len(b_left) == 2
    values = {d["iteration"]: d for d in runs.data(st.host, st.actor, rid)["versions"] if d["data"] == "b_left"}
    assert set(values) == {1, 2}
    # every selected inner result belongs to exactly one caller and one parent Round
    inner = [i for i in r["invocations"] if i["depth"] == 3]
    assert len(inner) == 8 and len({i["run"] for i in inner}) == 8
    assert all(i["callPath"].count(" → ") == 1 for i in inner)


def test_c04_an_exhausted_local_budget_returns_partial(st):
    _, W = workflow_w(st)
    E = st.freeze(st.draft("workflow", "Enclosing", enclosing_graph(W, limit=1)))
    wf = st.freeze(st.draft("workflow", "Outer", loop_graph(call(E, ("completed", "partial")), limit=1)))
    rid = st.launch(wf["revision"], counter_inputs(st))
    r = st.run(rid)
    kids = [i for i in r["invocations"] if i["depth"] == 2]
    assert {(i["status"], i["exitReason"]) for i in kids} == {("partial", "budget_exhausted")}


def test_c01_a_cycle_and_a_missing_child_are_refused(st):
    _, W = workflow_w(st)
    d = st.draft("workflow", "Caller", loop_graph(call({"definition": "wo_missing", "number": 1})))
    v = st.validate(d)
    assert not v["valid"] and any(x["code"] == "missing_pin" for x in v["diagnostics"])
    # A calls B, then B is edited to call A: the new revision of B is refused (A to B to A)
    B = st.freeze(st.draft("workflow", "B", w_graph(st.take_agent("Take2")["agent"]["revision"])))
    A = st.freeze(st.draft("workflow", "A", loop_graph(call(B))))
    cyc = st.draft_from(B["revision"])
    st.save(cyc, loop_graph(call(A)))
    v = st.validate(cyc)
    assert not v["valid"]
    cycle = [x for x in v["diagnostics"] if x["code"] == "call_cycle"]
    assert len(cycle) == 1 and "B would call itself" in cycle[0]["message"]
    with pytest.raises(ApiError):
        st.freeze(cyc)
    # diagnostics name the child by its definition and revision, never by a realised id
    assert not any("s-" in x["message"] for x in v["diagnostics"])


# ---------------------------------------------------------------- Fork, Join, Wait (C03, C04, N03)
def approval_run(st, subject):
    a = st.take_agent() if not hasattr(st, "_take") else st._take
    st._take = a
    wf = st.freeze(st.draft("workflow", f"Review {subject}", approval_graph(a["agent"]["revision"])))
    ins = {**counter_inputs(st), "subject": st.input("subject", "Text", subject)}
    return st.launch(wf["revision"], ins)


def test_c04_the_other_arm_completes_and_join_waits_for_the_approval(st):
    rid = approval_run(st, "ship it")
    r = st.run(rid)
    assert r["status"] == "waiting" and [w["node"] for w in r["waits"]] == ["Approve"]
    kinds = [(e["kind"], e["node"]) for e in st.events(rid)]
    assert ("node", "A") in kinds and ("node", "Join") not in kinds
    w = r["waits"][0]
    assert w["grant"] == "approve" and w["reply"] == "Boolean"
    res = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-1"}))
    assert res["state"] == "won" and res["status"] == "completed"
    assert pair(st, rid) == (9, 2)
    assert len(st.host.world.sink.records([rid])) == 1
    # the same request replays; another approval of a closed wait has no effect
    again = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-1"}))
    assert again["replayed"]
    with pytest.raises(ApiError) as e:
        asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": True, "requestId": "ok-2"}))
    assert e.value.status == 409
    # a duplicate event delivered straight to the engine resumes nothing
    dup = asyncio.run(st.host.engine.deliver_event(runs.REPLY_EVENT, {"waitKey": "ship it", "value": True,
                                                                      "replyId": "other", "actor": st.actor},
                                                   f"fixture:{rid}"))
    assert not dup.get("resumed")
    assert len([e for e in st.events(rid) if e["node"] == "Join"]) == 1
    assert len(st.host.world.sink.records([rid])) == 1


def test_c04_a_refusal_follows_its_route_and_performs_no_protected_action(st):
    rid = approval_run(st, "hold it")
    w = st.run(rid)["waits"][0]
    res = asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": False, "requestId": "no-1"}))
    assert res["status"] == "completed"
    assert ("resume", "Approve", "refused") in [(e["kind"], e["node"], e["outcome"]) for e in st.events(rid)]
    assert "Record" not in [e["node"] for e in st.events(rid)]
    assert st.host.world.sink.records([rid]) == []


def test_c04_a_reply_of_the_wrong_type_is_rejected_without_effect(st):
    rid = approval_run(st, "typed")
    w = st.run(rid)["waits"][0]
    with pytest.raises(ApiError) as e:
        asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": "yes", "requestId": "t-1"}))
    assert e.value.status == 422
    assert st.run(rid)["status"] == "waiting"


def test_c04_the_reviewer_may_approve_and_an_answer_survives_restart(st):
    rid = approval_run(st, "after restart")
    st.restart()
    w = st.run(rid)["waits"][0]
    res = asyncio.run(runs.reply(st.host, "local-reviewer", rid, {"wait": w["wait"], "value": True,
                                                                   "requestId": "rv-1"}))
    assert res["status"] == "completed"


# ---------------------------------------------------------------- events, recovery
def test_events_page_by_one_without_partial_commits(st):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(leaf(a["agent"]["revision"]))))
    rid = st.launch(wf["revision"], counter_inputs(st))
    full = runs.events(st.host, st.actor, rid)
    paged, cur = [], 0
    while True:
        page = runs.events(st.host, st.actor, rid, after=cur, limit=1)
        if not page:
            break
        paged += page
        cur = page[-1]["cursor"]
    assert paged == full


def test_recovery_an_interrupted_launch_starts_once(st):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "S1", s1_graph(a["agent"]["revision"])))
    ins = counter_inputs(st, large=4)
    body = {"project": st.project, "revision": wf["revision"], "inputs": ins, "requestId": "crash-1"}
    original = runs.start_reserved
    runs.start_reserved = lambda host, rid: None  # the process dies after the launch reservation committed
    try:
        rid = runs.launch(st.host, st.actor, body)["run"]
    finally:
        runs.start_reserved = original
    assert st.run(rid)["status"] == "launching"
    host = st.restart()
    assert runs.recover(host) == [rid]
    st.drive(rid)
    assert pair(st, rid) == (7, 2)
    assert runs.launch(host, st.actor, body)["run"] == rid
    assert runs.recover(host) == []


def test_recovery_a_restart_mid_loop_continues_from_the_checkpoint(st):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(leaf(a["agent"]["revision"]))))
    rid = st.launch(wf["revision"], counter_inputs(st), drive=False)
    asyncio.run(st.host.engine.drive(rid, max_steps=5))
    assert st.run(rid)["status"] == "running"
    host = st.restart()
    asyncio.run(host.engine.recover())
    assert st.run(rid)["status"] == "completed" and pair(st, rid) == (0, 1)
    nodes = node_rounds(st, rid)
    assert len(nodes) == len(set(nodes))  # no node of any Round ran twice


# ---------------------------------------------------------------- usage (T01)
def test_t01_absent_usage_is_not_zero_and_reports_are_counted_once(st):
    a = st.take_agent()
    w = st.freeze(st.draft("workflow", "S1", s1_graph(a["agent"]["revision"])))
    rid = st.launch(w["revision"], counter_inputs(st, large=4))
    u = runs.usage(st.host, st.actor, rid)
    assert u["metrics"]["input_tokens"]["complete"] and u["metrics"]["input_tokens"]["coverage"] == "2/2"
    assert u["metrics"]["output_tokens"]["total"] > 0
    assert all(x["state"] == "succeeded" for x in u["attempts"])


def test_t01_usage_modes(st, monkeypatch):
    from backend.app.studio import host as hostmod
    a = st.take_agent()
    w = st.freeze(st.draft("workflow", "S1", s1_graph(a["agent"]["revision"])))
    ins = counter_inputs(st, large=4)
    base = runs.usage(st.host, st.actor, st.launch(w["revision"], ins))["metrics"]
    orig = hostmod.shape_usage
    for mode in ("absent", "partial", "cumulative"):
        monkeypatch.setattr(hostmod, "shape_usage", lambda obs, _m, mode=mode: orig(obs, mode))
        u = runs.usage(st.host, st.actor, st.launch(w["revision"], ins))["metrics"]
        if mode == "absent":
            assert u["input_tokens"]["total"] is None and u["input_tokens"]["absent"] == 2
            assert not u["input_tokens"]["complete"]
        elif mode == "partial":
            assert u["input_tokens"] == base["input_tokens"]
            assert u["output_tokens"]["total"] is None and u["output_tokens"]["coverage"] == "0/2"
        else:
            assert u == base  # two cumulative reports of one attempt count once


# ---------------------------------------------------------------- generality
def test_a_new_combination_of_registered_operations_runs_without_code_change(st):
    graph = {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Sum", "returns": ["completed"],
        "data": {"x": {"type": "Integer", "input": "x"}, "y": {"type": "Integer", "input": "y"},
                 "s": {"type": "Integer"}, "m": {"type": "Integer"}, "r": {"type": "Integer"}},
        "nodes": {
            "Sum": {"kind": "task", "handler": "core.add@1", "in": {"left": "x", "right": "y"}, "out": {"value": "s"},
                    "next": {"done": {"node": "Max"}}},
            "Max": {"kind": "task", "handler": "core.max@1", "in": {"left": "s", "right": "y"}, "out": {"value": "m"},
                    "next": {"done": {"node": "End"}}},
            "End": {"kind": "end", "handler": "core.value-end@1", "in": {"value": "m"}, "out": {"value": "r"}}}}
    wf = st.freeze(st.draft("workflow", "Combination", graph))
    rid = st.launch(wf["revision"], {"x": st.input("x", "Integer", -9), "y": st.input("y", "Integer", 4)})
    assert st.outputs(rid) == {"value": 4}


# ---------------------------------------------------------------- Rounds and historical branch (H01)
def loop_run(st, count=11):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(leaf(a["agent"]["revision"]))))
    return st.launch(wf["revision"], counter_inputs(st, count=count))


def test_h01_a_round_is_read_as_it_was_committed(st):
    rid = loop_run(st)
    v = runs.round_view(st.host, st.actor, rid, 2)
    assert v["iterations"] == [1, 2, 3] and v["round"]["complete"]
    a = v["nodes"]["Loop/A"]
    assert a["state"] == "ran" and a["inputs"]["remaining"]["value"] == 7
    assert a["inputs"]["remaining"]["producer"]["source"] == "slot"
    with pytest.raises(ApiError) as e:
        runs.round_view(st.host, st.actor, rid, 9)
    assert e.value.status == 404


def test_h01_fork_a_recorded_round_with_an_override(st):
    rid = loop_run(st)
    before = (runs.events(st.host, st.actor, rid), runs.data(st.host, st.actor, rid)["versions"])
    bounds = runs.boundaries(st.host, st.actor, rid)
    assert [b["round"] for b in bounds] == [1, 2, 3]
    with pytest.raises(ApiError) as e:
        runs.fork_preview(st.host, st.actor, rid, {"round": 2, "overrides": {"remaining": "three"}})
    assert e.value.status == 422
    with pytest.raises(ApiError):
        runs.fork_preview(st.host, st.actor, rid, {"round": 2, "overrides": {"nothing": 1}})
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 2, "overrides": {"remaining": 3}})
    assert p["slots"] == {"remaining": 7} and p["reused"]["rounds"] == [1]
    res = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "fork-1"})
    child = res["run"]
    assert runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "fork-1"})["run"] == child
    with pytest.raises(ApiError) as e:
        runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "fork-2"})
    assert e.value.status == 409
    st.drive(child)
    assert st.run(child)["status"] == "completed" and pair(st, child) == (0, 1)
    # no new work before the boundary: the branch starts at Round 2 with the overridden slot
    assert {r for r, _ in node_rounds(st, child)} == {2}
    assert len(runs.usage(st.host, st.actor, child)["attempts"]) == 2
    first_a = runs.round_view(st.host, st.actor, child, 2)["nodes"]["Loop/A"]["inputs"]["remaining"]
    assert first_a["value"] == 3
    # the parent is unchanged
    assert (runs.events(st.host, st.actor, rid), runs.data(st.host, st.actor, rid)["versions"]) == before
    unchanged = runs.fork_preview(st.host, st.actor, rid, {"round": 3})
    again = runs.fork_launch(st.host, st.actor, rid, {"token": unchanged["token"], "requestId": "fork-3"})
    st.drive(again["run"])
    assert pair(st, again["run"]) == (0, 1)


# ---------------------------------------------------------------- shared child (C01)
def test_c01_two_callers_share_one_definition_with_distinct_invocations(st):
    _, W = workflow_w(st)
    wf = st.freeze(st.draft("workflow", "Loop", loop_graph(call(W))))
    rid = st.launch(wf["revision"], counter_inputs(st))
    calls = [i for i in st.run(rid)["invocations"] if i["depth"] == 2]
    assert len(calls) == 6 and len({i["run"] for i in calls}) == 6
    assert len({i["workflow"] for i in calls}) == 1 and calls[0]["workflow"] == W["revision"]
    inputs = [runs.data(st.host, st.actor, rid, i["run"])["versions"] for i in calls[:2]]
    shas = [{d["data"]: d["sha256"] for d in v if d["source"] == "input"} for v in inputs]
    assert shas[0] != shas[1]
