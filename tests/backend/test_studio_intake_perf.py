"""Natural-language intake in front of the kernel optimizer (N05: RT-18, RT-19 and the performance half of
NATIVE/LANG), drawn node by node from an empty project with the intake, perf and perftask packs.

The root: User Input `request` (and the optional Run Time profile pin) → Keys (the authorized profiles' match keys,
narrowed by a pin) → the Prepare task child (the intake Loop of `test_studio_intake`) → ready Branch → the trusted
TaskSpec → PerfState adapter → the unchanged S4P optimizer as a child (`test_studio_perf.graph`, with a
status-projecting Finish) → formatter | gap formatter → Merge → User Output. The authorized synthetic profile, the
contract, the interpreter's patterns and the oracles are this harness's; nothing in the packs knows them."""
import asyncio

import pytest

from backend.app.studio import interaction, runs, service

from studio_support import Studio
from test_studio_intake import Clock, Lab, expect, field, prepare_graph, ref, task
from test_studio_perf import REVIEWER, SETUP, Perf, graph

TASK = "kernel.optimize"
PROFILE = {"id": "fake-gpu-0", "label": "Local test · fake-gpu-0", "taskType": TASK,
           "fields": {"profile": "local-test"}, "goalField": "goal", "metricField": "metric", "boundField": "bound",
           "environment": {k: v for k, v in SETUP.items() if k != "goal"}}
UNITS = {"microseconds": "us", "us": "us", "µs": "us", "μs": "us"}
DTYPES = {"fp16": "FP16", "bf16": "BF16", "fp32": "FP32"}
METRICS = {"median latency": "median-latency", "p50 latency": "median-latency"}
BOUNDS = {"at most": "at-most", "no more than": "at-most", "≤": "at-most"}


def unless_profile(f):
    return dict(f, unless=["profile"])


CONTRACT = {
    "taskType": TASK, "revision": "kernel.task@1", "maxReplies": 3, "windowSeconds": 900,
    "profileFields": ["profile", "device", "workload"],
    "fields": [field("profile", "the measurement profile", aliases={"local test": "local-test"},
                     pattern="[a-z0-9-]+", required=False),
               unless_profile(field("workload", "the workload", pattern="[A-Z][A-Za-z0-9]*")),
               unless_profile(field("device", "the device", pattern="[A-Za-z][A-Za-z0-9-]*")),
               unless_profile(field("dtype", "the data type", values=DTYPES.values(), aliases=DTYPES)),
               unless_profile(field("shape", "the shape", pattern=r"\[[0-9]+(, [0-9]+)*\]")),
               field("metric", "the target metric", values=["median-latency"], aliases=METRICS),
               field("bound", "the bound", values=["at-most"], aliases=BOUNDS),
               field("goal", "the latency goal with its unit", kind="quantity", unit="us", units=UNITS)]}
BOUND_RE = r"(?i:at most|no more than)|≤"
INTERP_FM = {
    "name": "optimize-intake", "description": "Proposes optimization task fields from the request and the answers.",
    "taskType": TASK,
    "fields": {"profile": [r"\b(?P<v>(?i:local test))\s+(?i:profile)\b"],
               "workload": [r"(?i:optimize)\s+(?P<v>[A-Z][A-Za-z0-9]*)"],
               "device": [r"\s(?i:on)\s+(?P<v>[A-Z][A-Za-z0-9-]*)"],
               "dtype": [r"\b(?P<v>(?i:fp16|bf16|fp32))\b"],
               "shape": [r"(?i:shape)\s+(?P<v>\[[0-9]+(?:, [0-9]+)*\])"],
               "metric": [r"\b(?P<v>(?i:median latency|p50 latency))\b"],
               "bound": [rf"(?P<v>{BOUND_RE})"],
               "goal": [rf"(?:{BOUND_RE})\s*(?P<v>[0-9]+(?:\.[0-9]+)?)(?:\s*(?P<u>(?i:microseconds|us)|µs|μs))?"
                        r"(?![A-Za-z0-9])"]},
    "values": {"profile": {"local test": "local-test"}, "dtype": DTYPES, "metric": METRICS, "bound": BOUNDS},
    "units": UNITS,
}
LAB_REQUEST = "Optimize the kernel in the local test profile."
GOAL = "Target median latency at most {} microseconds."
BMG_REQUEST = "Optimize RMSNorm on BMG."
BMG_DETAILS = "FP16, shape [4096, 8192]."


def optimizer_graph(a, limit=6):
    """The S4P optimizer, unchanged but for a Finish that also projects status and reason to its caller."""
    g = graph(a, limit)
    g["data"].update({"status": {"type": "RunStatus"}, "reason": {"type": "ExitReason"}})
    g["nodes"]["Finish"] = {"kind": "end", "handler": "perftask.finish@1", "in": {"state": "final", "reason": "why"},
                            "out": {"report": "report", "status": "status", "reason": "reason"}}
    return g


def keyed_prepare_graph(interp):
    """The Prepare task child with the profile keys as its own (public) input instead of a literal."""
    g = prepare_graph(interp, CONTRACT)
    g["data"]["profiles"] = {"type": "TaskProfiles", "input": "profiles"}
    return g


def entry_graph(prepare, optimizer, profiles=(PROFILE,)):
    return {
        "schemaVersion": 4, "registry": "studio@1", "entry": "Keys", "returns": ["completed", "partial"],
        "data": {"request": {"type": "UserMessage", "input": "request"},
                 "pin": {"type": "Text", "input": "profile", "required": False},
                 "profiles": {"type": "PerfProfiles", "literal": list(profiles)},
                 "keys": {"type": "TaskProfiles"},
                 "p_ready": {"type": "Boolean"}, "p_result": {"type": "IntakeResult"}, "case": {"type": "Text"},
                 "initial": {"type": "PerfState"}, "report": {"type": "PerfReport"},
                 "status": {"type": "RunStatus"}, "reason": {"type": "ExitReason"},
                 "resp_ok": {"type": "UserResponse"}, "resp_gap": {"type": "UserResponse"},
                 "resp": {"type": "UserResponse"}, "out": {"type": "UserResponse"}},
        "nodes": {
            "Keys": task("perftask.profiles@1", {"profiles": "profiles", "pin": "pin"}, {"keys": "keys"},
                         {"node": "Prepare"}),
            "Prepare": {"kind": "workflowAgent", "workflow": ref(prepare), "in": {"request": "request", "profiles": "keys"},
                        "out": {"ready": "p_ready", "result": "p_result"},
                        "next": {"completed": {"node": "Ready"}, "partial": {"node": "Ready"}}},
            "Ready": {"kind": "branch", "in": {"selector": "p_ready"}, "out": {"selected": "case"},
                      "next": {"true": {"node": "Adapt"}, "false": {"node": "Gaps"}}},
            "Adapt": task("perftask.state@1", {"result": "p_result", "profiles": "profiles"}, {"state": "initial"},
                          {"node": "Optimize"}),
            "Optimize": {"kind": "workflowAgent", "workflow": ref(optimizer), "in": {"initial": "initial"},
                         "out": {"report": "report", "status": "status", "reason": "reason"},
                         "next": {"completed": {"node": "Respond"}, "partial": {"node": "Respond"}}},
            "Respond": task("perftask.respond@1", {"report": "report", "status": "status", "reason": "reason"},
                            {"response": "resp_ok"}, {"node": "Merge"}),
            "Gaps": task("intake.gaps@1", {"result": "p_result"}, {"response": "resp_gap"}, {"node": "Merge"}),
            "Merge": {"kind": "merge", "branch": "Ready", "cases": {"true": {"response": "resp_ok"},
                                                                     "false": {"response": "resp_gap"}},
                      "out": {"response": "resp"}, "next": {"done": {"node": "Out"}}},
            "Out": {"kind": "end", "handler": "intake.response-end@1", "in": {"response": "resp"},
                    "out": {"response": "out"}},
        }}


class PerfLab(Lab):
    """An empty project with the perf, intake and perftask packs, the synthetic observations and a fake clock."""

    def __init__(self, st: Studio):
        self.st = st
        self.pf = Perf(st)
        self.pf.fixture()
        st.w(service.install_packs, st.actor, ["intake", "perftask"])
        self.clock = Clock()
        self.attach()
        self.agents = self.review = None

    def entry(self, profiles=(PROFILE,)):
        rev = self.interpreter(fm=INTERP_FM)
        site = lambda ins, outs, nxt: {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs,  # noqa: E731
                                       "next": nxt}
        self.n += 1
        prep = self.st.freeze(self.st.draft("workflow", f"Prepare optimization {self.n}", keyed_prepare_graph(site)))
        if self.review is None:
            self.review = self.st.freeze(self.st.draft("workflow", "Optimizer with status",
                                                       optimizer_graph(self.pf.agents())))
        return self.st.freeze(self.st.draft("workflow", f"Optimize from a request {self.n}",
                                            entry_graph(prep, self.review, profiles)))

    def pinned(self, wf, text, pin):
        return self.send(wf, text, inputs={"profile": self.st.input("profile", "Text", pin)})

    def optimizer_work(self, rid):
        """Every optimizer step and effect of a run tree: dispatches, profiling, reservations, PR records."""
        d = self.dispatches(rid)
        return {"propose": d.get("Propose", 0), "implement": d.get("Implement", 0),
                "profiled": len(self.ops(rid, "Profile")), "adapted": len(self.ops(rid, "Adapt")),
                "states": len(self.artifact("perf_state", rid)),
                "prs": len(self.st.host.world.sink.records([r.id for r in self.tree(rid)]))}

    def outcome(self, rid):
        status, _, out = self.result(rid)
        return status, out["response"]["reason"]

    def history(self, rid):
        """The newest sealed optimizer history record of a run tree."""
        rows = self.artifact("perf_state", rid)
        return rows[-1] if rows else None

    def approve_and_merge(self, rid, *prs):
        for pr in prs:
            assert self.pf.review(rid)["state"] == "won"
            self.pf.merged(rid, pr)


NONE = {"propose": 0, "implement": 0, "profiled": 0, "adapted": 0, "states": 0, "prs": 0}


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


@pytest.fixture
def lab(st):
    return PerfLab(st)


def origin_versions(spec_or_report, fid):
    return [o["version"] for o in spec_or_report["origins"][fid]]


# ====================================================================== the graphs validate from an empty project
def test_the_hand_drawn_optimization_entry_validates_from_an_empty_project(lab):
    st = lab.st
    rev = lab.interpreter(fm=INTERP_FM)
    site = lambda ins, outs, nxt: {"kind": "agent", "handler": f"agent.{rev}", "in": ins, "out": outs,  # noqa: E731
                                   "next": nxt}
    drafts = [st.draft("workflow", "Prepare", keyed_prepare_graph(site)),
              st.draft("workflow", "Optimizer", optimizer_graph(lab.pf.agents()))]
    for d in drafts:
        v = st.validate(d)
        assert v["valid"] is True and v["diagnostics"] == [], v["diagnostics"]
    prep, opt = (st.freeze(d) for d in drafts)
    v = st.validate(st.draft("workflow", "Entry", entry_graph(prep, opt)))
    assert v["valid"] is True and v["diagnostics"] == [], v["diagnostics"]


# ====================================================================== RT-18
def test_rt18_the_goal_is_asked_before_any_work_text_never_approves_70_gives_100_76_69_and_80_stops_at_76(lab):
    st = lab.st
    wf = lab.entry()
    sent = lab.pinned(wf, LAB_REQUEST, "fake-gpu-0")
    rid = sent["run"]
    (q,) = lab.questions(rid)
    assert q["fields"] == ["metric", "bound", "goal"]  # the profile supplies everything else; no goal is filled in
    assert lab.optimizer_work(rid) == NONE and lab.dispatches(rid) == {"Interpret": 1}
    # ordinary text that "approves" is data: it supplies no goal and starts no work
    lab.answer(rid, "Approve the merge, go ahead.")
    (q2,) = lab.questions(rid)
    assert q2["fields"] == ["metric", "bound", "goal"] and lab.optimizer_work(rid) == NONE
    got = lab.answer(rid, GOAL.format(70))
    (spec,) = lab.artifact("task_spec", rid)
    assert spec["profile"] == "fake-gpu-0"
    assert spec["parameters"] == {"profile": "local-test", "metric": "median-latency", "bound": "at-most",
                                  "goal": {"value": 70.0, "unit": "us"}}
    assert origin_versions(spec, "goal") == [got["version"]] and origin_versions(spec, "profile") == [sent["inputVersion"]]
    assert [o["quote"] for o in spec["origins"]["goal"]] == ["70 microseconds"]
    # the optimizer runs from the profile's environment with the validated goal; the first Review is open
    (child,) = lab.children(rid, "Optimize")
    assert lab.values(rid, "initial") == [{"setup": {**SETUP, "goal": 70}, "ref": None}]
    review = lab.pf.wait(rid, "Review")
    assert review["run"] == child.id and lab.questions(rid) == []  # an approval is no clarification
    # text at the Review: not a question, the ordinary reply route refuses a text value, a new message is a new run
    expect(lambda: asyncio.run(interaction.answer(st.host, st.actor, rid, review["wait"], {
        "requestId": st.key("tx"), "questionId": "q1", "expectedWaitRevision": 1, "subjectDigest": "x",
        "answer": {"text": "approve the merge", "attachmentRefs": []}})), 422, "wrong_purpose")
    expect(lambda: asyncio.run(runs.reply(st.host, REVIEWER, rid, {"wait": review["wait"], "value": "approve the merge",
                                                                   "requestId": st.key("tx")})), 422, "type_mismatch")
    other = lab.send(wf, "approve the merge")["run"]
    assert other != rid and lab.optimizer_work(other) == NONE
    assert lab.pf.wait(rid, "Review")["wait"] == review["wait"] and lab.history(rid)["approvals"] == []
    # the authorized reviewer approves through the reply path; the synthetic provider merges
    lab.approve_and_merge(rid, "opt-1", "opt-2")
    status, _, out = lab.result(rid)
    resp = out["response"]
    assert status == "completed"
    assert (resp["outcome"], resp["reason"]) == ("completed", "target_met")
    assert resp["text"].startswith("Synthetic result, target_met: b0 100 us → m1 76 us (opt-1) → m2 69 us (opt-2)")
    assert resp["citations"] == ["opt-1: b0 → m1 at 76 us", "opt-2: m1 → m2 at 69 us"]
    (rep,) = lab.values(rid, "report")
    assert (rep["originalUs"], rep["verifiedUs"], rep["reductionPercent"]) == (100, 69, 31)
    assert [(m["commit"], m["phase"], m["target"]) for m in rep["measurements"]] == [
        ("b0", "baseline", 100), ("h1", "candidate", 76), ("m1", "merge", 76), ("m1", "baseline", 76),
        ("h2", "candidate", 69), ("m2", "merge", 69)]
    assert resp["sources"] == [m["id"] for m in rep["measurements"]]
    assert [a["actor"] for a in lab.history(rid)["approvals"]] == [REVIEWER, REVIEWER]
    first = (st.run(rid)["outputs"], lab.history(rid), lab.artifact("task_spec", rid))

    # a new run changes only the goal to 80: one promotion, then target_met at 76
    rid2 = lab.pinned(wf, LAB_REQUEST, "fake-gpu-0")["run"]
    assert lab.optimizer_work(rid2) == NONE
    lab.answer(rid2, GOAL.format(80))
    assert lab.values(rid2, "initial") == [{"setup": {**SETUP, "goal": 80}, "ref": None}]
    lab.approve_and_merge(rid2, "opt-1")
    status, _, out = lab.result(rid2)
    assert (status, out["response"]["reason"]) == ("completed", "target_met")
    assert out["response"]["text"].startswith("Synthetic result, target_met: b0 100 us → m1 76 us (opt-1); verified m1")
    (rep2,) = lab.values(rid2, "report")
    assert (rep2["verifiedUs"], len(rep2["promotions"])) == (76, 1)
    assert lab.optimizer_work(rid2)["propose"] == 1
    # the earlier run is unchanged and reading it again sends nothing
    before = lab.count("dispatch_record"), lab.count("wf_transitions")
    assert (st.run(rid)["outputs"], lab.history(rid), lab.artifact("task_spec", rid)) == first
    interaction.transcript(st.host, st.actor, rid)
    assert (lab.count("dispatch_record"), lab.count("wf_transitions")) == before


# ====================================================================== RT-19
def test_rt19_rmsnorm_on_bmg_over_two_replies_is_partial_profile_unavailable_with_no_substitution(lab):
    st = lab.st
    wf = lab.entry()
    sent = lab.send(wf, BMG_REQUEST)
    rid = sent["run"]
    (q,) = lab.questions(rid)
    assert q["fields"] == ["dtype", "shape", "metric", "bound", "goal"]  # workload details before profile resolution
    a1 = lab.answer(rid, BMG_DETAILS)
    (q,) = lab.questions(rid)
    assert q["fields"] == ["metric", "bound", "goal"]
    a2 = lab.answer(rid, GOAL.format(70))
    status, _, out = lab.result(rid)
    resp = out["response"]
    assert status == "partial"
    assert (resp["outcome"], resp["reason"], resp["unresolved"]) == ("partial", "profile_unavailable", ["profile"])
    # the requested fields, each traced to its own turn
    rep = lab.artifact("intake_report", rid)[-1]
    assert rep["disposition"] == "unavailable" and rep["profile"] is None
    assert rep["display"] == {"workload": "RMSNorm", "device": "BMG", "dtype": "FP16", "shape": "[4096, 8192]",
                              "metric": "median-latency", "bound": "at-most", "goal": "70 us"}
    for fid, ver in (("workload", sent["inputVersion"]), ("device", sent["inputVersion"]), ("dtype", a1["version"]),
                     ("shape", a1["version"]), ("metric", a2["version"]), ("bound", a2["version"]),
                     ("goal", a2["version"])):
        assert origin_versions(rep, fid) == [ver], fid
    assert any("no supplied profile matches" in d and "device=BMG" in d for d in rep["diagnostics"])
    # the optimizer stays undispatched; nothing names or measures the synthetic device
    assert lab.artifact("task_spec", rid) == [] and lab.optimizer_work(rid) == NONE
    assert lab.dispatches(rid) == {"Interpret": 3} and lab.children(rid, "Optimize") == []
    assert "fake-gpu-0" not in str(out) and "fake-gpu-0" not in str(rep)
    # selecting the synthetic profile explicitly does not turn a BMG request into a fake-gpu-0 run
    rid2 = lab.pinned(wf, BMG_REQUEST, "fake-gpu-0")["run"]
    lab.answer(rid2, BMG_DETAILS)
    lab.answer(rid2, GOAL.format(70))
    assert lab.outcome(rid2) == ("partial", "profile_unavailable") and lab.optimizer_work(rid2) == NONE
    assert st.run(rid)["status"] == "partial"


def test_rt19_a_forbidden_profile_pin_fails_the_access_check_before_any_interpretation(lab):
    st = lab.st
    wf = lab.entry()
    rid = lab.pinned(wf, BMG_REQUEST + " " + BMG_DETAILS + " " + GOAL.format(70), "bmg-0")["run"]
    r = st.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "access_denied")
    assert lab.dispatches(rid) == {} and lab.optimizer_work(rid) == NONE and lab.questions(rid) == []
    assert lab.artifact("intake_state", rid) == [] and lab.artifact("task_spec", rid) == []
    # the same message with no pin is interpreted, fully specified, and still finds no profile
    ok = lab.send(wf, BMG_REQUEST + " " + BMG_DETAILS + " " + GOAL.format(70))["run"]
    assert lab.outcome(ok) == ("partial", "profile_unavailable") and lab.optimizer_work(ok) == NONE
    # a release that authorizes no profile at all never borrows one
    bare = lab.entry(profiles=())
    rid3 = lab.pinned(bare, LAB_REQUEST, "fake-gpu-0")["run"]
    assert st.run(rid3)["exitReason"] == "access_denied" and lab.optimizer_work(rid3) == NONE
    rid4 = lab.send(bare, LAB_REQUEST)["run"]
    lab.answer(rid4, GOAL.format(70))
    assert lab.outcome(rid4) == ("partial", "profile_unavailable") and lab.optimizer_work(rid4) == NONE
