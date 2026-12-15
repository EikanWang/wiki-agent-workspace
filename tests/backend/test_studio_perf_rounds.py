"""The nested Round diagnostics of the performance pack (MS1 H01 and the V13 NLP / TRC / CMP / DBG cases), each in its
own diagnostic store, on real execution: a parent workflow whose outer Loop calls a pinned child workflow whose local
Loop measures a scripted latency sample and gates it on a minimum gain. The scripted samples, the transient faults and
the oracles live in this harness only; the platform sees typed observations, ordinary Loops, a Decision and Branches.

Seven-Round fixture (Historical_Fork section 4): from 130 the parent verifies 120, 110, 100, 90, 80, 76 and 69 us
(target 70, minimum 3 %); at R6 the local samples are 79, 80, 81, 79 and 76; the R6.5 check times out once and accepts
76 on attempt 2, while the required `verified <= 70` assertion there fails. Two-Round composition fixture (K): from 100
the local observations are 99 and 76 in outer R1 and 69 in R2; each local Round calls the Candidate, whose two leaf
Agents (an analyst and an engineer, each with its own pinned Skill on the deterministic local provider) return a plan
and the patch bound to it, and the Round measures that patch with the trusted task."""
import asyncio
import json
import re

import pytest
import yaml

from backend.app.errors import ApiError
from backend.app.studio import forks, observations, runs, service

from studio_support import Studio, agent_node

SEVEN = {1: [120], 2: [110], 3: [100], 4: [90], 5: [80], 6: [79, 80, 81, 79, 76], 7: [69]}
TWO = {1: [99, 76], 2: [69]}
CHECK_FAULT = {"id": "fault-check-6-5", "kind": "fault", "body": {"target": "check", "outer": 6, "round": 5,
                                                                   "transient": 1}}
ASSERT_70 = {"id": "check1", "kind": "assert", "site": "Build/Check", "call": "Tune[6]/Engineer", "round": 5,
             "expr": "verified <= 70"}


def sample_rows(samples, prefix="s"):
    return [{"id": f"{prefix}-{o}-{r}", "kind": "sample", "body": {"outer": o, "round": r, "us": us}}
            for o, seq in samples.items() for r, us in enumerate(seq, 1)]


def child_graph(limit):
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Build", "returns": ["completed", "partial"],
        "data": {"base": {"type": "Integer", "input": "base"}, "outer": {"type": "Iteration", "input": "outer"},
                 "minPercent": {"type": "Integer", "input": "minPercent"},
                 "statusByReason": {"type": "StatusMap", "literal": {"accepted": "completed",
                                                                     "budget_exhausted": "partial"}},
                 "r_verified": {"type": "Integer"}, "r_saved": {"type": "Integer"}, "why": {"type": "ExitReason"},
                 "verified": {"type": "Integer"}, "saved": {"type": "Integer"}},
        "nodes": {
            "Build": {
                "kind": "loop", "entry": "Measure", "maxIterations": limit, "iteration": "round",
                "slots": {"base": {"initial": "base", "current": "b", "feedback": {"Measure": "c_verified"}}},
                "data": {"round": {"type": "Iteration"}, "b": {"type": "Integer"}, "sample": {"type": "Integer"},
                         "c_verified": {"type": "Integer"}, "c_saved": {"type": "Integer"},
                         "ok": {"type": "Boolean"}, "case": {"type": "Text"}},
                "nodes": {
                    "Measure": {"kind": "task", "handler": "perf.sample@1",
                                "in": {"base": "b", "outer": "outer", "round": "round"}, "out": {"sample": "sample"},
                                "next": {"done": {"node": "Check"}}},
                    "Check": {"kind": "task", "handler": "perf.gain@1",
                              "in": {"base": "b", "sample": "sample", "minPercent": "minPercent", "outer": "outer",
                                     "round": "round"},
                              "out": {"verified": "c_verified", "saved": "c_saved", "accepted": "ok"},
                              "next": {"done": {"node": "Accepted"}}},
                    "Accepted": {"kind": "branch", "in": {"selector": "ok"}, "out": {"selected": "case"},
                                 "next": {"true": {"exit": "accepted"}, "false": {"repeat": "Measure"}}}},
                "publish": {"accepted": {"verified": "c_verified", "saved": "c_saved"},
                            "budget_exhausted": {"verified": "c_verified", "saved": "c_saved"}},
                "out": {"verified": "r_verified", "saved": "r_saved", "reason": "why"},
                "next": {"accepted": "End", "budget_exhausted": "End"}},
            "End": {"kind": "end", "handler": "perf.gain-end@1",
                    "in": {"verified": "r_verified", "saved": "r_saved", "reason": "why",
                           "statusByReason": "statusByReason"},
                    "out": {"verified": "verified", "saved": "saved"}}}}


def parent_graph(child, limit):
    ref = {"id": child["definition"], "revision": child["number"]}
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Tune", "returns": ["completed", "partial"],
        "data": {"baseline": {"type": "Integer", "input": "baseline"}, "goal": {"type": "Integer", "input": "goal"},
                 "minPercent": {"type": "Integer", "input": "minPercent"},
                 "statusByReason": {"type": "StatusMap", "literal": {"target_met": "completed",
                                                                     "budget_exhausted": "partial",
                                                                     "round_exhausted": "partial"}},
                 "p_verified": {"type": "Integer"}, "p_saved": {"type": "Integer"}, "why": {"type": "ExitReason"},
                 "verified": {"type": "Integer"}, "saved": {"type": "Integer"}},
        "nodes": {
            "Tune": {
                "kind": "loop", "entry": "Engineer", "maxIterations": limit, "iteration": "outer",
                "slots": {"base": {"initial": "baseline", "current": "base", "feedback": {"Engineer": "e_verified"}}},
                "data": {"outer": {"type": "Iteration"}, "base": {"type": "Integer"},
                         "e_verified": {"type": "Integer"}, "e_saved": {"type": "Integer"},
                         "met": {"type": "Boolean"}, "case": {"type": "Text"}},
                "nodes": {
                    "Engineer": {"kind": "workflowAgent", "workflow": ref,
                                 "in": {"base": "base", "outer": "outer", "minPercent": "minPercent"},
                                 "out": {"verified": "e_verified", "saved": "e_saved"},
                                 "next": {"completed": {"node": "Target"}, "partial": {"exit": "round_exhausted"}}},
                    "Target": {"kind": "decision", "op": "lte", "in": {"left": "e_verified", "right": "goal"},
                               "out": {"value": "met"}, "next": {"done": {"node": "Met"}}},
                    "Met": {"kind": "branch", "in": {"selector": "met"}, "out": {"selected": "case"},
                            "next": {"true": {"exit": "target_met"}, "false": {"repeat": "Engineer"}}}},
                "publish": {k: {"verified": "e_verified", "saved": "e_saved"}
                            for k in ("target_met", "budget_exhausted", "round_exhausted")},
                "out": {"verified": "p_verified", "saved": "p_saved", "reason": "why"},
                "next": {"target_met": "End", "budget_exhausted": "End", "round_exhausted": "End"}},
            "End": {"kind": "end", "handler": "perf.gain-end@1",
                    "in": {"verified": "p_verified", "saved": "p_saved", "reason": "why",
                           "statusByReason": "statusByReason"},
                    "out": {"verified": "verified", "saved": "saved"}}}}


ANALYST = {"name": "k-analyst", "description": "Chooses the plan of one candidate from the base and both Rounds.",
           "parameters": ["base", "outer", "round"],
           "outputs": {"plan": "base == 100 && outer == 1 && round == 1 ? 'layout' : "
                               "base == 100 && outer == 1 && round == 2 ? 'spill' : "
                               "base == 76 && outer == 2 && round == 1 ? 'sync' : 'none'"}}
IMPLEMENTER = {"name": "k-engineer", "description": "Writes the patch bound to the plan and both Rounds.",
               "parameters": ["plan", "outer", "round"], "outputs": {"patch": "concat(plan, '@', outer, '.', round)"}}


def skill_text(meta):
    return "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n# " + meta["name"] + "\n"


def leaf_agents(st):
    """The two K leaf Agents on the deterministic local provider, each with its own pinned Skill package."""
    a = st.agent("K Analyst", {"inputs": {"base": "Integer", "outer": "Iteration", "round": "Iteration"},
                               "outputs": {"plan": "Text"}, "outcomes": {"done": ["plan"]}}, skill_text(ANALYST))
    e = st.agent("K Engineer", {"inputs": {"plan": "Text", "outer": "Iteration", "round": "Iteration"},
                                "outputs": {"patch": "Text"}, "outcomes": {"done": ["patch"]}}, skill_text(IMPLEMENTER))
    return a, e


def candidate_graph(analyst, engineer):
    """K3, the Candidate Agent: a straight line through the two leaf Agents; only the plan and the patch return."""
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Analyst", "returns": ["completed"],
        "data": {"base": {"type": "Integer", "input": "base"}, "outer": {"type": "Iteration", "input": "outer"},
                 "attempt": {"type": "Iteration", "input": "attempt"}, "plan": {"type": "Text"},
                 "patch": {"type": "Text"}, "r_plan": {"type": "Text"}, "r_patch": {"type": "Text"}},
        "nodes": {
            "Analyst": agent_node(analyst["agent"]["revision"], {"base": "base", "outer": "outer", "round": "attempt"},
                                  {"plan": "plan"}, {"done": {"node": "Engineer"}}),
            "Engineer": agent_node(engineer["agent"]["revision"], {"plan": "plan", "outer": "outer", "round": "attempt"},
                                   {"patch": "patch"}, {"done": {"node": "End"}}),
            "End": {"kind": "end", "handler": "perf.candidate-end@1", "in": {"plan": "plan", "patch": "patch"},
                    "out": {"plan": "r_plan", "patch": "r_patch"}}}}


def round_graph(candidate, limit):
    """K2, the Round Agent: a local Loop without slots; every attempt calls the Candidate, measures its patch with the
    trusted task and checks it against the unchanged caller base, so a rejected candidate repeats only the local
    Loop."""
    ref = {"id": candidate["definition"], "revision": candidate["number"]}
    g = child_graph(limit)
    loop = g["nodes"]["Build"]
    loop["slots"] = {}
    loop["entry"] = "Candidate"
    del loop["data"]["b"]
    loop["data"].update({"plan": {"type": "Text"}, "patch": {"type": "Text"}})
    loop["nodes"]["Candidate"] = {"kind": "workflowAgent", "workflow": ref,
                                  "in": {"base": "base", "outer": "outer", "attempt": "round"},
                                  "out": {"plan": "plan", "patch": "patch"}, "next": {"completed": {"node": "Measure"}}}
    loop["nodes"]["Measure"] = {"kind": "task", "handler": "perf.patch-sample@1",
                                "in": {"base": "base", "outer": "outer", "round": "round", "plan": "plan",
                                       "patch": "patch"},
                                "out": {"sample": "sample"}, "next": {"done": {"node": "Check"}}}
    loop["nodes"]["Check"]["in"]["base"] = "base"
    loop["nodes"]["Accepted"]["next"]["false"] = {"repeat": "Candidate"}
    return g


class Diag:
    """One diagnostic store: a blank project with the perf pack, the two workflows and the scripted observations."""

    def __init__(self, samples, outer=7, local=5, faults=(), prefix="s", levels=2):
        self.st = st = Studio()
        st.new_project("Blank")
        st.w(service.install_packs, st.actor, ["perf"])
        self.observe(sample_rows(samples, prefix) + list(faults))
        if levels == 3:
            self.analyst, self.engineer = leaf_agents(st)
            self.candidate = st.freeze(st.draft("workflow", "Candidate", candidate_graph(self.analyst, self.engineer)))
            self.child = st.freeze(st.draft("workflow", "Round", round_graph(self.candidate, local)))
        else:
            self.child = st.freeze(st.draft("workflow", "Build", child_graph(local)))
        self.parent = st.freeze(st.draft("workflow", "Tune", parent_graph(self.child, outer)))

    def observe(self, rows):
        if any(r["kind"] == "fault" for r in rows):
            self.st.host.test_faults = True  # recorded test faults act only on a store with the test-only flag
        return self.st.w(observations.add_observations, self.st.actor, self.st.project,
                         {"rows": rows, "requestId": self.st.key("obs")})

    def inputs(self, baseline, goal=70, least=3):
        st = self.st
        return {"baseline": st.input("baseline", "Integer", baseline), "goal": st.input("goal", "Integer", goal),
                "minPercent": st.input("minPercent", "Integer", least)}

    def launch(self, baseline, goal=70, least=3, rules=None, **kw):
        st = self.st
        plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": rules})["plan"] if rules else None
        return st.launch(self.parent["revision"], self.inputs(baseline, goal, least),
                         mode="debug" if rules else "normal", plan=plan, **kw)

    def fork(self, rid, key, **body):
        p = runs.fork_preview(self.st.host, self.st.actor, rid, body)
        res = runs.fork_launch(self.st.host, self.st.actor, rid, {"token": p["token"], "requestId": key})
        self.st.drive(res["run"])
        return p, res["run"]


@pytest.fixture
def seven():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    d.rid = d.launch(130, rules=[ASSERT_70])
    yield d
    d.st.close()


@pytest.fixture
def two():
    d = Diag(TWO, outer=2, local=2, levels=3)
    yield d
    d.st.close()


# ---------------------------------------------------------------- reads of a run tree
def calls_of(st, rid):
    """The child invocations of one run of a tree, in call order: (its Round, invocation run, status, exit reason)."""
    from backend.app.models import WfOperation, WfRun
    with st.host.db.read() as s:
        rows = list(s.query(WfRun).filter(WfRun.parent_id == rid))
        its = {o.op_id: o.iteration for o in s.query(WfOperation).filter(WfOperation.run_id == rid)}
    return sorted(((its[r.call_key], r.id, r.status, r.exit_reason) for r in rows), key=lambda x: x[0])


def steps(st, rid, run=None, node=None):
    """(round, node, outcome, note) of the committed node steps of one run of the tree (the root by default)."""
    return [(e["round"], e["node"], e["outcome"], e.get("note") or "") for e in st.events(rid)
            if e["run"] == (run or rid) and e["kind"] in ("node", "resume") and (node is None or e["node"] == node)]


def end(st, rid):
    r = st.run(rid)
    return r["status"], r["exitReason"], st.outputs(rid)


def outer_values(st, rid):
    """{outer Round: (slot base at entry, child verified, child saved)} from the root's committed data."""
    vals = {}
    for v in runs.data(st.host, st.actor, rid)["versions"]:
        if v["iteration"]:
            vals.setdefault(v["iteration"], {})[v["data"]] = v["value"] if "value" in v else None
    return {n: (x.get("base"), x.get("e_verified"), x.get("e_saved")) for n, x in sorted(vals.items())}


def counts(st):
    q = "SELECT (SELECT count(*) FROM wf_runs), (SELECT count(*) FROM wf_transitions), (SELECT count(*) FROM wf_operations), " \
        "(SELECT count(*) FROM wf_data), (SELECT count(*) FROM dispatch_record), (SELECT count(*) FROM run_meta)"
    return tuple(st.r(lambda db: db.execute(q).fetchone()))


# ---------------------------------------------------------------- the seven-Round run
def test_seven_rounds_130_to_69_with_a_retried_check_and_a_retained_failed_assertion(seven):
    st, rid = seven.st, seven.rid
    status, reason, out = end(st, rid)
    assert (status, reason, out) == ("completed", "target_met", {"verified": 69, "saved": 7})
    vals = outer_values(st, rid)
    assert [vals[n][0] for n in range(1, 8)] == [130, 120, 110, 100, 90, 80, 76]
    assert [vals[n][1] for n in range(1, 8)] == [120, 110, 100, 90, 80, 76, 69]
    calls = calls_of(st, rid)
    assert [c[0] for c in calls] == [1, 2, 3, 4, 5, 6, 7] and len({c[1] for c in calls}) == 7
    r6 = calls[5][1]
    assert [n for n, _ in [(x[2], x) for x in steps(st, rid, r6, "Check")]] == ["done"] * 5
    assert [t for _, _, _, t in steps(st, rid, r6, "Check")] == [
        "rejected 79 against 80: 5/4 % gain, minimum 3 %", "rejected 80 against 80: 0 % gain, minimum 3 %",
        "rejected 81 against 80: -5/4 % gain, minimum 3 %", "rejected 79 against 80: 5/4 % gain, minimum 3 %",
        "accepted 76 against 80: 5 % gain, minimum 3 %"]
    ops = [o for o in forks._ops(st.host, rid) if o["run"] == r6 and o["node"] == "Build/Check"]
    assert sorted((o["localRound"], o["attempts"]) for o in ops) == [(1, 1), (2, 1), (3, 1), (4, 1), (5, 2)]
    v = runs.verdicts(st.host, st.actor, rid)
    assert [(x["rule"], x["verdict"], x["operands"]["verified"], x["run"]) for x in v] == [("check1", "fail", 76, r6)]
    # the retried check: one operation, two attempts on the same inputs, one output set and one charge
    from backend.app.models import WfCharge
    op = check_ops(st, rid)[(6, 5)]
    local = [x for x in runs.data(st.host, st.actor, rid, r6)["versions"] if x["iteration"] == 5]
    assert [x["value"] for x in local if x["data"] == "c_verified"] == [76]
    assert [x["value"] for x in local if x["data"] == "c_saved"] == [4]
    with st.host.db.read() as s:
        assert s.query(WfCharge).filter(WfCharge.op_id == op).count() == 1
    attempts = [e for e in st.events(rid) if e["op"] == op]
    assert [e["kind"] for e in attempts][-1] == "node" and attempts[-1]["attempt"] == 2


def test_the_r6_child_seals_before_the_parent_consumes_once_and_r7_starts_from_the_consumed_76(seven):
    st, rid = seven.st, seven.rid
    r6 = next(c[1] for c in calls_of(st, rid) if c[0] == 6)
    evs = st.events(rid)
    seal = next(e for e in evs if e["run"] == r6 and e["kind"] == "end")
    call = next(e for e in evs if e["run"] == rid and e["kind"] == "call" and e["round"] == 6)
    back = next(e for e in evs if e["run"] == rid and e["kind"] == "return" and e["round"] == 6)
    entry = next(e for e in evs if e["run"] == rid and e["kind"] == "repeat" and e["round"] == 7)
    assert call["cursor"] < seal["cursor"] < back["cursor"] < entry["cursor"]
    assert not [e for e in evs if e["run"] == rid and call["cursor"] < e["cursor"] < back["cursor"]]
    root = by_data(st, rid)
    assert len([v for v in runs.data(st.host, st.actor, rid)["versions"]
                if v["iteration"] == 6 and v["data"] in ("e_verified", "e_saved")]) == 2
    assert root[("base", 7)]["value"] == 76
    assert root[("base", 7)]["producer"]["from"] == {"data": "e_verified", "version": root[("e_verified", 6)]["id"]}
    assert root[("base", 7)]["id"] != root[("e_verified", 6)]["id"]



def check_ops(st, rid):
    """{(root Round, local Round): operation id} of every Check the run tree executed."""
    return {(o["round"], o["localRound"]): o["op"] for o in forks._ops(st.host, rid) if o["node"] == "Build/Check"}


def own_rounds(st, rid):
    return sorted({o["round"] for o in forks._ops(st.host, rid) if o["round"]})


def snapshot(st, rid):
    """Everything a read could disturb: the run's events, data, verdicts and the store's row counts."""
    return (st.events(rid), runs.data(st.host, st.actor, rid), runs.verdicts(st.host, st.actor, rid), counts(st))


def gain_notes(st, rid, outer):
    child = next(c[1] for c in calls_of(st, rid) if c[0] == outer)
    return [t for _, _, _, t in steps(st, rid, child, "Check")]


# ---------------------------------------------------------------- reading history spends nothing (DBG-01, LEDGER)
def test_scrubbing_rounds_one_to_five_twice_reads_stable_values_without_calls_or_writes(seven):
    st, rid = seven.st, seven.rid
    before = snapshot(st, rid)
    seen = []
    for _ in range(2):
        for n in [5, 4, 3, 2, 1, 1, 2, 3, 4, 5]:
            seen.append((n, runs.round_view(st.host, st.actor, rid, n)))
        runs.usage(st.host, st.actor, rid)
        forks.lineage(st.host, st.actor, rid)
    by_round = {}
    for n, v in seen:
        by_round.setdefault(n, []).append(v)
    assert all(all(v == vs[0] for v in vs) for vs in by_round.values())
    assert snapshot(st, rid) == before
    assert counts(st)[4] == 0  # no provider dispatch at all


# ---------------------------------------------------------------- fork before R6 (DBG-02, DBG-03, USG-07, LEDGER)
def test_fork_before_r6_with_sample_68_carries_80_accepts_15_percent_and_ends_at_r6(seven):
    st, rid = seven.st, seven.rid
    parent = snapshot(st, rid)
    sim = {"id": "sim-6-5", "kind": "sample", "body": {"outer": 6, "round": 5, "us": 68}}
    p, child = seven.fork(rid, "dbg-02", round=6, observations=[sim])
    assert (p["round"], p["slots"], p["simulated"], p["reused"]["rounds"]) == (6, {"base": 80}, True, [1, 2, 3, 4, 5])
    assert end(st, child) == ("completed", "target_met", {"verified": 68, "saved": 12})
    assert own_rounds(st, child) == [6]
    assert gain_notes(st, child, 6)[-1] == "accepted 68 against 80: 15 % gain, minimum 3 %"
    lin = forks.lineage(st.host, st.actor, child)
    assert (lin["parent"], lin["round"], lin["simulated"], lin["inherited"]["rounds"]) == (rid, 6, True, [1, 2, 3, 4, 5])
    assert lin["imports"]["base"]["origin"]["run"] == rid and lin["imports"]["base"]["version"] != \
        lin["imports"]["base"]["origin"]["version"]
    measure = [e for e in st.events(child) if e["kind"] == "node" and e["node"] == "Measure" and e["round"] == 5]
    assert len(measure) == 1 and measure[0]["note"] == "68 us at R6.5 (simulated)"
    assert snapshot(st, rid)[:3] == parent[:3]
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})


def measure_reads(st, rid, outer, local):
    """The observation decisions of the Measure steps at (outer Round, local Round) of a run tree."""
    from backend.app.models import WfTransition
    out = []
    for e in st.events(rid):
        if e["kind"] == "node" and e["node"] == "Measure" and re.search(rf"at R{outer}\.{local}\b", e["note"]):
            with st.host.db.read() as s:
                t = s.query(WfTransition).filter(WfTransition.run_id == e["run"], WfTransition.seq == e["seq"]).one()
            out.append(json.loads(t.decision_json))
    return out


def test_a_simulated_copy_has_its_own_identity_and_the_original_observation_and_verdict_stay_with_the_parent(seven):
    st, rid = seven.st, seven.rid
    obs_before = st.r(lambda db: observations.rows(db, st.project))
    verdicts_before = runs.verdicts(st.host, st.actor, rid)
    sim = {"id": "sim-6-5", "kind": "sample", "body": {"outer": 6, "round": 5, "us": 68}}
    _p, child = seven.fork(rid, "dat-05", round=6, observations=[sim])
    mine, theirs = measure_reads(st, child, 6, 5), measure_reads(st, rid, 6, 5)
    assert [(x["observation"], x["simulated"]) for x in mine] == [("sim-6-5", True)]
    assert [(x["observation"], x["simulated"]) for x in theirs] == [("s-6-5", False)]
    assert mine[0]["sha256"] != theirs[0]["sha256"]
    assert st.r(lambda db: observations.rows(db, st.project)) == obs_before
    assert runs.verdicts(st.host, st.actor, rid) == verdicts_before and runs.verdicts(st.host, st.actor, child) == []
    lin = forks.lineage(st.host, st.actor, child)
    assert lin["simulated"] is True and lin["overrides"]["observations"] == [sim]
    data_ids = {v["id"] for v in runs.data(st.host, st.actor, rid)["versions"]}
    assert data_ids.isdisjoint(v["id"] for v in runs.data(st.host, st.actor, child)["versions"])


def test_comparing_runs_of_different_lengths_names_missing_rounds_the_first_changed_operand_and_both_exits(seven):
    st, rid = seven.st, seven.rid
    sim = {"id": "sim-6-5", "kind": "sample", "body": {"outer": 6, "round": 5, "us": 68}}
    _p, child = seven.fork(rid, "dbg-30", round=6, observations=[sim])
    c = forks.diff(st.host, st.actor, child)
    assert (c["source"], c["fork"]) == (rid, child)
    assert [r["missing"] for r in c["rounds"]] == [None] * 6 + ["fork"]
    assert c["rounds"][6]["onlySource"] == ["Engineer", "Target", "Met"] and c["rounds"][6]["onlyFork"] == []
    assert c["firstChange"] == {"round": 6, "node": "Target", "port": "left", "source": 76, "fork": 68}
    assert next(s for s in c["rounds"][5]["steps"] if s["node"] == "Met")["outcome"] == ["false", "true"]
    assert (c["ends"]["source"]["rounds"], c["ends"]["fork"]["rounds"]) == (7, 6)
    assert (c["ends"]["source"]["requested"], c["ends"]["fork"]["requested"]) == ("target_met", "target_met")
    assert not c["ends"]["source"]["forced"] and not c["ends"]["fork"]["forced"]
    with pytest.raises(ApiError) as e:
        forks.diff(st.host, st.actor, rid)
    assert e.value.code == "not_a_fork"


# ---------------------------------------------------------------- confirmation, snapshots, access, overrides
def test_a_lost_confirmation_replays_the_same_branch_even_after_expiry_and_a_changed_body_conflicts(seven):
    st, rid = seven.st, seven.rid
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 6})
    first = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-14"})
    launched = counts(st)
    st.host.session.write(lambda db: db.execute("UPDATE fork_preview SET expires_at=0"))
    again = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-14"})
    assert again["run"] == first["run"] and counts(st) == launched
    before = counts(st)
    with pytest.raises(ApiError) as e:
        runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-14", "round": 5})
    assert e.value.status == 409
    assert counts(st) == before
    assert st.r(lambda db: db.execute("SELECT count(*) FROM run_meta WHERE origin='fork'").fetchone()[0]) == 1
    st.drive(first["run"])
    assert end(st, first["run"]) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert [e["kind"] for e in st.events(first["run"]) if e["run"] == first["run"]].count("start") == 1


def test_a_corrupted_boundary_version_blocks_the_fork_without_replay_and_history_stays_readable(seven):
    st, rid = seven.st, seven.rid
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 6})
    b = st.r(lambda db: db.execute("SELECT state FROM boundary WHERE run_id=? AND round=6", (rid,)).fetchone()[0])
    vid = json.loads(b)["state"]["data"]["base"]
    st.host.session.write(lambda db: db.execute("UPDATE wf_data SET value_json='81' WHERE id=?", (vid,)))
    before = counts(st)
    for call in (lambda: runs.fork_preview(st.host, st.actor, rid, {"round": 6}),
                 lambda: runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-16"})):
        with pytest.raises(ApiError) as e:
            call()
        assert e.value.code == "missing_snapshot"
    assert counts(st) == before
    assert runs.round_view(st.host, st.actor, rid, 2) and runs.fork_preview(st.host, st.actor, rid, {"round": 2})["token"]


def test_revoking_run_access_after_preview_denies_the_launch_and_revoked_read_denies_comparison(seven):
    st, rid = seven.st, seven.rid
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 6})
    _q, other = seven.fork(rid, "dbg-18-ok", round=7)
    st.w(service.set_grant, st.actor, st.project, st.actor, "run", False)
    before = counts(st)
    with pytest.raises(ApiError) as e:
        runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "dbg-18"})
    assert e.value.status == 403
    assert counts(st) == before
    st.w(service.set_grant, st.actor, st.project, st.actor, "read", False)
    with pytest.raises(ApiError) as e:
        forks.diff(st.host, st.actor, other)
    assert e.value.status in (403, 404)
    with pytest.raises(ApiError):
        forks.lineage(st.host, st.actor, other)


@pytest.mark.parametrize("body,code", [
    ({"overrides": {"base": "eighty"}}, None),
    ({"overrides": {"verified": 1}}, "unknown_slot"),
    ({"inputs": {"goal": 6.5}}, None),
    ({"inputs": {"deadline": 1}}, "unknown_input"),
    ({"budget": 5}, "unsupported_override"),
    ({"skill": "other@2"}, "unsupported_override"),
    ({"observations": [{"id": "x", "kind": "sample"}]}, None),
])
def test_an_invalid_override_is_refused_before_anything_is_written(seven, body, code):
    st, rid = seven.st, seven.rid
    before = counts(st)
    with pytest.raises(ApiError) as e:
        runs.fork_preview(st.host, st.actor, rid, dict(body, round=6))
    assert e.value.status in (400, 422) and (code is None or e.value.code == code)
    assert counts(st) == before
    assert st.r(lambda db: db.execute("SELECT count(*) FROM fork_preview").fetchone()[0]) == 0


def sealed(view):
    """A Round view without the live run head (status, reached iterations) and the nodes outside the Loop."""
    loop = view["loop"]
    return {"round": view["round"], "iteration": view["iteration"],
            "nodes": {k: v for k, v in view["nodes"].items() if k != "End"}, "loop": loop}


def test_a_pinned_history_cursor_stays_fixed_while_the_held_parent_advances_until_followed():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    st = d.st
    try:
        plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
            {"id": "b4", "kind": "break", "site": "Tune/Engineer", "round": 4}]})["plan"]
        rid = st.launch(d.parent["revision"], d.inputs(130), mode="debug", plan=plan)
        assert st.run(rid)["gate"]["round"] == 4
        page = runs.events(st.host, st.actor, rid)
        cursor = page[-1]["cursor"]
        views = [sealed(runs.round_view(st.host, st.actor, rid, n)) for n in (1, 2, 3)]
        g = st.run(rid)["gate"]
        asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": g["gate"]}))
        st.drive(rid)
        assert end(st, rid)[0] == "completed"
        assert [e for e in runs.events(st.host, st.actor, rid) if e["cursor"] <= cursor] == page
        assert [sealed(runs.round_view(st.host, st.actor, rid, n)) for n in (1, 2, 3)] == views
        follow = runs.events(st.host, st.actor, rid, after=cursor)
        assert follow and min(e["cursor"] for e in follow) > cursor and {e["round"] for e in follow} >= {4, 7}
    finally:
        st.close()


def test_fork_before_r6_unchanged_reexecutes_r6_and_r7_with_fresh_operations_and_separate_usage(seven):
    st, rid = seven.st, seven.rid
    parent_ops = check_ops(st, rid)
    parent_charged = runs.usage(st.host, st.actor, rid)["budget"]["activations"]["used"]
    p, child = seven.fork(rid, "dbg-03", round=6)
    assert end(st, child) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert [x[1] for n, x in sorted(outer_values(st, child).items()) if n >= 6] == [76, 69]
    mine = check_ops(st, child)
    assert sorted({k[0] for k in mine}) == [6, 7] and own_rounds(st, child) == [6, 7]
    assert set(mine.values()).isdisjoint(parent_ops.values())
    assert len(mine) == len([k for k in parent_ops if k[0] >= 6]) == 6
    lin = forks.lineage(st.host, st.actor, child)
    assert lin["inherited"]["rounds"] == [1, 2, 3, 4, 5] and lin["fresh"]["rounds"] == [6, 7]
    assert lin["inherited"]["activations"] == p["budget"]["inherited"] < parent_charged
    assert lin["fresh"]["activations"] == runs.usage(st.host, st.actor, child)["budget"]["activations"]["used"]
    assert lin["fresh"]["activations"] == parent_charged - lin["inherited"]["activations"]
    assert runs.usage(st.host, st.actor, rid)["budget"]["activations"]["used"] == parent_charged
    assert counts(st)[4] == 0


# ---------------------------------------------------------------- fork after R6 with goal 68 (DBG-04, DBG-30)
def test_fork_after_r6_with_goal_68_runs_only_r7_and_requests_a_repeat_forced_to_budget_exhausted(seven):
    st, rid = seven.st, seven.rid
    p, child = seven.fork(rid, "dbg-04", side="after", round=6, inputs={"goal": 68})
    assert (p["selected"], p["round"], p["slots"], p["reused"]["rounds"]) == (6, 7, {"base": 76}, [1, 2, 3, 4, 5, 6])
    assert end(st, child) == ("partial", "budget_exhausted", {"verified": 69, "saved": 7})
    assert own_rounds(st, child) == [7]
    exits = [e for e in st.events(child) if e["run"] == child and e["kind"] == "exit"]
    assert [(e["round"], e["outcome"]) for e in exits] == [(7, "budget_exhausted")]
    assert "iteration 8 of at most 7" in exits[0]["note"]
    assert not [e for e in st.events(child) if (e["round"] or 0) > 7]
    c = forks.diff(st.host, st.actor, child)
    assert [r["round"] for r in c["rounds"]] == [1, 2, 3, 4, 5, 6, 7]
    assert [r["missing"] for r in c["rounds"]] == [None] * 7
    assert all(s["inherited"] and not s["changed"] for r in c["rounds"][:6] for s in r["steps"])
    assert c["firstChange"] == {"round": 7, "node": "Target", "port": "right", "source": 70, "fork": 68}
    assert next(s for s in c["rounds"][6]["steps"] if s["node"] == "Met")["outcome"] == ["true", "false"]
    src, frk = c["ends"]["source"], c["ends"]["fork"]
    assert (src["requested"], src["forced"], src["exitReason"]) == ("target_met", False, "target_met")
    assert (frk["requested"], frk["forced"], frk["exitReason"]) == ("repeat", True, "budget_exhausted")
    assert src["outputs"]["outputs"]["verified"] == frk["outputs"]["outputs"]["verified"] == 69


# ---------------------------------------------------------------- entries (DBG-05, DBG-06, DBG-07, BRK-06)
def test_fork_before_r1_has_an_empty_prefix_and_reruns_all_seven_rounds(seven):
    st, rid = seven.st, seven.rid
    p, child = seven.fork(rid, "dbg-05", round=1)
    assert p["reused"] == {"rounds": [], "activations": 0} and p["slots"] == {"base": 130}
    assert end(st, child) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert own_rounds(st, child) == [1, 2, 3, 4, 5, 6, 7]
    assert forks.lineage(st.host, st.actor, child)["inherited"]["rounds"] == []
    assert gain_notes(st, child, 6) == gain_notes(st, rid, 6)


def test_after_the_terminal_round_there_is_no_continuation_only_its_start_and_nothing_is_queued(seven):
    st, rid = seven.st, seven.rid
    before = counts(st)
    out = runs.fork_preview(st.host, st.actor, rid, {"side": "after", "round": 7})
    assert out["available"] is False and out["reason"] == "terminal_round" and "token" not in out
    assert out["offer"] == {"side": "before", "round": 7, "repeats": {"rounds": [7], "invocations": 1}}
    assert counts(st) == before
    assert st.r(lambda db: db.execute("SELECT count(*) FROM fork_preview").fetchone()[0]) == 0


def test_an_inner_selection_offers_the_enclosing_outer_entry_and_two_confirmations_make_one_branch(seven):
    st, rid = seven.st, seven.rid
    r6 = next(c[1] for c in calls_of(st, rid) if c[0] == 6)
    before = counts(st)
    out = runs.fork_preview(st.host, st.actor, rid, {"select": {"run": r6, "round": 2}})
    assert out["available"] is False and out["reason"] == "inner_selection" and "token" not in out
    assert out["offer"] == {"side": "before", "round": 6, "repeats": {"rounds": [6, 7], "invocations": 2}}
    assert counts(st) == before
    p = runs.fork_preview(st.host, st.actor, rid, {"side": "before", "round": out["offer"]["round"]})
    first = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "brk-06"})
    again = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "brk-06"})
    assert first["run"] == again["run"]
    with pytest.raises(ApiError) as e:
        runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "brk-06-other"})
    assert e.value.code == "preview_consumed"
    st.drive(first["run"])
    child = first["run"]
    assert st.r(lambda db: db.execute("SELECT count(*) FROM branch_origin WHERE parent_run=?", (rid,)).fetchone()[0]) == 1
    assert sorted(k for k in check_ops(st, child) if k[0] == 6) == [(6, 1), (6, 2), (6, 3), (6, 4), (6, 5)]
    assert end(st, child) == ("completed", "target_met", {"verified": 69, "saved": 7})
    assert counts(st)[4] == 0


# ---------------------------------------------------------------- one local Round and a goal from R6 (DBG-08, DBG-09)
def test_one_local_round_rejects_79_against_80_and_publishes_round_exhausted_without_a_parent_comparison():
    d = Diag({**SEVEN, 6: [76]}, local=1)
    try:
        st = d.st
        rid = d.launch(130)
        assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
        sim = {"id": "sim-6-1", "kind": "sample", "body": {"outer": 6, "round": 1, "us": 79}}
        _p, child = d.fork(rid, "dbg-08", round=6, observations=[sim])
        assert end(st, child) == ("partial", "round_exhausted", {"verified": 80, "saved": 0})
        assert gain_notes(st, child, 6) == ["rejected 79 against 80: 5/4 % gain, minimum 3 %"]
        assert [c[2:] for c in calls_of(st, child)] == [("partial", "budget_exhausted")]
        assert not [e for e in st.events(child) if e["run"] == child and e["node"] in ("Target", "Met")]
    finally:
        st.close()


def test_a_goal_of_85_from_r6_leaves_earlier_comparisons_and_the_first_new_one_uses_85(seven):
    st, rid = seven.st, seven.rid
    parent_targets = [e for e in st.events(rid) if e["node"] == "Target"]
    p, child = seven.fork(rid, "dbg-09", round=6, inputs={"goal": 85})
    assert p["wholeRun"]["round"] == 1 and p["wholeRun"]["repeats"]["rounds"] == [1, 2, 3, 4, 5, 6, 7]
    assert end(st, child) == ("completed", "target_met", {"verified": 76, "saved": 4})
    targets = [e for e in st.events(child) if e["run"] == child and e["node"] == "Target"]
    assert [e["round"] for e in targets] == [6] and forks._inputs(st.host, child, targets[0]["op"])["right"] == 85
    assert [forks._inputs(st.host, rid, e["op"])["right"] for e in parent_targets] == [70] * 7
    assert [e for e in st.events(rid) if e["node"] == "Target"] == parent_targets


# ---------------------------------------------------------------- the three-level composition fixture (K)
def k_tree(st, rid):
    """[(outer Round, Round invocation, status, exit, [(local Round, candidate invocation, Measure note)])]: the Round
    Agent measures the patch its candidate returned with the trusted task."""
    out = []
    for outer, r, status, reason in calls_of(st, rid):
        kids = []
        for local, c, _s, _x in calls_of(st, r):
            kids.append((local, c, [t for n, _, _, t in steps(st, rid, r, "Measure") if n == local]))
        out.append((outer, r, status, reason, kids))
    return out


def leaf_dispatches(st, rid):
    """[(invocation, node, inputs digest, state)] of every provider dispatch of the tree (recorded on its root), in
    dispatch order."""
    return st.r(lambda db: [(r[0].split(":")[0], r[0].rsplit(":", 1)[-1], r[1], r[2]) for r in db.execute(
        "SELECT op_id, inputs_digest, state FROM dispatch_record WHERE run_id=? ORDER BY recorded_seq", (rid,))])


def by_data(st, rid, run=None):
    """{(data id, iteration): version} of one invocation of the tree."""
    return {(v["data"], v["iteration"]): v for v in runs.data(st.host, st.actor, rid, run)["versions"]}


def test_k_runs_two_outer_rounds_three_local_rounds_and_three_candidate_calls_to_69(two):
    st = two.st
    rid = two.launch(100)
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    tree = k_tree(st, rid)
    assert [(o, s, x) for o, _r, s, x, _k in tree] == [(1, "completed", "accepted"), (2, "completed", "accepted")]
    # the second outer call starts its own local Loop at Round 1
    assert [[(n, notes) for n, _c, notes in kids] for *_x, kids in tree] == [
        [(1, ["99 us at R1.1 for layout@1.1"]), (2, ["76 us at R1.2 for spill@1.2"])],
        [(1, ["69 us at R2.1 for sync@2.1"])]]
    ids = [rid] + [r for _o, r, *_x in tree] + [c for *_x, kids in tree for _n, c, _t in kids]
    assert len(set(ids)) == 6 == len(runs._tree(st.host, rid))
    # exact nesting: one root, two Round invocations under it, three Candidate invocations under them
    with st.host.db.read() as s:
        from backend.app.models import WfRun
        rows = {r.id: r for r in s.query(WfRun).filter(WfRun.id.in_(ids))}
    assert [rows[i].depth for i in ids] == [1, 2, 2, 3, 3, 3]
    assert [rows[i].parent_id for i in ids[1:3]] == [rid, rid]
    assert [rows[c].parent_id for *_x, kids in tree for _n, c, _t in kids] == [tree[0][1], tree[0][1], tree[1][1]]
    assert [rows[i].wf_id.split("@")[0] for i in ids] == [rows[ids[0]].wf_id.split("@")[0]] + \
        [rows[ids[1]].wf_id.split("@")[0]] * 2 + [rows[ids[3]].wf_id.split("@")[0]] * 3
    # the straight-line candidate has no Round of its own; each calls the two leaf Agents once
    assert {e["round"] for c in ids[3:] for e in st.events(rid) if e["run"] == c} == {0}
    leaves = leaf_dispatches(st, rid)
    assert [(r, n, x) for r, n, _d, x in leaves] == [(c, n, "succeeded") for c in ids[3:] for n in ("Analyst", "Engineer")]
    plans = [(by_data(st, rid, c)[("plan", 0)]["value"], by_data(st, rid, c)[("patch", 0)]["value"]) for c in ids[3:]]
    assert plans == [("layout", "layout@1.1"), ("spill", "spill@1.2"), ("sync", "sync@2.1")]
    # only the plan and the patch cross the candidate's return; the Round measures exactly the returned patch
    for (_o, r, *_x, kids) in tree:
        local = by_data(st, rid, r)
        for n, c, _t in kids:
            assert local[("patch", n)]["value"] == by_data(st, rid, c)[("patch", 0)]["value"]
            assert local[("patch", n)]["producer"]["source"] == "call"
        assert {d for d, _i in local} >= {"plan", "patch"} and "attempt" not in {d for d, _i in local}
    # input versions of the leaves: the Candidate's run inputs carry the caller's base and both Rounds
    c3 = by_data(st, rid, ids[5])
    assert (c3[("base", 0)]["value"], c3[("outer", 0)]["value"], c3[("attempt", 0)]["value"]) == (76, 2, 1)
    # input versions across the boundary: R1 starts from the run input, R2 from R1's verified return
    root = by_data(st, rid)
    assert root[("base", 1)]["producer"]["from"] == {"data": "baseline", "version": root[("baseline", 0)]["id"]}
    assert root[("base", 2)]["producer"]["from"] == {"data": "e_verified", "version": root[("e_verified", 1)]["id"]}
    assert (root[("e_verified", 1)]["value"], root[("e_saved", 1)]["value"]) == (76, 24)
    assert root[("e_verified", 1)]["producer"]["source"] == "call"
    r1, r2 = tree[0][1], tree[1][1]
    assert by_data(st, rid, r1)[("base", 0)]["value"] == 100 and by_data(st, rid, r2)[("base", 0)]["value"] == 76
    # the parent comparisons read 76 / 70 then 69 / 70: one effective repeat, then target_met
    targets = [e for e in st.events(rid) if e["run"] == rid and e["node"] == "Target"]
    assert [(forks._inputs(st.host, rid, e["op"])["left"], forks._inputs(st.host, rid, e["op"])["right"])
            for e in targets] == [(76, 70), (69, 70)]
    assert [e["outcome"] for e in st.events(rid) if e["run"] == rid and e["node"] == "Met" and e["kind"] == "node"] \
        == ["false", "true"]
    assert [e["kind"] for e in st.events(rid) if e["run"] == rid and e["kind"] in ("repeat", "exit")] == ["repeat", "exit"]


def test_k_a_rejected_99_commits_100_and_0_the_next_local_round_checks_against_100_and_the_parent_never_reads_99(two):
    st = two.st
    rid = two.launch(100)
    r1 = k_tree(st, rid)[0][1]
    checks = [e for e in st.events(rid) if e["run"] == r1 and e["node"] == "Check"]
    assert [e["note"] for e in checks] == ["rejected 99 against 100: 1 % gain, minimum 3 %",
                                           "accepted 76 against 100: 24 % gain, minimum 3 %"]
    local = by_data(st, rid, r1)
    assert (local[("c_verified", 1)]["value"], local[("c_saved", 1)]["value"]) == (100, 0)
    assert [forks._inputs(st.host, r1, e["op"])["base"] for e in checks] == [100, 100]
    assert 99 not in [v["value"] for v in runs.data(st.host, st.actor, rid)["versions"]]


def test_k_both_local_round_one_entries_stay_individually_addressable_after_a_restart(two):
    st = two.st
    rid = two.launch(100)
    r1, r2 = [r for _o, r, *_x in k_tree(st, rid)]
    before = [sealed(runs.round_view(st.host, st.actor, rid, 1, invocation=r)) for r in (r1, r2)]
    st.restart()
    after = [sealed(runs.round_view(st.host, st.actor, rid, 1, invocation=r)) for r in (r1, r2)]
    assert after == before and after[0] != after[1]
    assert [a["loop"] for a in after] == ["Build", "Build"]


@pytest.mark.parametrize("second,first_note", [(98, "rejected 98 against 100: 2 % gain, minimum 3 %")])
def test_k_two_rejected_local_rounds_return_partial_100_0_and_the_parent_exits_round_exhausted(second, first_note):
    d = Diag({1: [99, second], 2: [69]}, outer=2, local=2, levels=3)
    st = d.st
    try:
        rid = d.launch(100)
        assert end(st, rid) == ("partial", "round_exhausted", {"verified": 100, "saved": 0})
        tree = k_tree(st, rid)
        assert [(o, s, x) for o, _r, s, x, _k in tree] == [(1, "partial", "budget_exhausted")]
        r1 = tree[0][1]
        assert [e["note"] for e in st.events(rid) if e["run"] == r1 and e["node"] == "Check"][-1] == first_note
        exits = [e for e in st.events(rid) if e["run"] == r1 and e["kind"] == "exit"]
        assert [e["outcome"] for e in exits] == ["budget_exhausted"] and "iteration 3 of at most 2" in exits[0]["note"]
        assert not [e for e in st.events(rid) if e["run"] == rid and e["node"] in ("Target", "Met")]
        assert ("met", 1) not in by_data(st, rid) and not [e for e in st.events(rid) if e["run"] == rid and e["round"] == 2]
    finally:
        st.close()


def test_k_goal_76_stops_after_one_round_and_goal_68_exhausts_the_outer_loop_at_69(two):
    st = two.st
    a = two.launch(100, goal=76)
    assert end(st, a) == ("completed", "target_met", {"verified": 76, "saved": 24})
    assert [o for o, *_x in k_tree(st, a)] == [1]
    b = two.launch(100, goal=68)
    assert end(st, b) == ("partial", "budget_exhausted", {"verified": 69, "saved": 7})
    assert [(o, s) for o, _r, s, *_x in k_tree(st, b)] == [(1, "completed"), (2, "completed")]
    assert not [e for e in st.events(b) if (e["round"] or 0) > 2 and e["run"] == b]
    ex = [e for e in st.events(b) if e["run"] == b and e["kind"] == "exit"]
    assert [e["outcome"] for e in ex] == ["budget_exhausted"] and "iteration 3 of at most 2" in ex[0]["note"]
    # the same goal change as a fork of a goal-70 run before Round 1: the diff names the goal and the route
    base = two.launch(100)
    _p, fb = two.fork(base, "trc-05", round=1, inputs={"goal": 68})
    assert end(st, fb) == ("partial", "budget_exhausted", {"verified": 69, "saved": 7})
    c = forks.diff(st.host, st.actor, fb)
    assert c["firstChange"] == {"round": 1, "node": "Target", "port": "right", "source": 70, "fork": 68}
    assert next(s for s in c["rounds"][1]["steps"] if s["node"] == "Met")["outcome"] == ["true", "false"]
    assert (c["ends"]["source"]["requested"], c["ends"]["fork"]["requested"], c["ends"]["fork"]["forced"]) == \
        ("target_met", "repeat", True)
    assert [r["round"] for r in c["rounds"]] == [1, 2]


def test_k_a_missing_feedback_mapping_fails_validation(two):
    st = two.st
    g = parent_graph(two.child, 2)
    g["nodes"]["Tune"]["slots"]["base"]["feedback"] = {}
    v = st.validate(st.draft("workflow", "NoFeedback", g))
    assert v["valid"] is False and v["diagnostics"]
    with pytest.raises(ApiError):
        st.freeze(st.draft("workflow", "NoFeedback2", g))
