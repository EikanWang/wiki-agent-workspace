"""Debugger checks and historical forks of the performance pack's nested Round fixtures (V13 BRK-02, DBG-10, DBG-11,
DBG-17, DBG-26, DAT-05, CMP-02 and the U01 clarification fork), each on real execution in its own diagnostic store.
The fixtures and the scripted observations are the ones of `test_studio_perf_rounds`."""
import asyncio
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import access, forks, observations, release, runs, service

from studio_support import TAKE_SKILL, Studio, agent_node
from test_studio_perf_rounds import (ASSERT_70, CHECK_FAULT, SEVEN, Diag, calls_of, counts, end, measure_reads, own_rounds,
                                     parent_graph, steps)
from test_studio_perf_recovery import Clock


def gates(st, rid):
    ids = [r.id for r in runs._tree(st.host, rid)]
    return st.r(lambda db: [dict(r) for r in db.execute(
        f"SELECT run_id, rule_id, site, phase, round, state FROM gate WHERE run_id IN ({','.join('?' * len(ids))}) "
        "ORDER BY created_seq", ids)])


def at_r65(rule_id, expr, **kw):
    return dict(ASSERT_70, id=rule_id, expr=expr, **kw)


@pytest.fixture
def diag():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    d.st.host.clock = Clock()
    yield d
    d.st.close()


# ---------------------------------------------------------------- BRK-02: a required after-commit threshold
def test_a_required_70_check_holds_after_the_accepted_76_and_completion_keeps_the_failure(diag):
    d, st = diag, diag.st
    rid = d.launch(130, rules=[at_r65("check1", "verified <= 70", pause=True)])
    g = st.run(rid)["gate"]
    r6 = next(c[1] for c in calls_of(st, rid) if c[0] == 6)
    assert (g["run"], g["rule"], g["site"], g["phase"], g["round"]) == (r6, "check1", "Build/Check", "after", 5)
    assert st.run(rid)["status"] == "waiting"  # on the held R6 call
    # the 5 % acceptance and the failed 70 us check are separate: the step accepted 76, the check failed on it
    assert steps(st, rid, r6, "Check")[-1][3] == "accepted 76 against 80: 5 % gain, minimum 3 %"
    local = {(v["data"], v["iteration"]): v["value"] for v in runs.data(st.host, st.actor, rid, r6)["versions"]}
    assert (local[("c_verified", 5)], local[("ok", 5)]) == (76, True)
    v = runs.verdicts(st.host, st.actor, rid)
    assert [(x["rule"], x["verdict"], x["operands"]) for x in v] == [
        ("check1", "fail", {"verified": 76, "saved": 4, "accepted": True})]
    # the successor is held: no route of local Round 5, no return to the caller, no R7
    assert not [e for e in st.events(rid) if e["run"] == r6 and e["node"] == "Accepted" and e["round"] == 5]
    mine = [(e["kind"], e["round"]) for e in st.events(rid) if e["run"] == rid]
    assert mine[-1] == ("call", 6) and ("return", 6) not in mine and ("repeat", 7) not in mine
    out = asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": g["gate"]}))
    assert out["gate"] is None and end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert [(x["rule"], x["verdict"]) for x in runs.verdicts(st.host, st.actor, rid)] == [("check1", "fail")]
    s = runs.check_summary(st.host, st.actor, rid)
    assert (s["verdict"], s["required"], s["firstFailure"]["rule"]) == ("fail", {"pass": 0, "fail": 1, "unknown": 0},
                                                                        "check1")
    # the route stayed the business route: R6 accepted 76, R7 verified 69
    assert [t for _r, _n, _o, t in steps(st, rid, r6, "Check")][-1].startswith("accepted 76")


def test_missing_evidence_is_unknown_and_never_passes_and_a_warning_alone_never_blocks(diag):
    d, st = diag, diag.st
    evidence = at_r65("evidence", "approved == true")  # the step commits no `approved`: the evidence is missing
    warn = at_r65("warn", "saved >= 10", severity="warning", pause=True)
    rid = d.launch(130, rules=[evidence, warn])
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert gates(st, rid) == []
    assert sorted((x["rule"], x["verdict"]) for x in runs.verdicts(st.host, st.actor, rid)) == [
        ("evidence", "unknown"), ("warn", "fail")]
    s = runs.check_summary(st.host, st.actor, rid)
    assert s["verdict"] == "unknown" and [u["rule"] for u in s["unknown"]] == ["evidence"]
    assert [w["rule"] for w in s["warnings"]] == ["warn"] and s["firstFailure"] is None
    # the warning alone: it fails, holds nothing and the run's check verdict passes
    only = d.launch(130, rules=[warn])
    assert end(st, only)[0] == "completed" and gates(st, only) == []
    s = runs.check_summary(st.host, st.actor, only)
    assert (s["verdict"], [w["verdict"] for w in s["warnings"]]) == ("pass", ["fail"])
    # a required pausing check whose evidence is missing holds like a failure
    held = d.launch(130, rules=[dict(evidence, pause=True)])
    assert st.run(held)["gate"]["rule"] == "evidence"
    with pytest.raises(Exception):
        runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [dict(warn, severity="fatal")]})


# ---------------------------------------------------------------- one Agent at two call sites of a Loop
STEP_TWO = TAKE_SKILL.replace("name: take-width", "name: take-more").replace(
    "min(remaining, width)", "min(remaining, width + 1)")


def pair_graph(agent_rev, limit=3):
    """A Loop whose Round calls the same Agent revision at two sites (First, then Second on First's rest)."""
    i = {"type": "Integer"}
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Steps", "returns": ["completed"],
        "data": {"remaining": {"type": "Integer", "input": "remaining"}, "width": {"type": "Integer", "input": "width"},
                 "r_left": i, "r_taken": i, "why": {"type": "ExitReason"}, "left": i, "taken": i},
        "nodes": {
            "Steps": {
                "kind": "loop", "entry": "First", "maxIterations": limit, "iteration": "step",
                "slots": {"rest": {"initial": "remaining", "current": "rest", "feedback": {"First": "l2"}}},
                "data": {"step": {"type": "Iteration"}, "rest": i, "l1": i, "t1": i, "l2": i, "t2": i},
                "nodes": {
                    "First": agent_node(agent_rev, {"remaining": "rest", "width": "width"},
                                        {"left": "l1", "taken": "t1"}, {"done": {"node": "Second"}}),
                    "Second": agent_node(agent_rev, {"remaining": "l1", "width": "width"},
                                         {"left": "l2", "taken": "t2"}, {"done": {"repeat": "First"}})},
                "publish": {"budget_exhausted": {"left": "l2", "taken": "t2"}},
                "out": {"left": "r_left", "taken": "r_taken", "reason": "why"},
                "next": {"budget_exhausted": "End"}},
            "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "r_left", "taken": "r_taken"},
                    "out": {"left": "left", "taken": "taken"}}}}


class Pair:
    def __init__(self):
        self.st = st = Studio()
        st.new_project("Blank")
        self.a1 = st.take_agent("Step")
        self.wf = st.freeze(st.draft("workflow", "Pair", pair_graph(self.a1["agent"]["revision"])))
        # a new compatible revision of the same Agent: one changed Skill, a model that declares its version
        self.two = sk = st.skill("Step skill two", STEP_TWO)
        mo = st.component("model", "Step model two", {"provider": "provider.expr@1", "settings": {},
                                                      "version": "2026-11"})
        self.a2 = st.edit(self.a1["agent"]["revision"], lambda b: b.update(skill=sk["revision"], model=mo["revision"]))
        self.rid = st.launch(self.wf["revision"], {"remaining": st.input("remaining", "Integer", 20),
                                                   "width": st.input("width", "Integer", 2)})


@pytest.fixture
def pair():
    p = Pair()
    yield p
    p.st.close()


def invocations(st, rid):
    """(step, node, Skill reference, inputs digest) of every Agent invocation of one run, in order."""
    from backend.app.models import WfInvocation
    with st.host.db.read() as s:
        return [(i.iteration, i.node.rsplit("/", 1)[-1], i.skill_ref, i.input_sha256) for i in
                s.query(WfInvocation).filter(WfInvocation.run_id == rid).order_by(WfInvocation.created_at)]


def dispatches(st, rid):
    return st.r(lambda db: [tuple(r) for r in db.execute(
        "SELECT op_id, attempt_no, call_no, state, inputs_digest FROM dispatch_record WHERE run_id=? ORDER BY recorded_seq",
        (rid,))])


def heads(st):
    return st.r(lambda db: {r[0]: r[1] for r in db.execute(
        "SELECT d.name, max(r.number) FROM definition d JOIN revision r USING(def_id) WHERE d.archived=0 GROUP BY d.def_id")})


# ---------------------------------------------------------------- DBG-10 / DBG-11: one site moves, the sibling re-runs
def test_a_fork_moves_one_call_site_to_a_compatible_revision_from_the_boundary_and_the_other_site_runs_anew(pair):
    st, rid = pair.st, pair.rid
    assert end(st, rid) == ("completed", "budget_exhausted", {"left": 8, "taken": 2})
    site = "nodes.Steps/Second.handler"
    before, parent_calls, parent_heads = counts(st), invocations(st, rid), heads(st)
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 2, "sites": {site: pair.a2["revision"]}})
    assert p["available"] and p["rebind"]["site"] == site
    assert (p["rebind"]["from"]["revision"], p["rebind"]["to"]["revision"]) == (pair.a1["agent"]["revision"],
                                                                              pair.a2["revision"])
    res = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-10"})
    child = res["run"]
    st.drive(child)
    # from the boundary only: R1 is inherited, R2 and R3 run; First keeps taking 2, Second now takes 3
    assert own_rounds(st, child) == [2, 3]
    assert end(st, child) == ("completed", "budget_exhausted", {"left": 6, "taken": 3})
    mine = invocations(st, child)
    one, two = pair.a1["skill"]["revision"], pair.two["revision"]
    assert [(n, node, s) for n, node, s, _d in mine] == [
        (2, "First", f"skill.{one}"), (2, "Second", f"skill.{two}"), (3, "First", f"skill.{one}"),
        (3, "Second", f"skill.{two}")]
    assert {s for _n, _x, s, _d in parent_calls} == {f"skill.{one}"}
    # only that site's pin changed; the new root is a revision of its own, so no head of the project moved
    meta = st.r(lambda db: db.execute("SELECT root_rev FROM run_meta WHERE run_id=?", (child,)).fetchone()[0])
    pins = st.r(lambda db: (dict(release._pins(db, pair.wf["revision"])), dict(release._pins(db, meta))))
    assert meta != pair.wf["revision"]
    assert {k for k in set(pins[0]) | set(pins[1]) if pins[0].get(k) != pins[1].get(k)} == {site}
    assert pins[1][site] == pair.a2["revision"] and pins[1]["nodes.Steps/First.handler"] == pair.a1["agent"]["revision"]
    assert heads(st) == parent_heads
    # DBG-11: the sibling First at R2 has the parent's exact inputs and is still dispatched by the branch
    sib = [d for n, node, _s, d in parent_calls if (n, node) == (2, "First")]
    assert [d for n, node, _s, d in mine if (n, node) == (2, "First")] == sib
    ours = dispatches(st, child)
    assert len(ours) == 4 and {(a, c, x) for _o, a, c, x, _d in ours} == {(1, 1, "succeeded")}
    assert all(o.startswith(child) for o, *_x in ours)
    theirs = {d for _o, _a, _c, _x, d in dispatches(st, rid)}
    assert ours[0][4] in theirs  # identical inputs: dispatched again, never read back from the parent
    # the dispatch and usage audit of the branch: one fresh provider attempt per call, each with its own usage
    # report, and no cache read anywhere (no cached-input metric, no attempt of the parent consulted)
    use = st.r(lambda db: [tuple(r) for r in db.execute(
        "SELECT u.metric, u.value, d.run_id FROM usage_observation u JOIN dispatch_record d USING(attempt_id) "
        "WHERE u.run_id=?", (child,))])
    assert {m for m, _v, _r in use} == {"input_tokens", "output_tokens"} and {r for *_x, r in use} == {child}
    assert len(use) == 2 * len(ours)
    assert st.r(lambda db: db.execute("SELECT count(*) FROM usage_observation WHERE metric='cached_input_tokens'")
                .fetchone()[0]) == 0
    vs = runs.data(st.host, st.actor, child)["versions"]
    assert all(v["producer"]["source"] != "fork" for v in vs if v["iteration"] >= 2 and v["data"] in ("l1", "t1"))
    # the parent is unchanged
    assert invocations(st, rid) == parent_calls and end(st, rid)[2] == {"left": 8, "taken": 2}
    assert counts(st)[0] > before[0]


def test_an_incompatible_or_unchanged_site_revision_is_refused_before_anything_is_written(pair):
    st, rid = pair.st, pair.rid
    other = st.agent("Other", {"inputs": {"remaining": "Integer"}, "outputs": {"left": "Integer"},
                               "outcomes": {"done": ["left"]}}, TAKE_SKILL)
    before = counts(st)
    for target, code in ((other["agent"]["revision"], "incompatible_revision"),
                         (pair.a1["agent"]["revision"], "unchanged")):
        with pytest.raises(ApiError) as e:
            runs.fork_preview(st.host, st.actor, rid, {"round": 2, "sites": {"nodes.Steps/Second.handler": target}})
        assert e.value.code == code
    with pytest.raises(ApiError) as e:
        runs.fork_preview(st.host, st.actor, rid, {"round": 2, "sites": {"nodes.Steps/Nope.handler": pair.a2["revision"]}})
    assert e.value.code == "unknown_site"
    assert counts(st) == before
    assert st.r(lambda db: db.execute("SELECT count(*) FROM fork_preview").fetchone()[0]) == 0


# ---------------------------------------------------------------- DBG-26: an undeclared dependency version
def test_an_undeclared_dependency_version_is_unknown_to_a_permitted_viewer_and_the_suffix_is_dispatched_again(pair):
    st, rid = pair.st, pair.rid
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 2})
    deps = {(d["kind"], d.get("name") or d.get("ref")): d["version"] for d in p["dependencies"]}
    assert deps == {("model", "Step model"): "unknown", ("provider", "provider.expr@1"): "unknown"}
    assert p["reuse"] == "none"
    res = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-26"})
    st.drive(res["run"])
    # no inferred purity: every reached Agent call of the suffix dispatches, with its parent's inputs
    assert [(n, node) for n, node, _s, _d in invocations(st, res["run"])] == [
        (2, "First"), (2, "Second"), (3, "First"), (3, "Second")]
    assert len(dispatches(st, res["run"])) == 4
    assert [d for *_x, d in invocations(st, res["run"])] == [d for n, *_x, d in invocations(st, rid) if n >= 2]
    # a declared version is reported as declared (the rebound site's model)
    q = runs.fork_preview(st.host, st.actor, rid, {"round": 2, "sites": {"nodes.Steps/Second.handler": pair.a2["revision"]}})
    assert {d["version"] for d in q["dependencies"]} == {"unknown"}  # the preview describes the source release
    rb = runs.fork_launch(st.host, st.actor, rid, {"token": q["token"], "requestId": "dbg-26b"})
    mine = {(d["kind"], d.get("name") or d.get("ref")): d["version"]
            for d in forks.lineage(st.host, st.actor, rb["run"])["dependencies"]}
    assert mine == {("model", "Step model"): "unknown", ("model", "Step model two"): "2026-11",
                    ("provider", "provider.expr@1"): "unknown"}
    # the reviewer reads the lineage with its unknowns; an actor without read access sees nothing
    seen = forks.lineage(st.host, service.REVIEWER, res["run"])["dependencies"]
    assert {d["version"] for d in seen} == {"unknown"}
    with pytest.raises(ApiError) as e:
        runs.fork_preview(st.host, service.REVIEWER, rid, {"round": 2})
    assert e.value.status == 403
    st.w(service.set_grant, st.actor, st.project, service.REVIEWER, "read", False)
    with pytest.raises(ApiError) as e:
        forks.lineage(st.host, service.REVIEWER, res["run"])
    assert e.value.status in (403, 404)


# ---------------------------------------------------------------- a Round with a parallel review arm
def review_graph(child, limit):
    """The Tune Loop with its Round opened as two arms: the Engineer call and a review (an Approval Wait, then the
    protected Record of the subject), joined before the target decision."""
    g = parent_graph(child, limit)
    tune = g["nodes"]["Tune"]
    g["data"]["subject"] = {"type": "Text", "input": "subject"}
    tune["data"].update({"reviewer": {"type": "Text"}, "receipt": {"type": "Text"}, "opened": {"type": "ArmList"},
                         "arrived": {"type": "ArmList"}})
    tune["nodes"]["Engineer"]["next"] = {"completed": {"node": "Join"}, "partial": {"node": "Join"}}
    tune["entry"] = "Fork"
    tune["slots"]["base"]["feedback"] = {"Fork": "e_verified"}
    tune["nodes"]["Met"]["next"]["false"] = {"repeat": "Fork"}
    tune["nodes"].update({
        "Fork": {"kind": "fork", "arms": [{"id": "engineer", "node": "Engineer"}, {"id": "review", "node": "Approve"}],
                 "out": {"openedArms": "opened"}, "join": "Join"},
        "Approve": {"kind": "wait", "handler": "core.approval@1", "in": {"subject": "subject"},
                    "out": {"reviewer": "reviewer"},
                    "next": {"approved": {"node": "Record"}, "refused": {"node": "Join"}, "timeout": {"node": "Join"}}},
        "Record": {"kind": "task", "handler": "core.record@1", "in": {"subject": "subject"},
                   "out": {"receipt": "receipt"}, "next": {"done": {"node": "Join"}}},
        "Join": {"kind": "join", "fork": "Fork", "in": {"v": "e_verified"}, "out": {"completedArms": "arrived"},
                 "next": {"done": {"node": "Target"}}}})
    return g


class Review:
    def __init__(self, rules=None):
        self.d = d = Diag({1: [100], 2: [69]}, outer=2, local=1)
        self.st = st = d.st
        st.host.clock = Clock()
        self.wf = st.freeze(st.draft("workflow", "Reviewed", review_graph(d.child, 2)))
        plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": rules})["plan"] if rules else None
        self.rid = st.launch(self.wf["revision"], dict(d.inputs(130), subject=st.input("subject", "Text", "ship it")),
                             mode="debug" if rules else "normal", plan=plan)

    def approve(self, rid, key, value=True):
        (w,) = [w for w in self.st.run(rid)["waits"]]
        return asyncio.run(runs.reply(self.st.host, service.REVIEWER, rid, {"wait": w["wait"], "value": value,
                                                                            "requestId": key}))


def no_writes(st):
    return counts(st) + st.r(lambda db: tuple(db.execute(
        "SELECT (SELECT count(*) FROM fork_preview), (SELECT count(*) FROM branch_origin), "
        "(SELECT count(*) FROM effect_sink)").fetchone()))


# ---------------------------------------------------------------- DBG-17: a pending Wait, an open Join, a write
def test_an_unresolved_wait_join_or_write_disables_the_entry_with_its_blockers_and_nothing_starts_earlier(monkeypatch):
    rv = Review()
    st, rid = rv.st, rv.rid
    try:
        assert st.run(rid)["status"] == "waiting" and runs.boundaries(st.host, st.actor, rid)
        before = no_writes(st)
        p = runs.fork_preview(st.host, st.actor, rid, {"side": "after", "round": 1})
        assert (p["available"], p["reason"], "token" in p) == (False, "unsafe_boundary", False)
        assert sorted(b["kind"] for b in p["blockers"]) == ["join", "wait"]
        join = next(b for b in p["blockers"] if b["kind"] == "join")
        assert (join["node"], join["pending"]) == ("Join", ["review"])
        assert next(b for b in p["blockers"] if b["kind"] == "wait")["node"] == "Approve"
        # the earlier entry is offered, never taken: nothing was written, no run started
        assert p["offer"] == {"side": "before", "round": 1, "repeats": p["offer"]["repeats"]}
        assert no_writes(st) == before
        e = forks.entries(st.host, st.actor, rid)["entries"]
        assert [(x["side"], x["round"], x["available"]) for x in e] == [("before", 1, True), ("after", 1, False)]
        assert e[1]["blockers"] == p["blockers"]
        # the protected write is dispatched and the worker dies before its result is recorded
        from backend.app.studio.host import IsolatedSink
        from backend.app.workflows.fixtures import SimulatedCrash

        async def dies(self, *a, **kw):
            raise SimulatedCrash("the worker dies inside the write")
        monkeypatch.setattr(IsolatedSink, "write", dies)
        with pytest.raises(SimulatedCrash):
            rv.approve(rid, "a-1")
        monkeypatch.undo()
        st.restart()
        before = no_writes(st)
        p = runs.fork_preview(st.host, st.actor, rid, {"side": "after", "round": 1})
        assert (p["available"], p["reason"], "token" in p) == (False, "unsafe_boundary", False)
        assert sorted(b["kind"] for b in p["blockers"]) == ["join", "write"]
        w = next(b for b in p["blockers"] if b["kind"] == "write")
        assert (w["effect"], w["status"]) == ("core.record@1", "intended")
        assert no_writes(st) == before
        with pytest.raises(ApiError):
            runs.fork_launch(st.host, st.actor, rid, {"requestId": "dbg-17"})
        assert no_writes(st) == before
        # once the write is reconciled and R2 is entered, the end of R1 is a safe, exact entry
        st.drive(rid)
        assert st.r(lambda db: db.execute("SELECT count(*) FROM effect_sink").fetchone()[0]) == 1
        assert st.run(rid)["status"] == "waiting"  # on the R2 approval
        p = runs.fork_preview(st.host, st.actor, rid, {"side": "after", "round": 1})
        assert p["available"] and p["round"] == 2 and p["token"]
    finally:
        st.close()


# ---------------------------------------------------------------- DAT-05: a simulated copy beside an approval and a gate
def test_a_simulated_copy_has_its_own_identity_and_the_approval_and_gate_evidence_stay_with_the_original():
    rule = {"id": "r1", "kind": "assert", "site": "Build/Check", "call": "Tune[1]/Engineer", "round": 1,
            "expr": "verified <= 70", "pause": True}
    rv = Review(rules=[rule])
    st, rid = rv.st, rv.rid
    try:
        g = st.run(rid)["gate"]
        assert g["rule"] == "r1"
        asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": g["gate"]}))
        rv.approve(rid, "a-1")
        rv.approve(rid, "a-2")
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 31})
        tree = [r.id for r in runs._tree(st.host, rid)]
        obs = st.r(lambda db: observations.rows(db, st.project))
        gate_rows, verdicts = gates(st, rid), runs.verdicts(st.host, st.actor, rid)
        approvals = st.r(lambda db: [tuple(r) for r in db.execute(
            "SELECT adm_id, run_id, state, body FROM wait_admission ORDER BY seq")])
        sink = st.r(lambda db: [tuple(r) for r in db.execute("SELECT effect_id, run_id, body FROM effect_sink ORDER BY seq")])
        parent_data = {v["id"]: (v["data"], v["value"]) for v in runs.data(st.host, st.actor, rid)["versions"]}
        assert len(approvals) == 2 and len(sink) == 2 and [x["verdict"] for x in verdicts] == ["fail"]
        sim = {"id": "sim-2-1", "kind": "sample", "body": {"outer": 2, "round": 1, "us": 60}}
        p, child = rv.d.fork(rid, "dat-05", round=2, observations=[sim])
        assert p["simulated"]
        # the copy waits for its own approval: nothing approved in the original carries over
        assert st.run(child)["status"] == "waiting"
        (w,) = st.run(child)["waits"]
        assert w["run"] == child and w["node"] == "Approve"
        mine = measure_reads(st, child, 2, 1)
        theirs = measure_reads(st, rid, 2, 1)
        assert [(x["observation"], x["simulated"]) for x in mine] == [("sim-2-1", True)]
        assert [(x["observation"], x["simulated"]) for x in theirs] == [("s-2-1", False)]
        assert mine[0]["sha256"] != theirs[0]["sha256"]
        rv.approve(child, "a-3")
        assert end(st, child) == ("completed", "target_met", {"verified": 60, "saved": 40})
        # distinct origin and value identity: every version of the copy is its own; imports name their parent
        lin = forks.lineage(st.host, st.actor, child)
        assert lin["parent"] == rid and lin["simulated"] and lin["overrides"]["observations"] == [sim]
        vs = runs.data(st.host, st.actor, child)["versions"]
        assert set(parent_data).isdisjoint(v["id"] for v in vs)
        for did, imp in lin["imports"].items():
            assert imp["origin"]["run"] == rid and imp["origin"]["version"] in parent_data
            assert imp["version"] != imp["origin"]["version"]
        # the original bytes, approvals, protected writes and gate evidence stay with the original
        assert st.r(lambda db: observations.rows(db, st.project)) == obs
        assert gates(st, rid) == gate_rows and runs.verdicts(st.host, st.actor, rid) == verdicts
        assert gates(st, child) == [] and runs.verdicts(st.host, st.actor, child) == []
        now = st.r(lambda db: [tuple(r) for r in db.execute(
            "SELECT adm_id, run_id, state, body FROM wait_admission ORDER BY seq")])
        assert now[:2] == approvals and {r[1] for r in approvals} <= set(tree) and now[2][1] == child
        after = st.r(lambda db: [tuple(r) for r in db.execute("SELECT effect_id, run_id, body FROM effect_sink ORDER BY seq")])
        assert after[:2] == sink and [r[1] for r in after[2:]] == [child]
        assert {v["id"]: (v["data"], v["value"]) for v in runs.data(st.host, st.actor, rid)["versions"]} == parent_data
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 31})
    finally:
        st.close()


# ---------------------------------------------------------------- U01: the business Loop beneath a flat caller
def caller_graph(ref):
    """A flat intake (a clarification) that calls the reviewed business Loop with the answer as its subject."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Intake", "returns": ["completed"],
            "data": {"question": {"type": "Text", "literal": "What should ship?"}, "answer": {"type": "Text"},
                     "baseline": {"type": "Integer", "input": "baseline"}, "goal": {"type": "Integer", "input": "goal"},
                     "minPercent": {"type": "Integer", "input": "minPercent"}, "v": {"type": "Integer"},
                     "s": {"type": "Integer"}, "text": {"type": "Text"}},
            "nodes": {"Intake": {"kind": "wait", "handler": "core.clarify@1", "in": {"question": "question"},
                                 "out": {"answer": "answer"},
                                 "next": {"answered": {"node": "Call"}, "timeout": {"node": "End"}}},
                      "Call": {"kind": "workflowAgent", "workflow": ref,
                               "in": {"baseline": "baseline", "goal": "goal", "minPercent": "minPercent",
                                      "subject": "answer"},
                               "out": {"verified": "v", "saved": "s"},
                               "next": {"completed": {"node": "End"}, "partial": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "question"},
                              "out": {"text": "text"}}}}


def tree_of(st, rid):
    from backend.app.models import WfRun
    with st.host.db.read() as s:
        return [(r.id, r.parent_id, r.call_key, r.status, r.release, r.definition_json, json.loads(r.resolved_json))
                for r in s.query(WfRun).filter(WfRun.root_id == rid).order_by(WfRun.depth)]


def ops_of(st, run_id):
    from backend.app.models import WfOperation
    with st.host.db.read() as s:
        return sorted((o.iteration, o.node) for o in s.query(WfOperation).filter(WfOperation.run_id == run_id))


def test_a_fork_beneath_a_flat_caller_restores_its_frame_without_intake_or_approval_and_reuses_the_sealed_binding():
    from backend.app.models import WfCharge, WfData, WfReturn, WfWait

    d = Diag({1: [100], 2: [69]}, outer=2, local=1)
    st = d.st
    st.host.clock = Clock()
    try:
        biz = st.freeze(st.draft("workflow", "Reviewed", review_graph(d.child, 2)))
        top = st.freeze(st.draft("workflow", "Intake", caller_graph({"id": biz["definition"], "revision": biz["number"]})))
        rid = st.launch(top["revision"], d.inputs(130))
        (w,) = st.run(rid)["waits"]
        assert w["handler"] == "core.clarify@1"
        asyncio.run(runs.reply(st.host, st.actor, rid, {"wait": w["wait"], "value": "ship it", "requestId": "c-1"}))
        for k in (1, 2):
            (w,) = st.run(rid)["waits"]
            assert (w["node"], w["round"], w["callPath"]) == ("Approve", k, "Call")
            asyncio.run(runs.reply(st.host, service.REVIEWER, rid, {"wait": w["wait"], "value": True,
                                                                    "requestId": f"a-{k}"}))
        assert st.run(rid)["status"] == "completed"
        root, inv = tree_of(st, rid)[:2]
        assert inv[1] == rid
        parent_tree, parent_ops, before = tree_of(st, rid), ops_of(st, inv[0]), counts(st)
        assert runs.boundaries(st.host, st.actor, rid) == []
        # the root is flat: the outer boundary belongs to the called Loop; a Round of it is selected through it
        p = runs.fork_preview(st.host, st.actor, rid, {"select": {"run": inv[0], "round": 2}})
        assert p["available"] and (p["entry"]["run"], p["round"]) == (inv[0], 2)
        assert p["entry"]["frames"] == [{"run": rid, "node": "Call"}]
        assert p["pins"] == {"revision": top["revision"], "release": root[4]}
        with pytest.raises(ApiError) as e:
            runs.fork_preview(st.host, st.actor, rid, {"select": {"run": inv[0], "round": 2},
                                                       "inputs": {"goal": 60}})
        assert e.value.code == "unsupported_override"
        res = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "u01"})
        child = res["run"]
        st.drive(child)
        # intake is not repeated: the branch root waits on its restored call, never on a clarification
        assert st.run(child)["status"] == "waiting"
        (w,) = st.run(child)["waits"]
        assert (w["node"], w["round"], w["handler"]) == ("Approve", 2, "core.approval@1")
        broot, binv = tree_of(st, child)[:2]
        assert w["run"] == binv[0]
        with st.host.db.read() as s:
            assert {x.node for x in s.query(WfWait).filter(WfWait.run_id.in_([child, binv[0]]))} == {"Approve"}
            answer = s.query(WfData).filter(WfData.run_id == child, WfData.data_id == "answer").one()
            charged = sorted(c.node for c in s.query(WfCharge).filter(WfCharge.root_id == child))
        assert ops_of(st, child) == [(0, "Call")]
        assert json.loads(answer.value_json) == "ship it" and answer.run_id == child
        # a fresh invocation and caller operation, the binding the source invocation sealed (bytes, pins, release)
        assert binv[0] not in {r[0] for r in parent_tree} and (binv[1], binv[2]) == (child, f"{child}:-:0:Call")
        assert (binv[4], binv[5]) == (inv[4], inv[5])
        assert binv[6]["_call"]["sha256"] == inv[6]["_call"]["sha256"]
        assert {k: v for k, v in binv[6].items() if k != "_call"} == {k: v for k, v in inv[6].items() if k != "_call"}
        assert broot[4] == root[4]
        # the approval of R2 is not inherited: the branch decides its own, then delivers its return once
        asyncio.run(runs.reply(st.host, service.REVIEWER, child, {"wait": w["wait"], "value": True, "requestId": "a-3"}))
        assert st.run(child)["status"] == "completed"
        from backend.app.models import WfRun
        with st.host.db.read() as s:
            outs = [{k: json.loads(s.get(WfData, v).value_json)
                     for k, v in json.loads(s.get(WfRun, x).output_json)["data"].items()} for x in (inv[0], binv[0])]
        assert outs[0] == outs[1] == {"verified": 69, "saved": 31}
        assert [r for r, _n in ops_of(st, binv[0])] and {r for r, _n in ops_of(st, binv[0]) if r} == {2}
        assert not any(c.endswith("Intake") for c in charged)
        with st.host.db.read() as s:
            rets = [(x.child_run_id, x.parent_run_id) for x in s.query(WfReturn).filter(WfReturn.parent_run_id == child)]
        assert rets == [(binv[0], child)]
        lin = forks.lineage(st.host, st.actor, child)
        assert lin["parent"] == rid and lin["round"] == 2 and lin["fresh"]["rounds"] == [2]
        # the parent is unchanged
        assert tree_of(st, rid) == parent_tree and ops_of(st, inv[0]) == parent_ops and counts(st)[0] > before[0]
    finally:
        st.close()


# ---------------------------------------------------------------- a nested optimization with a restricted note
NOTE = "CONFIDENTIAL-NOTE-7f3"
GUESS = "forged-guess-51c"
LITERAL = "authored-literal"
SECRET = {"type": {"kind": "scalar", "base": "string", "visibility": "reviewer"}}


def private_graph(child, limit=7):
    """The Tune Loop with a restricted run input `note` that two Decisions read each Round (Peek compares it with a
    restricted literal, Twice reads Peek's derived value); nothing routes on them."""
    g = parent_graph(child, limit)
    g["data"].update(note={"type": "Secret", "input": "note"}, guess={"type": "Secret", "literal": LITERAL},
                     yes={"type": "Boolean", "literal": True})
    tune = g["nodes"]["Tune"]
    tune["data"].update(peeked={"type": "Boolean"}, twice={"type": "Boolean"})
    tune["nodes"]["Engineer"]["next"]["completed"] = {"node": "Peek"}
    tune["nodes"]["Peek"] = {"kind": "decision", "op": "eq", "in": {"left": "note", "right": "guess"},
                             "out": {"value": "peeked"}, "next": {"done": {"node": "Twice"}}}
    tune["nodes"]["Twice"] = {"kind": "decision", "op": "eq", "in": {"left": "peeked", "right": "yes"},
                              "out": {"value": "twice"}, "next": {"done": {"node": "Target"}}}
    return g


class Private:
    def __init__(self):
        self.d = d = Diag(SEVEN, faults=[CHECK_FAULT])
        self.st = st = d.st
        st.component("type", "Secret", SECRET)
        self.wf = st.freeze(st.draft("workflow", "Tune private", private_graph(d.child)))
        self.rid = st.launch(self.wf["revision"], dict(d.inputs(130), note=st.input("note", "Secret", NOTE)))

    def grant(self, cap, granted=True, who=None):
        self.st.w(service.set_grant, service.OWNER, self.st.project, who or self.st.actor, cap, granted)


@pytest.fixture
def private():
    p = Private()
    yield p
    p.st.close()


def text(value):
    return json.dumps(value, default=str)


# ---------------------------------------------------------------- DBG-18: access revoked after the preview
def test_revoking_access_after_a_preview_denies_the_launch_and_the_comparison_lineage_and_export_suppress_restricted_values(
        private):
    st, rid = private.st, private.rid
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    private.grant("review")  # the author reviews while forking: the preview shows the restricted values
    body = {"round": 6, "overrides": {"base": 81}, "inputs": {"note": GUESS}}
    p = runs.fork_preview(st.host, st.actor, rid, body)
    res = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-18-a"})
    fork = res["run"]
    st.drive(fork)
    q = runs.fork_preview(st.host, st.actor, rid, body)
    seen = forks.diff(st.host, st.actor, fork)
    r6 = {s["node"]: s["changed"] for s in next(r for r in seen["rounds"] if r["round"] == 6)["steps"]}
    assert r6["Peek"] == {"left": [NOTE, GUESS]} and r6["Twice"] == {}  # the derived value is equal on both sides
    assert seen["firstChange"] == {"round": 6, "node": "Peek", "port": "left", "source": NOTE, "fork": GUESS}
    # the run and review rights are revoked after the preview: its launch is denied and writes nothing
    private.grant("run", False)
    private.grant("review", False)
    before = counts(st)
    with pytest.raises(ApiError) as e:
        runs.fork_launch(st.host, st.actor, rid, {"token": q["token"], "requestId": "dbg-18-b"})
    assert e.value.status == 403
    assert counts(st) == before
    # the comparison still aligns the Rounds and nodes, but the restricted operands are neither shown nor compared:
    # the hidden change is not disclosed, not even as a first change
    df = forks.diff(st.host, st.actor, fork)
    assert all(not s["changed"] for r in df["rounds"] for s in r["steps"]) and df["firstChange"] is None
    assert [(r["round"], [s["node"] for s in r["steps"]]) for r in df["rounds"]] == \
        [(r["round"], [s["node"] for s in r["steps"]]) for r in seen["rounds"]]
    peek = [s for r in df["rounds"] for s in r["steps"] if s["node"] == "Peek"]
    assert len(peek) == 7
    assert [r["round"] for r in df["rounds"]] == [r["round"] for r in seen["rounds"]]
    # the lineage keeps the public override and withholds the restricted one and the digest that would confirm it
    lin = forks.lineage(st.host, st.actor, fork)
    assert lin["overrides"]["slots"] == {"base": 81} and lin["overrides"]["inputs"] == {"note": {"restricted": "reviewer"}}
    assert lin["overrideDigest"] is None
    full = forks.lineage(st.host, service.REVIEWER, fork)
    assert full["overrides"]["inputs"] == {"note": GUESS} and full["overrideDigest"] == p["overrideDigest"]
    # the export of either run holds no restricted value; the derived Decision values are placeholders
    for run in (rid, fork):
        ex = access.export_run(st.host, st.actor, run)
        assert NOTE not in text(ex) and GUESS not in text(ex)
        derived = [v for v in ex["data"]["versions"] if v["data"] in ("peeked", "twice")]
        assert derived and all(v["value"] == {"restricted": "reviewer"} and v["visibility"] == "reviewer"
                               for v in derived)
    for view in (df, lin):
        assert NOTE not in text(view) and GUESS not in text(view)
    assert NOTE in text(access.export_run(st.host, service.REVIEWER, rid))
    assert GUESS in text(forks.diff(st.host, service.REVIEWER, fork))
    # without read, nothing of the comparison, the lineage or the export is returned
    private.grant("read", False)
    for fn in (forks.diff, forks.lineage, access.export_run):
        with pytest.raises(ApiError) as e:
            fn(st.host, st.actor, fork)
        assert e.value.status in (403, 404)


# ---------------------------------------------------------------- OBS-03: replay twice, export a restricted view
def test_a_restricted_viewers_export_omits_private_values_and_the_hidden_child_branch_of_the_run_and_its_fork(private):
    from backend.app.models import WfRun

    st, rid = private.st, private.rid
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 6, "inputs": {"note": GUESS}})
    fork = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "obs-03"})["run"]
    st.drive(fork)
    with st.host.db.read() as s:
        child = {r: [x.id for x in s.query(WfRun).filter(WfRun.root_id == r, WfRun.id != r)] for r in (rid, fork)}
        wfs = {x.wf_id for x in s.query(WfRun).filter(WfRun.id.in_(child[rid] + child[fork]))}
    assert len(child[rid]) == 7 and len(child[fork]) == 2
    build = st.r(lambda db: db.execute("SELECT def_id FROM definition WHERE name='Build'").fetchone()[0])
    revs = st.r(lambda db: [r[0] for r in db.execute("SELECT rev_id FROM revision WHERE def_id=?", (build,))])
    full = {r: access.export_run(st.host, service.REVIEWER, r) for r in (rid, fork)}
    # the restricted viewer: an author without review, from whom the child workflow is hidden
    st.w(access.set_visibility, service.OWNER, st.project, st.actor, build, False)
    for r in (rid, fork):
        ex = access.export_run(st.host, st.actor, r)
        t = text(ex)
        # private values: the restricted note, the forged override and the values derived from them
        assert NOTE not in t and GUESS not in t
        assert all(v["value"] == {"restricted": "reviewer"} for v in ex["data"]["versions"]
                   if v["data"] in ("note", "guess", "peeked", "twice"))
        # the hidden branch of the call tree: no invocation, event, value, attempt or charge of the child, and none
        # of its names or identities
        assert ex["run"]["invocations"] == []
        assert not [e for e in ex["events"] if e["run"] != r]
        assert [v["id"] for v in ex["data"]["versions"]] == [v["id"] for v in full[r]["data"]["versions"]]
        assert not [e for e in ex["events"] if e["kind"] in ("call", "return") and (e["handler"] or "build" in
                                                                                    str(e["note"]).lower())]
        assert ex["attempts"] == [] and ex["tools"] == [] and ex["effects"] == []
        assert ex["run"]["budget"]["used"] < full[r]["run"]["budget"]["used"]
        for ident in [build, *revs, *wfs, *child[r], "Build"]:
            assert ident not in t, ident
        assert full[r]["run"]["invocations"] and NOTE in text(full[rid]) and GUESS in text(full[fork])
        assert all(e["handler"] for e in full[r]["events"] if e["run"] == r and e["kind"] in ("call", "return"))
    # the branch details the viewer may still read: the public lineage, with the restricted override withheld
    lin = forks.lineage(st.host, st.actor, fork)
    assert lin["overrides"]["inputs"] == {"note": {"restricted": "reviewer"}} and lin["overrideDigest"] is None
    assert GUESS not in text(lin)


def test_replaying_a_merged_optimization_twice_repeats_no_pull_request_merge_or_publication():
    from test_studio_perf import Perf, prs, receipts

    st = Studio()
    st.new_project("Blank")
    try:
        pf = Perf(st)
        pf.fixture()
        rid = pf.launch(pf.workflow(pf.agents()))
        for pr in ("opt-1", "opt-2"):
            assert pf.review(rid)["state"] == "won"
            pf.merged(rid, pr)
        assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("completed", "target_met")
        opened, merges = prs(st, rid), receipts(st)
        assert opened == [("root_cause", "rc-1"), ("optimization", "opt-1"), ("root_cause", "rc-2"),
                          ("optimization", "opt-2")]
        assert [(x["to"], x["pr"]) for x in merges] == [("m1", "opt-1"), ("m2", "opt-2")]

        def published():
            return st.r(lambda db: (db.execute("SELECT count(*) FROM wf_transitions WHERE run_id=? AND kind='end'",
                                               (rid,)).fetchone()[0],
                                    db.execute("SELECT count(*) FROM wf_charges").fetchone()[0]))
        before, ends, report = counts(st), published(), st.outputs(rid)["report"]
        rounds = [b["round"] for b in runs.boundaries(st.host, st.actor, rid)]
        assert rounds == [1, 2]
        views = []
        for _ in range(2):  # the same run replayed twice: read-only, then by a restarted worker and redeliveries
            views.append([runs.round_view(st.host, st.actor, rid, n) for n in rounds])
            st.restart()
            st.drive(rid)
            for pr in ("opt-1", "opt-2"):
                again = pf.deliver(rid, pr, f"d-{pr}")
                assert again["replayed"]  # the first answer again; nothing below moves
        assert views[0] == views[1]
        assert prs(st, rid) == opened and receipts(st) == merges
        assert counts(st) == before and published() == ends == (1, ends[1])
        assert st.outputs(rid)["report"] == report
    finally:
        st.close()
