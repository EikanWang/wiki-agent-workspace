"""Agent Studio assertions (V13 AST-01..04, MS1 D03) on real execution: a typed check records its status, severity,
whether it is required, the evidence it read (present, missing or restricted) and the exact versions of its operands;
the run's check verdict folds them. The nested Round fixtures are the performance pack's (`test_studio_perf_rounds`),
the restricted Reviewer is the isolation one (`test_studio_isolation`); the harness alone knows the oracles."""
import json
import re

import pytest

from backend.app.errors import ApiError
from backend.app.studio import access, checks, runs, service

from test_studio_isolation import CONFIDENTIAL, Restricted, grant
from test_studio_perf_rounds import SEVEN, Diag, calls_of, child_graph, counts, end, parent_graph, steps


def plan(st, *rules):
    return runs.create_plan(st.host, st.actor, {"project": st.project, "rules": list(rules)})["plan"]


def verdicts(st, rid, actor=None):
    return runs.verdicts(st.host, actor or st.actor, rid)


def summary(st, rid, actor=None):
    return runs.check_summary(st.host, actor or st.actor, rid)


def stored(st, rid):
    """The raw check_result rows of a run tree (what the store keeps, whoever reads)."""
    ids = [r.id for r in runs._tree(st.host, rid)]
    return st.r(lambda db: [dict(r) for r in db.execute(
        f"SELECT rule_id, verdict, operands FROM check_result WHERE run_id IN ({','.join('?' * len(ids))}) "
        "ORDER BY seq", ids)])


def route(st, rid):
    """The executed route of a run tree, without its ids: (depth, kind, node, round, outcome, note) per event."""
    depth = {r.id: r.depth for r in runs._tree(st.host, rid)}
    return [(depth[e["run"]], e["kind"], e["node"], e["round"], e.get("outcome"),
             re.sub(r"\b[a-z]+-[0-9a-f]{16}\b", "<id>", e.get("note") or "")) for e in st.events(rid)]


# ====================================================================== AST-01
RULE_3 = {"id": "rule3", "kind": "assert", "site": "Build/Check", "call": "Tune[1]/Engineer",
          "expr": "!accepted || (base - sample) * 100 >= 3 * base"}


@pytest.fixture
def two():
    d = Diag({1: [99, 76], 2: [69]}, outer=2, local=2, levels=3)
    yield d
    d.st.close()


def test_ast01_the_99_rejection_is_valid_and_a_deliberate_promotion_fails_with_exact_input_references(two):
    d, st = two, two.st
    # under the 3 % rule: 99 against 100 is rejected (1 %) and the check that the rejection is valid passes
    rid = d.launch(100, rules=[RULE_3])
    assert end(st, rid) == ("completed", "target_met", {"verified": 69, "saved": 7})
    r1 = next(c[1] for c in calls_of(st, rid) if c[0] == 1)
    assert [t for *_, t in steps(st, rid, r1, "Check")][0] == "rejected 99 against 100: 1 % gain, minimum 3 %"
    v = verdicts(st, rid)
    assert [(x["rule"], x["verdict"], x["operands"]["sample"], x["operands"]["accepted"]) for x in v] == [
        ("rule3", "pass", 99, False), ("rule3", "pass", 76, True)]
    assert all((x["status"], x["severity"], x["required"]) == ("evaluated", "required", True) for x in v)
    assert v[0]["evidence"] == {"accepted": "present", "base": "present", "sample": "present"}
    assert summary(st, rid)["verdict"] == "pass"
    # a deliberate promotion: the step's own minimum is lowered to 0 %, so 99 is accepted; the 3 % rule fails
    rid = d.launch(100, least=0, rules=[RULE_3])
    r1 = next(c[1] for c in calls_of(st, rid) if c[0] == 1)
    assert [t for *_, t in steps(st, rid, r1, "Check")] == ["accepted 99 against 100: 1 % gain, minimum 0 %"]
    [v] = verdicts(st, rid)
    assert (v["rule"], v["verdict"], v["run"], v["site"]) == ("rule3", "fail", r1, "Build/Check")
    assert v["operands"] == {"base": 100, "sample": 99, "verified": 99, "saved": 1, "accepted": True}
    # exact input references: each operand names the very data version it was read from
    local = {(x["data"], x["iteration"]): x for x in runs.data(st.host, st.actor, rid, r1)["versions"]}
    want = {"base": ("base", 0), "sample": ("sample", 1), "verified": ("c_verified", 1), "saved": ("c_saved", 1),
            "accepted": ("ok", 1)}
    assert {n: (r["data"], r["round"]) for n, r in v["refs"].items()} == want
    for n, key in want.items():
        assert v["refs"][n]["version"] == local[key]["id"] and v["refs"][n]["run"] == r1
        assert local[key]["value"] == v["operands"][n]
    s = summary(st, rid)
    assert s["verdict"] == "fail" and s["firstFailure"]["refs"] == v["refs"]
    assert v["spec"]["expr"] == RULE_3["expr"] and v["ruleVersion"]


# ====================================================================== AST-02
def evidence_rule(rid_, ev, **kw):
    return {"id": rid_, "kind": "assert", "check": "evidence", "site": "R", "evidence": ev, **kw}


def test_ast02_missing_and_restricted_evidence_stay_apart_without_disclosure_or_a_green_verdict(st_blank):
    st = st_blank
    x = Restricted(st)
    wf = x.lab.workflow("Plain review", x.graph())
    rules = [evidence_rule("present", ["feedback", "secret"]), evidence_rule("removed", ["feedback", "citation"])]
    p = plan(st, *rules)

    def launch():
        rid = st.launch(wf["revision"], {"draft": st.input("draft", "Text", "the draft")}, mode="debug", plan=p)
        assert st.run(rid)["status"] == "completed"
        return rid

    # the plan's author may not read the Secret: restricted evidence, and a required evidence removed: missing
    assert st.r(access.viewer, st.actor, st.project) == "author"
    rid = launch()
    v = {x["rule"]: x for x in verdicts(st, rid)}
    assert (v["present"]["verdict"], v["present"]["evidence"]) == (
        "unknown", {"feedback": "present", "secret": "restricted"})
    assert (v["removed"]["verdict"], v["removed"]["evidence"]) == (
        "unknown", {"feedback": "present", "citation": "missing"})
    assert "secret" not in v["present"]["operands"] and "secret" not in v["present"]["refs"]
    assert CONFIDENTIAL not in json.dumps(stored(st, rid))  # never stored, not only withheld
    s = summary(st, rid)
    assert s["verdict"] == "unknown" and {u["rule"] for u in s["unknown"]} == {"present", "removed"}
    # the reviewer, authorized, reads the same distinction: the restricted value was never recorded
    rv = {x["rule"]: x for x in verdicts(st, rid, service.REVIEWER)}
    assert rv["present"]["evidence"]["secret"] == "restricted" and rv["removed"]["evidence"]["citation"] == "missing"
    # granted review, the author's next run reads the Secret: present, and only the removed evidence stays missing
    grant(st, st.actor, access.REVIEW, True)
    rid2 = launch()
    v = {x["rule"]: x for x in verdicts(st, rid2)}
    assert (v["present"]["verdict"], v["present"]["evidence"]["secret"]) == ("pass", "present")
    assert CONFIDENTIAL in v["present"]["operands"]["secret"]
    assert v["removed"]["verdict"] == "unknown" and summary(st, rid2)["verdict"] == "unknown"
    # revoked again: the recorded value and the outcome it decided are withheld from every later read
    grant(st, st.actor, access.REVIEW, False)
    v = {x["rule"]: x for x in verdicts(st, rid2)}
    assert (v["present"]["verdict"], v["present"]["evidence"]["secret"]) == ("unknown", "restricted")
    text = json.dumps([verdicts(st, rid2), summary(st, rid2)])
    assert CONFIDENTIAL not in text
    assert summary(st, rid2)["verdict"] == "unknown"
    # the reviewer still reads the recorded pass
    assert {x["rule"]: x["verdict"] for x in verdicts(st, rid2, service.REVIEWER)} == {"present": "pass",
                                                                                      "removed": "unknown"}


@pytest.fixture
def st_blank():
    from studio_support import Studio
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


# ====================================================================== AST-03
REPEATS = {**SEVEN, 6: [79, 79, 79, 76], 7: [79, 69]}
RECUR = {"id": "again", "kind": "assert", "check": "recurrence", "severity": "warning", "site": "Build/Check",
         "hypothesis": "sample", "context": ["base"], "rejected": "!accepted"}


def test_ast03_a_rejected_hypothesis_warns_on_its_first_recurrence_only_and_the_route_is_unchanged():
    plain, dbg = Diag(REPEATS), Diag(REPEATS)
    try:
        ref = plain.launch(130)
        rid = dbg.launch(130, rules=[RECUR])
        st = dbg.st
        assert end(st, rid) == end(plain.st, ref) == ("completed", "target_met", {"verified": 69, "saved": 7})
        assert route(st, rid) == route(plain.st, ref)  # the warning changed nothing the run did
        assert not st.r(lambda db: db.execute("SELECT count(*) FROM gate").fetchone()[0])
        calls = {c[0]: c[1] for c in calls_of(st, rid)}
        got = [(x["run"], x["operands"]["base"], x["operands"]["sample"], x["verdict"]) for x in verdicts(st, rid)]
        assert {x["severity"] for x in verdicts(st, rid)} == {"warning"}  # a failed warning is the warning
        # R6 against 80: 79 rejected, its first recurrence warns, the second one does not; 76 is accepted.
        # R7 changes the baseline to 76: the same 79 there is a new context, not a recurrence
        assert [g for g in got if g[0] in (calls[6], calls[7])] == [
            (calls[6], 80, 79, "pass"), (calls[6], 80, 79, "fail"), (calls[6], 80, 79, "pass"),
            (calls[6], 80, 76, "pass"), (calls[7], 76, 79, "pass"), (calls[7], 76, 69, "pass")]
        assert {g[3] for g in got if g[0] not in (calls[6], calls[7])} == {"pass"}
        warn = next(x for x in verdicts(st, rid) if x["verdict"] == "fail")
        first = next(x for x in verdicts(st, rid) if x["run"] == calls[6])
        assert warn["recurrence"]["of"]["sample"]["version"] == first["refs"]["sample"]["version"]
        assert warn["severity"] == "warning" and warn["required"] is False
        s = summary(st, rid)
        assert s["verdict"] == "pass" and [w["seq"] for w in s["warnings"]] == [warn["seq"]]
    finally:
        plain.st.close()
        dbg.st.close()


# ====================================================================== AST-04
def optional_graph(limit):
    """The Round child with an optional explanation on the rejecting arm: a Decision that only runs when a sample
    is rejected."""
    g = child_graph(limit)
    loop = g["nodes"]["Build"]
    loop["data"]["slower"] = {"type": "Boolean"}
    loop["nodes"]["Accepted"]["next"]["false"] = {"node": "Explain"}
    loop["nodes"]["Explain"] = {"kind": "decision", "op": "gte", "in": {"left": "sample", "right": "b"},
                                "out": {"value": "slower"}, "next": {"done": {"repeat": "Measure"}}}
    return g


def test_ast04_a_skipped_optional_branch_is_recorded_and_invalid_units_are_rejected_before_activation():
    d = Diag({1: [120], 2: [110]}, outer=2)
    try:
        st = d.st
        d.child = st.freeze(st.draft("workflow", "Explained", optional_graph(5)))
        d.parent = st.freeze(st.draft("workflow", "Tune explained", parent_graph(d.child, 2)))
        explain = {"kind": "assert", "site": "Build/Explain", "expr": "slower || sample < b"}
        rules = [dict(explain, id="explain-documented", applicability="only when a sample is rejected"),
                 dict(explain, id="explain-required"),
                 dict(explain, id="explain-optional", severity="warning"),
                 {"id": "gain", "kind": "assert", "site": "Build/Check", "target": "verified", "operator": "<",
                  "expected": 130}]
        rid = d.launch(130, goal=110, rules=rules)
        assert end(st, rid)[:2] == ("completed", "target_met")
        assert not [e for e in st.events(rid) if e["node"] == "Explain"]  # the optional arm never ran
        v = {x["rule"]: x for x in verdicts(st, rid)}
        assert [v[k]["verdict"] for k in ("explain-documented", "explain-required", "explain-optional")] == [
            "skipped"] * 3
        assert all(v[k]["status"] == "skipped" and v[k]["operands"] == {} for k in v if k != "gain")
        assert v["explain-documented"]["spec"]["applicability"] == "only when a sample is rejected"
        assert {x["verdict"] for x in stored(st, rid) if x["rule_id"] != "gain"} == {"unknown"}  # stored as unknown
        s = summary(st, rid)
        # a required check that never applied and documents no applicability keeps the run from passing
        assert s["verdict"] == "unknown" and [u["rule"] for u in s["unknown"]] == ["explain-required"]
        assert sorted(x["rule"] for x in s["skipped"]) == ["explain-documented", "explain-optional",
                                                          "explain-required"]
        assert not s["warnings"] and s["required"]["pass"] == 2  # the gain check passed in both rounds
        # incompatible units: refused at launch, before any run, operation or check exists
        before = counts(st)
        checked = st.r(lambda db: db.execute("SELECT count(*) FROM check_result").fetchone()[0])
        for bad, msg in ((dict(rules[3], id="gain-ms", unit="ms"), "gain-ms compares verified (no unit) in ms"),):
            with pytest.raises(ApiError) as e:
                d.launch(130, rules=[bad])
            assert (e.value.status, e.value.code) == (422, "incompatible_unit")
            assert e.value.message == msg and e.value.details["diagnostics"][0]["path"] == "rules[0].unit"
        assert counts(st) == before
        assert st.r(lambda db: db.execute("SELECT count(*) FROM check_result").fetchone()[0]) == checked
    finally:
        d.st.close()


def test_ast04_units_of_typed_operands_and_malformed_assertions():
    rules = [{"id": "a", "kind": "assert", "site": "M", "target": "spent", "operator": "<=", "expected": 5,
              "unit": "µs"},
             {"id": "b", "kind": "assert", "site": "M", "target": "spent", "operator": "<=", "expected": 5,
              "unit": "ms"},
             {"id": "c", "kind": "assert", "site": "M", "expr": "spent < limit"}]
    d = {"data": {"s": {"type": "Micros"}, "l": {"type": "Millis"}},
         "nodes": {"M": {"in": {"limit": "l"}, "out": {"spent": "s"}}}}
    types = {"Micros": {"kind": "scalar", "base": "integer", "unit": "µs"},
             "Millis": {"kind": "scalar", "base": "integer", "unit": "ms"}}
    assert [(p["rule"], p["message"]) for p in checks.unit_problems(rules, [d], types)] == [
        ("b", "b compares spent (µs) in ms"), ("c", "c compares limit (ms) with spent (µs)")]
    bad = {"id": "x", "kind": "assert", "site": "M", "target": "spent", "operator": "~", "expected": "5"}
    assert [loc for _, loc in checks.problems(bad, "rules[0]")] == ["rules[0].operator", "rules[0].expected"]
    assert checks.problems({"kind": "assert", "check": "guess"}, "r") == [
        ("check is threshold, evidence or recurrence", "r.check")]
