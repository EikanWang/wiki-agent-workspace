"""Kernel performance optimization (tasks P01-P03) built by hand in an empty project from the installed perf pack, run
on the reused engine against the synthetic observations (`tests/fixtures/studio/perf-observations.json`, a copy of
the V15.4 fixture).

The graph below is the S4P table drawn node by node through the ordinary service (`studio_support.Studio`): Loop
max 6, nine Branch / Merge pairs and a final route Branch. Approvals come from the reviewer principal through the
ordinary reply path; provider merges are external events delivered to the Observe wait after the operator records
the provider's state. The oracles (100 -> 76 -> 69, opt-1 / opt-2, 31 %) are the specification's; nothing in the
pack knows them."""
import asyncio
import datetime as dt
import json
from fractions import Fraction
from pathlib import Path

import pytest
import yaml

from backend.app.errors import ApiError
from backend.app.studio import observations, runs, service
from backend.app.studio.impls import perf as perfpack
from backend.app.workflows.adapters import Adapters

from studio_support import Studio

FIX = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "studio" / "perf-observations.json").read_text())
SRC, ENV = FIX["source"], FIX["environment"]
REVIEWER = service.REVIEWER
SETUP = {"providerAccount": SRC["providerAccount"], "repositoryId": SRC["repositoryId"], "name": SRC["name"],
         "branch": SRC["branch"], "device": ENV["device"], "configuration": ENV["configuration"],
         "build": ENV["build"], "driver": ENV["driver"], "runtime": ENV["runtime"], "original": "b0",
         "verified": "b0", "workloads": FIX["workloads"], "target": "T", "guard": "G", "goal": 70,
         "minPredicted": 3, "minMeasured": 3, "maxGuard": 2, "slots": 4, "deadlineSeconds": 86400}
HEADS = {"b0/spill": "h1", "m1/sync": "h2", "b0/sync": "h1s"}
PROVIDER = {p["pr"]: p for p in FIX["providerObservations"]}


def measurement(id_, commit, phase, T, G=200, correct=True, sample_set=None):
    return {"id": id_, "kind": "measurement",
            "body": {"commit": commit, "phase": phase, "T": T, "G": G, "correct": correct,
                     **({"sampleSet": sample_set} if sample_set else {})}}


def fixture_rows():
    rows = [{"id": f"profile-{p['commit']}", "kind": "profile", "body": p} for p in FIX["profiles"]]
    rows += [{"id": m["id"], "kind": "measurement", "body": {k: v for k, v in m.items() if k != "id"}}
             for m in FIX["measurements"]]
    # the fresh baseline-phase observation of m1 after its promotion (Round 2 reprofiles the merged commit)
    rows.append(measurement("read-m1-baseline", "m1", "baseline", [75, 76, 77]))
    return rows


class Perf:
    def __init__(self, st: Studio):
        self.st = st
        st.w(service.install_packs, st.actor, ["perf"])
        self.n = 0

    def observe(self, rows):
        if any(r["kind"] == "fault" for r in rows):
            self.st.host.test_faults = True  # recorded test faults act only on a store with the test-only flag
        return self.st.w(observations.add_observations, self.st.actor, self.st.project,
                         {"rows": rows, "requestId": self.st.key("obs")})

    def fixture(self):
        return self.observe(fixture_rows())

    def agent(self, role, meta=None, settings=None):
        st = self.st
        self.n += 1
        fm = {"name": f"perf-{role}-{self.n}", "description": f"The {role} role.", "role": role, **(meta or {})}
        text = "---\n" + yaml.safe_dump(fm, sort_keys=False) + "---\n# " + role + "\n"
        sk = st.skill(f"perf.{role} skill {self.n}", text)
        mo = st.model(f"perf.{role} model {self.n}", settings or {}, provider="provider.perf-double@1")
        if role == "propose":
            ins, outs = {"evidence": "ProfileRef"}, {"proposals": "PlanBatch"}
        else:
            ins, outs = {"reservation": "ReservationRef"}, {"candidate": "CandidateRef"}
        ag = st.component("agent", f"perf.{role} {self.n}", {
            "interface": {"inputs": ins, "outputs": outs, "outcomes": {"done": list(outs)}},
            "instructions": f"You are perf.{role}.", "model": mo["revision"], "skill": sk["revision"], "tools": [],
            "policy": None})
        return ag["revision"]

    def agents(self, propose=None, heads=None):
        return {"propose": self.agent("propose", propose), "implement": self.agent("implement",
                                                                                     {"heads": heads or HEADS})}

    def workflow(self, a, limit=6, name="Perf"):
        return self.st.freeze(self.st.draft("workflow", name, graph(a, limit)))

    def launch(self, wf, **over):
        setup = {**SETUP, **over}
        return self.st.launch(wf["revision"], {"initial": self.st.input("initial", "PerfState",
                                                                        {"setup": setup, "ref": None})})

    # ------------------------------------------------------------ the outside world
    def wait(self, rid, node):
        ws = [w for w in runs.waits(self.st.host, self.st.actor, rid) if w["node"] == node]
        assert len(ws) == 1, (node, runs.waits(self.st.host, self.st.actor, rid), self.st.run(rid))
        return ws[0]

    def review(self, rid, value=True, actor=REVIEWER, key=None):
        w = self.wait(rid, "Review")
        return asyncio.run(runs.reply(self.st.host, actor, rid, {"wait": w["wait"], "value": value,
                                                                 "requestId": key or self.st.key("rv")}))

    def pr_row(self, pr, state, **body):
        """The provider's reported state of an optimization pull request (an observation row)."""
        row = {"repositoryId": SRC["repositoryId"], "branch": SRC["branch"], "pr": pr, "state": state, **body}
        return {"id": f"{pr}-{state}-{self.st.key('s')}", "kind": "pull_request", "body": row}

    def pr_state(self, pr, state, **body):
        """The operator records the provider's reported state of an optimization pull request."""
        self.observe([self.pr_row(pr, state, **body)])

    def merge_row(self, pr, **over):
        p = {**PROVIDER[pr], **over}
        return self.pr_row(pr, "merged", base=p["base"], head=p["head"], mergeCommit=p["mergeCommit"],
                           checkSequence=p["checkSequence"], mergeSequence=p["mergeSequence"])

    def merge(self, pr, **over):
        self.observe([self.merge_row(pr, **over)])

    def deliver(self, rid, pr, delivery, rows=None):
        """The provider's notification through the operator's delivery inbox (with the rows it reports, if any)."""
        return asyncio.run(runs.deliver(self.st.host, self.st.actor, self.st.project, {
            "run": rid, "event": "pull_request.state_changed", "deliveryId": delivery,
            "payload": {"providerAccount": SRC["providerAccount"], "repositoryId": SRC["repositoryId"],
                        "optimizationPrId": pr},
            **({"observations": rows} if rows else {}), "requestId": self.st.key("dl")}))

    def merged(self, rid, pr, delivery=None, **over):
        self.merge(pr, **over)
        return self.deliver(rid, pr, delivery or f"d-{pr}")

    def state(self, rid):
        """The newest sealed history record of a run."""
        rows = self.st.r(lambda db: db.execute(
            "SELECT body FROM local_artifact WHERE run_id=? AND kind='perf_state' ORDER BY seq DESC LIMIT 1",
            (rid,)).fetchall())
        return json.loads(rows[0][0]) if rows else None


def agent(rev, ins, outs, nxt):
    return {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def task(ref, ins, outs, nxt):
    return {"kind": "task", "handler": ref, "in": ins, "out": outs, "next": {"done": {"node": nxt}}}


def branch(selector, case, routes):
    return {"kind": "branch", "in": {"selector": selector}, "out": {"selected": case},
            "next": {k: ({"node": v} if isinstance(v, str) else v) for k, v in routes.items()}}


def merge(of, cases, out, nxt):
    return {"kind": "merge", "branch": of, "cases": cases, "out": out, "next": {"done": {"node": nxt}}}


EXITS = ("target_met", "no_candidate", "experiment_budget_exhausted", "budget_exhausted")


def graph(a, limit=6):
    """The S4P table, node by node."""
    data = {"round": "Iteration", "current": "PerfState", "st_mode": "PerfMode", "c_mode": "Text",
            "p_state": "PerfState", "p_ready": "Boolean", "p_evidence": "ProfileRef", "c_ready": "Text",
            "pr_proposals": "PlanBatch", "s_state": "PerfState", "s_selected": "Boolean",
            "s_reservation": "ReservationRef", "c_selected": "Text", "i_candidate": "CandidateRef",
            "a_state": "PerfState", "chosen": "PerfState", "profiled": "PerfState", "prepared": "PerfState",
            "k_ready": "Boolean", "c_check": "Text", "v_state": "PerfState", "v_proceed": "Boolean",
            "v_create": "Boolean", "c_proceed": "Text", "c_create": "Text", "l_state": "PerfState",
            "paired": "PerfState", "ip_review": "Boolean", "ip_ticket": "Text", "ip_account": "Text",
            "ip_repository": "Text", "ip_pr": "Text", "ip_deadline": "Number", "c_review": "Text", "rv_state": "PerfState",
            "rv_proceed": "Boolean", "reviewed": "PerfState", "reviewed_proceed": "Boolean", "c_reviewed": "Text",
            "ob_state": "PerfState", "ob_merged": "Boolean", "c_merged": "Text", "vf_state": "PerfState",
            "verified": "PerfState", "observed": "PerfState", "gated": "PerfState", "result": "PerfState",
            "r_state": "PerfState", "r_route": "PerfRoute", "c_route": "Text", "stop_review": "Text",
            "stop_merge": "Text"}
    nodes = {
        "Start": task("perf.start@1", {"state": "current", "round": "round"}, {"mode": "st_mode"}, "Mode"),
        "Mode": branch("st_mode", "c_mode", {"profile": "Profile", "validate": "Prepared"}),
        "Profile": task("perf.profile@1", {"state": "current"}, {"state": "p_state", "ready": "p_ready",
                                                                 "evidence": "p_evidence"}, "Ready"),
        "Ready": branch("p_ready", "c_ready", {"true": "Propose", "false": "Profiled"}),
        "Propose": agent(a["propose"], {"evidence": "p_evidence"}, {"proposals": "pr_proposals"}, "Select"),
        "Select": task("perf.select@1", {"state": "p_state", "proposals": "pr_proposals"},
                       {"state": "s_state", "selected": "s_selected", "reservation": "s_reservation"}, "Selected"),
        "Selected": branch("s_selected", "c_selected", {"true": "Implement", "false": "Chosen"}),
        "Implement": agent(a["implement"], {"reservation": "s_reservation"}, {"candidate": "i_candidate"}, "Attach"),
        "Attach": task("perf.attach@1", {"state": "s_state", "candidate": "i_candidate"}, {"state": "a_state"},
                       "Chosen"),
        "Chosen": merge("Selected", {"true": {"state": "a_state"}, "false": {"state": "s_state"}},
                        {"state": "chosen"}, "Profiled"),
        "Profiled": merge("Ready", {"true": {"state": "chosen"}, "false": {"state": "p_state"}},
                          {"state": "profiled"}, "Prepared"),
        "Prepared": merge("Mode", {"profile": {"state": "profiled"}, "validate": {"state": "current"}},
                          {"state": "prepared"}, "Check"),
        "Check": task("perf.check@1", {"state": "prepared"}, {"ready": "k_ready"}, "CheckReady"),
        "CheckReady": branch("k_ready", "c_check", {"true": "Validate", "false": "RoundResult"}),
        "Validate": task("perf.validate@1", {"state": "prepared"},
                         {"state": "v_state", "proceed": "v_proceed", "create": "v_create"}, "Proceed"),
        "Proceed": branch("v_proceed", "c_proceed", {"true": "Create", "false": "Gated"}),
        "Create": branch("v_create", "c_create", {"true": "Link", "false": "Paired"}),
        "Link": task("perf.link@1", {"state": "v_state"}, {"state": "l_state"}, "Paired"),
        "Paired": merge("Create", {"true": {"state": "l_state"}, "false": {"state": "v_state"}},
                        {"state": "paired"}, "Inspect"),
        "Inspect": task("perf.inspect@1", {"state": "paired"},
                        {"review": "ip_review", "ticket": "ip_ticket", "account": "ip_account",
                         "repository": "ip_repository", "pr": "ip_pr", "deadline": "ip_deadline"}, "NeedReview"),
        "NeedReview": branch("ip_review", "c_review", {"true": "Review", "false": "Reviewed"}),
        "Review": {"kind": "wait", "handler": "perf.review@1", "in": {"state": "paired", "ticket": "ip_ticket", "deadline": "ip_deadline"},
                   "out": {"state": "rv_state", "proceed": "rv_proceed"},
                   "next": {"approved": {"node": "Reviewed"}, "timeout": {"node": "ReviewTimeout"}}},
        "ReviewTimeout": {"kind": "task", "handler": "perf.stop@1",
                          "in": {"state": "paired", "reason": "review_timeout"}, "out": {"reason": "stop_review"},
                          "next": {}},
        "Reviewed": merge("NeedReview", {"true": {"state": "rv_state", "proceed": "rv_proceed"},
                                         "false": {"state": "paired", "proceed": "yes"}},
                          {"state": "reviewed", "proceed": "reviewed_proceed"}, "ReviewedProceed"),
        "ReviewedProceed": branch("reviewed_proceed", "c_reviewed", {"true": "Observe", "false": "Observed"}),
        "Observe": {"kind": "wait", "handler": "perf.observe@1",
                    "in": {"state": "reviewed", "account": "ip_account", "repository": "ip_repository",
                           "pr": "ip_pr", "deadline": "ip_deadline"},
                    "out": {"state": "ob_state", "merged": "ob_merged"},
                    "next": {"observed": {"node": "Merged"}, "timeout": {"node": "MergeTimeout"}}},
        "MergeTimeout": {"kind": "task", "handler": "perf.stop@1",
                         "in": {"state": "reviewed", "reason": "merge_timeout"}, "out": {"reason": "stop_merge"},
                         "next": {}},
        "Merged": branch("ob_merged", "c_merged", {"true": "Verify", "false": "Verified"}),
        "Verify": task("perf.verify@1", {"state": "ob_state"}, {"state": "vf_state"}, "Verified"),
        "Verified": merge("Merged", {"true": {"state": "vf_state"}, "false": {"state": "ob_state"}},
                          {"state": "verified"}, "Observed"),
        "Observed": merge("ReviewedProceed", {"true": {"state": "verified"}, "false": {"state": "reviewed"}},
                          {"state": "observed"}, "Gated"),
        "Gated": merge("Proceed", {"true": {"state": "observed"}, "false": {"state": "v_state"}},
                       {"state": "gated"}, "RoundResult"),
        "RoundResult": merge("CheckReady", {"true": {"state": "gated"}, "false": {"state": "prepared"}},
                             {"state": "result"}, "Resolve"),
        "Resolve": task("perf.resolve@1", {"state": "result"}, {"state": "r_state", "route": "r_route"}, "Route"),
        "Route": branch("r_route", "c_route", {"repeat": {"repeat": "Start"},
                                               **{e: {"exit": e} for e in EXITS[:3]}}),
    }
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Loop", "returns": ["completed", "partial"],
        "data": {"initial": {"type": "PerfState", "input": "initial"}, "yes": {"type": "Boolean", "literal": True},
                 "review_timeout": {"type": "Text", "literal": "review_timeout"},
                 "merge_timeout": {"type": "Text", "literal": "merge_timeout"},
                 "final": {"type": "PerfState"}, "why": {"type": "ExitReason"},
                 "report": {"type": "PerfReport"}},
        "nodes": {
            "Loop": {"kind": "loop", "entry": "Start", "maxIterations": limit, "iteration": "round",
                     "slots": {"state": {"initial": "initial", "current": "current",
                                         "feedback": {"Start": "r_state"}}},
                     "data": {k: {"type": t} for k, t in data.items()}, "nodes": nodes,
                     "publish": {e: {"state": "r_state"} for e in EXITS},
                     "out": {"state": "final", "reason": "why"}, "next": {e: "Finish" for e in EXITS}},
            "Finish": {"kind": "end", "handler": "perf.finish@1", "in": {"state": "final", "reason": "why"},
                       "out": {"report": "report"}},
        }}


class Clock:
    """The run clock of the tests that need a deadline to pass (the adapters' clock of every run of the host)."""

    def __init__(self):
        self.t = dt.datetime.now(dt.timezone.utc)

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += dt.timedelta(seconds=seconds)


def use_clock(st, clock):
    h = st.host
    h.adapters = lambda: Adapters(mode="fixture", model=h.model, label="studio local", world=h.world, clock=clock)


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


@pytest.fixture
def pf(st):
    p = Perf(st)
    p.fixture()
    return p


def evs(st, rid):
    return st.events(rid)


def trail(st, rid):
    """(round, node, outcome, note) of every committed step."""
    return [(e["round"], e["node"], e["outcome"], e.get("note") or "") for e in evs(st, rid)]


def notes(st, rid, node):
    return [(e["round"], e.get("note") or "") for e in evs(st, rid) if e["node"] == node and e["kind"] in ("node", "resume")]


def report(st, rid):
    return st.outputs(rid)["report"]


def receipts(st):
    return [json.loads(b) for (b,) in st.r(lambda db: db.execute("SELECT body FROM merge_receipt ORDER BY seq").fetchall())]


def prs(st, rid):
    return [(r["body"]["kind"], r["body"]["pr"]) for r in st.host.world.sink.records([rid])]


def gate_inputs(st, rid):
    r = st.run(rid)
    return runs._node_inputs(st.host, st.host.engine.load(r["gate"]["run"]))


def cont(st, rid):
    g = st.run(rid)["gate"]
    return asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": g["gate"]}))


def plan(st, *rules):
    return runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": f"b{i}", "kind": "break", "site": f"Loop/{site}", "round": n} for i, (site, n) in enumerate(rules)]})["plan"]


def launch_debug(pf, wf, rules, **over):
    st = pf.st
    setup = {**SETUP, **over}
    return st.launch(wf["revision"], {"initial": st.input("initial", "PerfState", {"setup": setup, "ref": None})},
                     mode="debug", plan=plan(st, *rules))


def at(st, rid, node, rnd):
    r = st.run(rid)
    assert r["gate"] is not None and r["gate"]["site"] == f"Loop/{node}" and r["gate"]["round"] == rnd, r["gate"]
    return r


# ====================================================================== P01 / P02: the authored two-Round optimizer
def test_the_s4p_graph_validates_from_an_empty_project(st, pf):
    d = st.draft("workflow", "Perf", graph(pf.agents()))
    v = st.validate(d)
    assert v["valid"] is True and v["diagnostics"] == []


def test_p02_100_76_69_two_pairs_two_promotions_31_percent_each_merge_advances_once(st, pf):
    wf = pf.workflow(pf.agents())
    rid = launch_debug(pf, wf, [("Propose", 2)])
    assert st.run(rid)["status"] == "waiting" and pf.wait(rid, "Review")["round"] == 1
    # the worker restarts at the first Review; the same pending request is resolved once
    st.restart()
    w = pf.wait(rid, "Review")
    first = pf.review(rid, key="approve-h1")
    assert first["state"] == "won"
    again = asyncio.run(runs.reply(st.host, REVIEWER, rid, {"wait": w["wait"], "value": True,
                                                             "requestId": "approve-h1"}))
    assert again["replayed"] is True
    assert len([e for e in evs(st, rid) if e["node"] == "Review" and e["kind"] == "resume"]) == 1
    # the verified fake merge is injected twice (the same delivery, then a redelivery under a new id): one promotion
    pf.merge("opt-1")
    one = pf.deliver(rid, "opt-1", "d-opt-1")
    dup = pf.deliver(rid, "opt-1", "d-opt-1")
    other = pf.deliver(rid, "opt-1", "d-opt-1-redelivered")
    assert one["resumed"] == [rid] and not other["resumed"]
    assert dup["replayed"] is True and {k: v for k, v in dup.items() if k != "replayed"} == one
    assert len(receipts(st)) == 1
    # Round 2 is held before Propose: m1 was profiled afresh, separately from its merged-commit measurement
    at(st, rid, "Propose", 2)
    held = gate_inputs(st, rid)
    assert set(held) == {"evidence"}  # the proposal Agent receives only the narrow profile reference
    ev = held["evidence"]
    assert (ev["available"], ev["commit"], ev["pass"], ev["baselineUs"]) == (True, "m1", 1, 76)
    assert [(h["key"], h["recoverableUs"], h["predictedPercent"]) for h in ev["hotspots"]] == [("sync", 7, 9)]
    hist = pf.state(rid)
    promo = hist["promotions"][0]
    assert promo["to"] == "m1" and promo["measurement"].startswith("read-m1#")
    assert ev["measurement"].startswith("read-m1-baseline#") and ev["measurement"] != promo["measurement"]
    m1 = [m for m in hist["measurements"] if m["commit"] == "m1"]
    assert [(m["phase"], m["source"], m["T"]) for m in m1] == [("merge", "read-m1", [75, 76, 77]),
                                                              ("baseline", "read-m1-baseline", [75, 76, 77])]
    cont(st, rid)
    assert pf.wait(rid, "Review")["round"] == 2
    assert pf.review(rid)["state"] == "won"
    pf.merged(rid, "opt-2")
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("completed", "target_met")
    rep = report(st, rid)
    assert (rep["original"], rep["verified"], rep["originalUs"], rep["verifiedUs"]) == ("b0", "m2", 100, 69)
    assert rep["reductionPercent"] == 31 and rep["reservations"] == 2 and rep["rejected"] == []
    assert [(p["rootCause"], p["optimization"], p["base"], p["head"], p["disposition"]) for p in rep["pairs"]] == [
        ("rc-1", "opt-1", "b0", "h1", "promoted"), ("rc-2", "opt-2", "m1", "h2", "promoted")]
    assert [(p["round"], p["from"], p["to"], p["us"], p["pr"], p["checkSequence"], p["mergeSequence"])
            for p in rep["promotions"]] == [(1, "b0", "m1", 76, "opt-1", 10, 11), (2, "m1", "m2", 69, "opt-2", 20, 21)]
    assert [(m["commit"], m["phase"], m["target"], m["guard"]) for m in rep["measurements"]] == [
        ("b0", "baseline", 100, 200), ("h1", "candidate", 76, 200), ("m1", "merge", 76, 200),
        ("m1", "baseline", 76, 200), ("h2", "candidate", 69, 200), ("m2", "merge", 69, 200)]
    assert len({m["id"] for m in rep["measurements"]}) == 6
    # exact arithmetic: -24 %, then 7/76 of the previous value, -31 % overall
    t = {(m["commit"], m["phase"]): Fraction(m["target"]) for m in rep["measurements"]}
    assert (100 - t["m1", "merge"]) / 100 == Fraction(24, 100)
    assert (t["m1", "baseline"] - t["m2", "merge"]) / t["m1", "baseline"] == Fraction(7, 76)
    assert (100 - t["m2", "merge"]) / 100 == Fraction(31, 100)
    # root cause before optimization, each once; one merge receipt per accepted merge
    assert prs(st, rid) == [("root_cause", "rc-1"), ("optimization", "opt-1"), ("root_cause", "rc-2"),
                            ("optimization", "opt-2")]
    assert [(x["to"], x["pr"]) for x in receipts(st)] == [("m1", "opt-1"), ("m2", "opt-2")]
    assert [a["actor"] for a in pf.state(rid)["approvals"]] == [REVIEWER, REVIEWER]


def test_p01_the_measurement_gate_scores_exact_cutoffs_phases_and_identities(st, pf):
    """NATIVE/MEASURE: every score is recomputed from the recorded samples; cutoffs are inclusive and exact."""
    setup = dict(SETUP)
    base = {"target": "100", "guard": "200"}
    m = lambda T, G: {"target": perfpack.fs(perfpack.median([T, T, T])), "guard": perfpack.fs(perfpack.median([G, G, G])),  # noqa: E731
                      "correct": True}
    assert perfpack.gate(setup, base, m(97, 204)) == (True, None)
    assert perfpack.gate(setup, base, m(98, 200)) == (False, "insufficient_gain")
    assert perfpack.gate(setup, base, m(97, 205)) == (False, "guard_regression")
    assert perfpack.gate(setup, base, {**m(76, 200), "correct": False}) == (False, "incorrect")
    assert perfpack.median([99, 101, 100]) == 100 and perfpack.median([75, 77, 76]) == 76
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf, goal=76)
    pf.review(rid)
    pf.merged(rid, "opt-1")
    hist = pf.state(rid)
    v = hist["validations"][0]
    assert (v["head"], v["target"], v["guard"], v["accepted"], v["baseline"]) == (
        "h1", "76", "200", True, hist["measurements"][0]["id"])
    # one phase per commit and measurement, each with its own minted id; no real PR, repository or provider action
    assert [(m["commit"], m["phase"], m["device"], m["configuration"]) for m in hist["measurements"]] == [
        ("b0", "baseline", "fake-gpu-0", "cfg-1"), ("h1", "candidate", "fake-gpu-0", "cfg-1"),
        ("m1", "merge", "fake-gpu-0", "cfg-1")]
    assert len({m["id"] for m in hist["measurements"]}) == 3
    assert all(r["body"]["synthetic"] is True for r in st.host.world.sink.records([rid]))
    assert report(st, rid)["synthetic"] is True


def blocked(st, rid):
    r = st.run(rid)
    return r["status"], r["error"]


def stop_note(st, rid):
    return next(e.get("note") or "" for e in reversed(evs(st, rid)) if e["kind"] in ("fail", "blocked", "end", "error")
                or (e.get("outcome") or "") == "blocked")


# ====================================================================== P03: guards, rejections and policy stops
def test_p03_a_99_candidate_is_rejected_b0_kept_and_the_retained_sync_is_reserved_next(st, pf):
    """PERF-09: no pair and no promotion for the rejection; an empty supplementary pass selects the retained sync;
    replaying the second selection keeps the total at two reservations."""
    pf.observe([measurement("read-h1-99", "h1", "candidate", 99),
                {"id": "fault-rsv-2", "kind": "fault", "body": {"target": "reservation", "round": 2, "transient": 1}}])
    wf = pf.workflow(pf.agents(propose={"passes": {"b0#2": []}}))
    rid = launch_debug(pf, wf, [("Implement", 2)])
    at(st, rid, "Implement", 2)
    held = gate_inputs(st, rid)
    assert set(held) == {"reservation"}
    res = held["reservation"]
    # the b0 inventory's sync (5 us, 5 %), not the m1 provider row (7 us, 9 %)
    assert (res["reservation"], res["base"], res["plan"]["id"], res["plan"]["recoverableUs"],
            res["plan"]["predictedPercent"]) == ("rsv-2", "b0", "sync", 5, 5)
    hist = pf.state(rid)
    assert [(r["id"], r["plan"], r["base"]) for r in hist["reservations"]] == [("rsv-1", "spill", "b0"),
                                                                               ("rsv-2", "sync", "b0")]
    assert hist["selections"][1]["proposed"] == []
    assert [(r["plan"], r["base"], r["reason"]) for r in hist["rejected"]] == [("spill", "b0", "insufficient_gain")]
    assert hist["verified"] == "b0" and hist["promotions"] == [] and hist["pair"] is None
    assert prs(st, rid) == [] and receipts(st) == []
    # the second selection was replayed (a transient fault after its record): one operation, two attempts
    sel = st.r(lambda db: db.execute("SELECT iteration, attempts FROM wf_operations WHERE run_id=? AND node='Loop/Select' "
                                     "ORDER BY iteration", (rid,)).fetchall())
    assert [tuple(x) for x in sel] == [(1, 1), (2, 2)]
    assert ("Validate", "rejected h1: insufficient_gain at 99 us") in [(n, t) for _, n, _, t in trail(st, rid)]
    runs.cancel(st.host, st.actor, rid)
    assert st.run(rid)["status"] == "failed" and len(pf.state(rid)["reservations"]) == 2


def test_p03_an_alias_is_skipped_both_times_and_two_rejections_end_partial_no_candidate(st, pf):
    """PERF-10."""
    pf.observe([measurement("read-h1-99", "h1", "candidate", 99), measurement("read-h1s-99", "h1s", "candidate", 99)])
    alias = [{"key": "spill", "id": "spill-renamed"}]
    wf = pf.workflow(pf.agents(propose={"passes": {"b0#2": alias, "b0#3": alias}}))
    rid = pf.launch(wf)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("partial", "no_candidate")
    hist = pf.state(rid)
    assert [(s["pass"], s["proposed"], s["skipped"]) for s in hist["selections"]] == [
        (1, ["spill", "sync"], []),
        (2, ["spill-renamed"], [{"id": "spill-renamed", "as": "spill", "status": "rejected"}]),
        (3, ["spill-renamed"], [{"id": "spill-renamed", "as": "spill", "status": "rejected"}])]
    rep = report(st, rid)
    assert rep["reservations"] == 2 and rep["verified"] == "b0" and rep["promotions"] == [] and rep["pairs"] == []
    assert [(x["plan"], x["base"], x["reason"], x["us"]) for x in rep["rejected"]] == [
        ("spill", "b0", "insufficient_gain", 99), ("sync", "b0", "insufficient_gain", 99)]


def test_p03_guard_204_passes_exactly_205_rejects_and_a_merged_205_blocks_promotion(st, pf):
    """PERF-02: baseline 100 / 200, candidate 97 with guard 204 (both limits inclusive), then 205."""
    wf = pf.workflow(pf.agents())
    # first: 97 / 204 passes at both limits and is promoted (goal 97)
    pf.observe([measurement("h1-97-204", "h1", "candidate", 97, 204), measurement("m1-97-204", "m1", "merge", 97, 204)])
    rid = pf.launch(wf, goal=97)
    pf.review(rid)
    pf.merged(rid, "opt-1")
    assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("completed", "target_met")
    v = pf.state(rid)["validations"]
    assert [(x["target"], x["guard"], x["accepted"]) for x in v] == [("97", "204", True)]
    assert report(st, rid)["verified"] == "m1"
    # second: guard 205 rejects the candidate (no pair); one slot, so the run ends on the experiment budget
    pf.observe([measurement("h1-97-205", "h1", "candidate", 97, 205)])
    rid2 = pf.launch(wf, goal=97, slots=1)
    assert (st.run(rid2)["status"], st.run(rid2)["exitReason"]) == ("partial", "experiment_budget_exhausted")
    rep = report(st, rid2)
    assert [(x["plan"], x["reason"]) for x in rep["rejected"]] == [("spill", "guard_regression")]
    assert rep["pairs"] == [] and rep["verified"] == "b0" and prs(st, rid2) == []
    # third: the candidate passes at 204, only the merged measurement regresses to 205: promotion is blocked
    pf.observe([measurement("h1-97-204b", "h1", "candidate", 97, 204), measurement("m1-97-205", "m1", "merge", 97, 205)])
    rid3 = pf.launch(wf, goal=97)
    pf.review(rid3)
    pf.merged(rid3, "opt-1")
    assert blocked(st, rid3) == ("blocked", "post_merge_verification_failed")
    hist = pf.state(rid3)
    assert hist["verified"] == "b0" and hist["promotions"] == [] and hist["disposition"] == "post_merge_verification_failed"
    assert len(receipts(st)) == 1  # only the first run's promotion
    assert not any(e["node"] == "Finish" for e in evs(st, rid3))


def test_p03_start_at_70_completes_with_zero_experiments_one_slot_and_a_rejection_end_partial(st, pf):
    """PERF-03."""
    pf.observe([measurement("read-b0-70", "b0", "baseline", 70)])
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("completed", "target_met")
    rep = report(st, rid)
    assert rep["reservations"] == 0 and rep["verifiedUs"] == 70 and rep["verified"] == "b0"
    assert st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record WHERE run_id=?", (rid,)).fetchone()[0]) == 0
    # separately: start at 100 with one slot and a rejected candidate
    pf.observe([measurement("read-b0-100", "b0", "baseline", [99, 100, 101]),
                measurement("read-h1-99", "h1", "candidate", 99)])
    rid2 = pf.launch(wf, slots=1)
    r2 = st.run(rid2)
    assert (r2["status"], r2["exitReason"]) == ("partial", "experiment_budget_exhausted")
    rep2 = report(st, rid2)
    assert (rep2["verified"], rep2["verifiedUs"], rep2["reservations"], rep2["exhausted"]) == ("b0", 100, 1,
                                                                                               ["experiments"])


def test_p03_100_to_76_passes_and_continues_71_to_70_rejects_and_keeps_71(st, pf):
    """PERF-04: goal 70, minimum 3 %."""
    wf = pf.workflow(pf.agents())
    rid = launch_debug(pf, wf, [("Start", 2)])
    pf.review(rid)
    pf.merged(rid, "opt-1")
    at(st, rid, "Start", 2)  # it continues after the merge: a second Round begins on the promoted m1
    hist = pf.state(rid)
    assert hist["verified"] == "m1" and hist["validations"][0]["accepted"] is True
    runs.cancel(st.host, st.actor, rid)
    pf.observe([measurement("read-b0-71", "b0", "baseline", 71), measurement("read-h1-70", "h1", "candidate", 70)])
    rid2 = pf.launch(wf, slots=1)
    assert st.run(rid2)["exitReason"] == "experiment_budget_exhausted"
    rep = report(st, rid2)
    assert (rep["verified"], rep["verifiedUs"], rep["pairs"]) == ("b0", 71, [])
    assert [(x["reason"], x["us"]) for x in rep["rejected"]] == [("insufficient_gain", 70)]
    assert prs(st, rid2) == []


def deadlines(st, rid):
    return [(w, n, d) for w, n, d in st.r(lambda db: db.execute(
        "SELECT iteration, node, deadline FROM wf_waits WHERE run_id=? ORDER BY rowid", (rid,)).fetchall())]


def test_perf01_a_replaced_head_is_revalidated_approved_and_promoted_with_the_original_deadline(st, pf):
    """PERF-01: open head h1 replaced by h1b; h1b validated with the first-round samples and merged; goal 76."""
    pf.observe([measurement("read-h1b", "h1b", "candidate", [75, 76, 77])])
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf, goal=76)
    pf.review(rid)
    pf.pr_state("opt-1", "open", base="b0", head="h1b")
    pf.deliver(rid, "opt-1", "d-h1b")
    assert pf.wait(rid, "Review")["round"] == 2  # the replacement needs a fresh approval
    pf.review(rid)
    pf.merged(rid, "opt-1", head="h1b")
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("completed", "target_met")
    assert max(e["round"] for e in evs(st, rid) if e["loop"] == "Loop") == 2  # two iterations
    t = [(n, rnd) for rnd, n, _, _ in trail(st, rid) if n in ("Observe", "Validate", "Review", "Verify")]
    # wait -> validate -> wait -> promote
    assert t == [("Validate", 1), ("Review", 1), ("Review", 1), ("Observe", 1), ("Observe", 1), ("Validate", 2),
                 ("Review", 2), ("Review", 2), ("Observe", 2), ("Observe", 2), ("Verify", 2)]
    assert notes(st, rid, "Observe") == [(1, "head_changed: h1 -> h1b"), (2, "merged h1b as m1")]
    assert notes(st, rid, "Validate") == [(1, "accepted h1 at 76 us"), (2, "accepted_existing h1b at 76 us")]
    rep = report(st, rid)
    assert [(p["optimization"], p["head"], p["disposition"]) for p in rep["pairs"]] == [("opt-1", "h1b", "promoted")]
    assert rep["reservations"] == 1 and len(rep["promotions"]) == 1 and rep["promotions"][0]["head"] == "h1b"
    assert prs(st, rid) == [("root_cause", "rc-1"), ("optimization", "opt-1")]
    # every Review and Observe wait of the pair kept the deadline opened with the pair
    ds = deadlines(st, rid)
    pair_deadline = pf.state(rid)["pairs"][0]["deadline"]
    assert [(i, n) for i, n, _ in ds] == [(1, "Review"), (1, "Observe"), (2, "Review"), (2, "Observe")]
    assert {d for _, _, d in ds} == {pair_deadline}


def test_perf05_a_merge_during_revalidation_before_its_check_blocks_unvalidated_merge(st, pf):
    """PERF-05: switch to h1b, the provider merges it at sequence 12 while Validate runs, a passing check is recorded
    at 13 and the merge notification is delivered last."""
    pf.observe([measurement("read-h1b", "h1b", "candidate", [75, 76, 77])])
    wf = pf.workflow(pf.agents())
    rid = launch_debug(pf, wf, [("Validate", 2)])
    pf.review(rid)
    pf.pr_state("opt-1", "open", base="b0", head="h1b")
    pf.deliver(rid, "opt-1", "d-h1b")
    at(st, rid, "Validate", 2)
    pf.merge("opt-1", head="h1b", mergeSequence=12, checkSequence=13)
    cont(st, rid)
    assert notes(st, rid, "Validate")[-1][1].startswith("reconcile: the provider no longer reports h1b open")
    assert st.run(rid)["status"] == "waiting" and pf.wait(rid, "Observe")["round"] == 2  # no Review on reconcile
    pf.deliver(rid, "opt-1", "d-merge")
    assert blocked(st, rid) == ("blocked", "unvalidated_merge")
    hist = pf.state(rid)
    assert hist["verified"] == "b0" and hist["promotions"] == [] and receipts(st) == []
    msg = [e.get("note") or "" for e in evs(st, rid) if e["node"] == "Observe"][-1]
    assert "was not validated" in msg and "no approval of the merged head" in msg and "no trusted successful check" in msg


def test_perf06_a_second_replacement_during_revalidation_reconciles_then_validates_h1c_in_iteration_3(st, pf):
    """PERF-06: h1 -> h1b; while h1b is validated the provider moves to h1c on the same base."""
    pf.observe([measurement("read-h1b", "h1b", "candidate", [75, 76, 77]),
                measurement("read-h1c", "h1c", "candidate", [75, 76, 77])])
    wf = pf.workflow(pf.agents())
    rid = launch_debug(pf, wf, [("Validate", 2)], goal=76)
    pf.review(rid)
    pf.pr_state("opt-1", "open", base="b0", head="h1b")
    pf.deliver(rid, "opt-1", "d-h1b")
    at(st, rid, "Validate", 2)
    pf.pr_state("opt-1", "open", base="b0", head="h1c")
    cont(st, rid)
    pf.deliver(rid, "opt-1", "d-h1c")
    assert pf.wait(rid, "Review")["round"] == 3
    pf.review(rid)
    pf.merged(rid, "opt-1", head="h1c")
    assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("completed", "target_met")
    hist = pf.state(rid)
    steps = [(t["round"], t["step"], t["disposition"]) for t in hist["trace"]
             if t["step"] in ("validate", "observe")]
    assert steps == [(1, "validate", "accepted"), (1, "observe", "head_changed"), (2, "validate", "reconcile"),
                     (2, "observe", "head_changed"), (3, "validate", "accepted_existing"), (3, "observe", "merged")]
    assert [(v["round"], v["head"]) for v in hist["validations"]] == [(1, "h1"), (3, "h1c")]
    rep = report(st, rid)
    assert len(rep["pairs"]) == 1 and rep["pairs"][0]["head"] == "h1c" and rep["reservations"] == 1
    ds = deadlines(st, rid)
    assert [(i, n) for i, n, _ in ds] == [(1, "Review"), (1, "Observe"), (2, "Observe"), (3, "Review"), (3, "Observe")]
    assert {d for _, _, d in ds} == {hist["pairs"][0]["deadline"]}


def test_perf08_a_rejected_replacement_repeats_at_profiling_and_a_moved_branch_blocks_base_changed(st, pf):
    """PERF-08."""
    pf.observe([measurement("read-h1b-99", "h1b", "candidate", 99)])
    wf = pf.workflow(pf.agents())
    rid = launch_debug(pf, wf, [("Profile", 3)])
    pf.review(rid)
    pf.pr_state("opt-1", "open", base="b0", head="h1b")
    pf.deliver(rid, "opt-1", "d-h1b")
    at(st, rid, "Profile", 3)
    assert notes(st, rid, "Resolve") == [(1, "repeat (validate)"), (2, "repeat (profile)")]
    assert notes(st, rid, "Start") == [(1, "mode profile"), (2, "mode validate"), (3, "mode profile")]
    assert notes(st, rid, "Validate")[1] == (2, "rejected h1b: insufficient_gain at 99 us")
    pf.observe([{"id": "main-b1", "kind": "branch", "body": {"repositoryId": SRC["repositoryId"], "branch": "main",
                                                             "head": "b1"}}])
    cont(st, rid)
    assert blocked(st, rid) == ("blocked", "base_changed")
    hist = pf.state(rid)
    assert (hist["verified"], hist["promotions"], len(hist["reservations"])) == ("b0", [], 1)
    assert [(p["optimization"], p["disposition"]) for p in hist["pairs"]] == [("opt-1", "ineligible")]
    assert not any(e["node"] == "Finish" for e in evs(st, rid))


@pytest.mark.parametrize("state", ["open", "merged"])
def test_perf11_a_retargeted_pr_matches_the_same_wait_and_blocks(st, pf, state):
    """PERF-11: opt-1 retargeted from main to release in the same repository: open blocks base_changed, an already
    merged retargeted PR blocks unvalidated_merge; neither times out nor promotes."""
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    pf.review(rid)
    w = pf.wait(rid, "Observe")
    p = PROVIDER["opt-1"]
    if state == "open":
        pf.pr_state("opt-1", "open", base="b0", head="h1", branch="release")
    else:
        pf.pr_state("opt-1", "merged", branch="release", base="b0", head="h1", mergeCommit="m1",
                    checkSequence=p["checkSequence"], mergeSequence=p["mergeSequence"])
    res = pf.deliver(rid, "opt-1", "d-retarget")
    assert blocked(st, rid) == ("blocked", "base_changed" if state == "open" else "unvalidated_merge")
    ev = st.r(lambda db: db.execute("SELECT run_id, status FROM wf_events WHERE id=?", (res["inboxEvent"],)).fetchone())
    assert ev[0] == rid  # the delivery matched the pair's own wait
    assert st.r(lambda db: db.execute("SELECT status FROM wf_waits WHERE id=?", (w["wait"],)).fetchone()[0]) != "timed_out"
    assert not any(e["kind"] == "timeout" for e in evs(st, rid))
    hist = pf.state(rid)
    assert hist["verified"] == "b0" and hist["promotions"] == [] and receipts(st) == []


def test_perf13_replayed_candidate_samples_as_the_merge_measurement_block_promotion(st, pf):
    """PERF-13: the post-merge samples replay the candidate measurement ids (same values as the expected merge)."""
    pf.observe([measurement("m1-replay", "m1", "merge", [75, 76, 77], sample_set="read-h1")])
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    pf.review(rid)
    pf.merged(rid, "opt-1")
    assert blocked(st, rid) == ("blocked", "post_merge_verification_failed")
    hist = pf.state(rid)
    assert hist["verified"] == "b0" and hist["verifiedT"] == "100" and hist["promotions"] == [] and receipts(st) == []
    assert "replay an earlier measurement (read-h1)" in [e.get("note") or "" for e in evs(st, rid)
                                                          if e["node"] == "Verify"][-1]


# ====================================================================== review and merge gates
def test_review_a_self_approval_is_ignored_and_a_refusal_blocks_review_rejected(st, pf):
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    mine = pf.review(rid, actor=st.actor)  # the launcher approves its own head: it authorizes nothing
    assert mine["state"] == "fenced" and st.run(rid)["status"] == "waiting" and pf.wait(rid, "Review")
    no = pf.review(rid, value=False)
    assert no["state"] == "won" and blocked(st, rid) == ("blocked", "review_rejected")
    hist = pf.state(rid)
    assert [(a["actor"], a["decision"]) for a in hist["approvals"]] == [(REVIEWER, False)]
    assert hist["promotions"] == [] and hist["verified"] == "b0"


@pytest.mark.parametrize("site,reason", [("Review", "review_timeout"), ("Observe", "merge_timeout")])
def test_a_wait_that_reaches_the_pair_deadline_blocks_with_its_policy_reason(st, pf, site, reason):
    clock = Clock()
    use_clock(st, clock)
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf, deadlineSeconds=3600)
    if site == "Observe":
        pf.review(rid)
    pf.wait(rid, site)
    clock.advance(3599)
    st.drive(rid)
    assert st.run(rid)["status"] == "waiting"
    clock.advance(2)
    st.drive(rid)
    st.drive(rid)
    assert blocked(st, rid) == ("blocked", reason)
    assert [e["node"] for e in evs(st, rid) if e["kind"] == "timeout"] == [site]
    hist = pf.state(rid)
    assert hist["disposition"] == reason and hist["verified"] == "b0" and hist["promotions"] == []


def test_a_merge_without_review_of_the_merged_head_cannot_promote(st, pf):
    """NATIVE/GUARD: missing merge proof (the provider reports a merged head nobody validated or approved)."""
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    pf.review(rid)
    pf.merged(rid, "opt-1", head="h9")
    assert blocked(st, rid) == ("blocked", "unvalidated_merge")
    assert pf.state(rid)["promotions"] == [] and receipts(st) == []


# ====================================================================== the provider's delivery inbox
def admissions(st):
    return st.r(lambda db: db.execute("SELECT count(*) FROM wait_admission").fetchone()[0])


def inbox(st):
    return st.r(lambda db: db.execute("SELECT id, status FROM wf_events ORDER BY inbox_seq").fetchall())


def test_a_reply_cannot_resolve_the_observe_wait_and_changes_nothing(st, pf):
    """Performance.md: Review does not synthesize a merge, and no reply resolves Observe. The reviewer's (or the
    owner's) reply at Observe is refused before it is admitted; only the provider's delivery resumes it."""
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    pf.review(rid)
    pf.merge("opt-1")  # the provider reports the merge; its notification is not delivered yet
    w = pf.wait(rid, "Observe")
    assert w["event"] == "pull_request.state_changed"
    before = (st.run(rid), len(evs(st, rid)), admissions(st), inbox(st))
    for actor in (REVIEWER, st.actor):
        with pytest.raises(ApiError) as e:
            asyncio.run(runs.reply(st.host, actor, rid, {"wait": w["wait"], "value": True,
                                                         "requestId": st.key("rv")}))
        assert (e.value.status, e.value.code) == (422, "external_event")
    assert (st.run(rid), len(evs(st, rid)), admissions(st), inbox(st)) == before
    assert pf.wait(rid, "Observe")["wait"] == w["wait"] and pf.state(rid)["promotions"] == []
    res = pf.deliver(rid, "opt-1", "d-opt-1")
    assert res["resumed"] == [rid] and len(pf.state(rid)["promotions"]) == 1


def test_the_delivery_inbox_takes_declared_external_events_once_from_an_admin_and_audits_them(st, pf):
    """The operator's fake-provider inbox: only an admin delivers, only an external event an installed Wait declares
    with exactly its correlation fields, each deliveryId once. The merge row and its notification are admitted
    together; delivered at Review (before Observe registers) the notification waits in the run's inbox."""
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    pay = {"providerAccount": SRC["providerAccount"], "repositoryId": SRC["repositoryId"], "optimizationPrId": "opt-1"}
    row = pf.merge_row("opt-1")

    def send(actor=None, **over):
        body = {"run": rid, "event": "pull_request.state_changed", "payload": pay, "deliveryId": "d-opt-1",
                "observations": [row], "requestId": st.key("dl"), **over}
        return asyncio.run(runs.deliver(st.host, actor or st.actor, st.project, body))

    def refused(status, code, **over):
        with pytest.raises(ApiError) as e:
            send(**over)
        assert (e.value.status, e.value.code) == (status, code), e.value.message

    stored = lambda: [o["id"] for o in st.r(observations.list_observations, st.actor, st.project,  # noqa: E731
                                            "pull_request")["observations"]]
    untouched = (inbox(st), stored(), st.run(rid)["status"])
    refused(403, "access_denied", actor=REVIEWER)
    refused(422, "unknown_event", event=runs.REPLY_EVENT,
            payload={"waitKey": "x", "value": "true", "replyId": "r", "actor": "a"})
    refused(422, "unknown_event", event="pull_request.merged")
    refused(422, "bad_payload", payload={**pay, "head": "h1"})
    refused(422, "bad_payload", payload={k: v for k, v in pay.items() if k != "optimizationPrId"})
    refused(404, "not_found", run="run-elsewhere")
    refused(400, "bad_request", requestId=None)
    assert (inbox(st), stored(), st.run(rid)["status"]) == untouched

    first = send(requestId="deliver-1")
    assert (first["resumed"], first["inbox"], first["observations"]) == ([], "pending", [row["id"]])
    assert (first["deliveredBy"], first["event"], first["run"]) == (st.actor, "pull_request.state_changed", rid)
    again = send()
    assert again["replayed"] is True and {k: v for k, v in again.items() if k != "replayed"} == first
    assert send(requestId="deliver-1")["replayed"] is True
    refused(409, "delivery_conflict", payload={**pay, "optimizationPrId": "opt-2"},
            observations=[pf.merge_row("opt-2")])
    refused(409, "request_conflict", requestId="deliver-1", deliveryId="d-other")
    assert len(inbox(st)) == len(untouched[0]) + 1 and stored() == [row["id"]]
    audit = st.r(lambda db: db.execute("SELECT actor, response FROM request_receipt WHERE scope=? AND request_key=?",
                                       (f"delivery:{rid}", "d-opt-1")).fetchall())
    assert [(a, json.loads(r)["inboxEvent"]) for a, r in audit] == [(runs.PROVIDER, first["inboxEvent"])]

    pf.review(rid)  # Observe registers and takes the waiting notification: one promotion
    assert st.r(lambda db: db.execute("SELECT status FROM wf_events WHERE id=?",
                                      (first["inboxEvent"],)).fetchone()[0]) == "consumed"
    assert len(pf.state(rid)["promotions"]) == 1 and pf.wait(rid, "Review")["round"] == 2


# ====================================================================== stops and limits
def test_an_empty_inventory_ends_partial_no_candidate(st, pf):
    pf.observe([{"id": "profile-b0-empty", "kind": "profile", "body": {"commit": "b0", "signal": "none",
                                                                        "observations": []}}])
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf)
    assert (st.run(rid)["status"], st.run(rid)["exitReason"]) == ("partial", "no_candidate")
    rep = report(st, rid)
    assert (rep["reason"], rep["reservations"], rep["verified"]) == ("no_candidate", 0, "b0")


@pytest.mark.parametrize("goal,status,reason,promotions", [(76, "completed", "target_met", 1),
                                                           (80, "completed", "target_met", 1),
                                                           (100, "completed", "target_met", 0)])
def test_changing_only_the_goal_stops_after_the_matching_promotion(st, pf, goal, status, reason, promotions):
    wf = pf.workflow(pf.agents())
    rid = pf.launch(wf, goal=goal)
    if promotions:
        pf.review(rid)
        pf.merged(rid, "opt-1")
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == (status, reason)
    assert len(report(st, rid)["promotions"]) == promotions


def test_a_loop_limit_of_one_denies_the_repeat_and_ends_partial_budget_exhausted(st, pf):
    wf = pf.workflow(pf.agents(), limit=1)
    rid = pf.launch(wf)
    pf.review(rid)
    pf.merged(rid, "opt-1")
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("partial", "budget_exhausted")
    rep = report(st, rid)
    assert (rep["verified"], rep["verifiedUs"], rep["exhausted"], len(rep["promotions"])) == ("m1", 76, ["rounds"], 1)
    assert max(e["round"] for e in evs(st, rid) if e["loop"] == "Loop") == 1


# ====================================================================== the generic observation store
def test_observations_are_immutable_ordered_and_written_only_by_an_admin(st):
    add = lambda actor, rows, key: st.w(observations.add_observations, actor, st.project,  # noqa: E731
                                        {"rows": rows, "requestId": key})
    one = add(st.actor, [{"id": "o-1", "kind": "sample", "body": {"v": 1}}], "obs-1")
    assert [a["id"] for a in one["added"]] == ["o-1"]
    assert add(st.actor, [{"id": "o-1", "kind": "sample", "body": {"v": 1}}], "obs-2")["added"] == []  # identical
    with pytest.raises(Exception) as e:
        add(st.actor, [{"id": "o-1", "kind": "sample", "body": {"v": 2}}], "obs-3")
    assert "observation_conflict" in str(e.value.__dict__) or "another body" in str(e.value)
    add(st.actor, [{"id": "o-0", "kind": "sample", "body": {"v": 3}}], "obs-4")
    with pytest.raises(Exception):
        add(REVIEWER, [{"id": "o-9", "kind": "sample", "body": {}}], "obs-5")
    with pytest.raises(Exception):
        add(st.actor, [{"id": "bad id", "kind": "sample", "body": {}}], "obs-6")
    got = st.r(observations.list_observations, REVIEWER, st.project, "sample")["observations"]
    assert [(o["id"], o["body"]["v"]) for o in got] == [("o-1", 1), ("o-0", 3)]  # installation order, newest last
