"""Agent Studio debugger navigation (V13 NLP-02, TRC-03, TRC-04, DBG-25, TRC-11; MS1 D02) on real execution: a
selection names one committed event of a run tree (invocation, call path, Loop, local Round and the enclosing
Rounds, operation, attempt, Fork arm) at a timeline cursor; producer, back, previous / next Round, parent and the
four inspection views move it without changing anything. The nested Round fixtures are the performance pack's
(`test_studio_perf_rounds`), the restricted child the isolation one (`test_studio_isolation`)."""
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import access, debug, forks, runs, service

from studio_support import Studio
from test_studio_isolation import (CONFIDENTIAL, Restricted, dispatches, grant, inspect_all, launch,
                                   restricted_parent)
from test_studio_perf_rounds import CHECK_FAULT, SEVEN, Diag, calls_of, counts, end
from test_studio_perf_recovery import Clock
from test_studio_perf_debug import GUESS, NOTE, Private


def nav(st, rid, actor=None, **body):
    return debug.navigate(st.host, actor or st.actor, rid, body)


def event_of(st, rid, run, node, round_, attempt=None, kind=None, loop=None):
    c = debug.cut(st.host, st.actor, rid)
    return next(e for e in c["events"] if e["run"] == run and e["node"] == node and e["round"] == round_
                and (attempt is None or e["attempt"] == attempt) and (kind is None or e["kind"] == kind)
                and (loop is None or e["loop"] == loop))


POSITIONS = {"cursor", "event", "seq", "attempt", "round", "commit", "cut", "head", "newer"}


def values(x, key=None):
    """The non-positional scalar values in a pane (ids, digests and cursors are not values)."""
    if isinstance(x, dict):
        return [v for k, y in x.items() if k not in POSITIONS for v in values(y, k)]
    if isinstance(x, list):
        return [v for y in x for v in values(y, key)]
    return [x] if isinstance(x, (int, float)) and not isinstance(x, bool) else []


def place(sel):
    """What a selection names (everything but how it is shown)."""
    return {k: sel[k] for k in ("invocation", "callPath", "loop", "round", "parents", "node", "op", "attempt", "arm",
                                "event", "version", "cut")}


@pytest.fixture
def seven():
    d = Diag(SEVEN, faults=[CHECK_FAULT])
    d.st.host.clock = Clock()
    d.rid = d.launch(130)
    yield d
    d.st.close()


@pytest.fixture
def two():
    d = Diag({1: [99, 76], 2: [69]}, outer=2, local=2, levels=3)
    d.rid = d.launch(100)
    yield d
    d.st.close()


@pytest.fixture
def priv():
    p = Private()
    yield p
    p.st.close()


@pytest.fixture
def blank():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


# ====================================================================== NLP-02
def test_nlp02_outer_r6_build_r5_check_attempt_2_to_its_producer_and_back_previous_round_and_parent(seven):
    st, rid = seven.st, seven.rid
    r6 = next(c[1] for c in calls_of(st, rid) if c[0] == 6)
    before = counts(st)
    e = event_of(st, rid, r6, "Check", 5, attempt=2)
    a = nav(st, rid, event=e["cursor"])
    s = a["selection"]
    assert (s["invocation"], s["callPath"], s["loop"], s["round"], s["node"], s["attempt"]) == (
        r6, "Tune[6]/Engineer", "Build", 5, "Check", 2)
    assert s["parents"] == [{"invocation": rid, "callPath": "", "event": s["parents"][0]["event"], "loop": "Tune",
                             "round": 6, "node": "Engineer"}]
    assert [x["attempt"] for x in a["pane"]["computation"]["attempts"]] == [1, 2]  # one operation, two attempts
    assert a["pane"]["computation"]["inputs"]["sample"] == 76 and a["pane"]["computation"]["outputs"]["verified"] == 76
    # to the producer of the sample it read: the R5 Measure step of the same call
    p = nav(st, rid, selection=a["token"], command="producer", port="sample")
    assert (p["selection"]["node"], p["selection"]["round"], p["selection"]["invocation"]) == ("Measure", 5, r6)
    assert p["trace"][0]["how"] == "computed" and p["trace"][0]["value"] == 76 and p["back"] == 1
    # and back: the exact call, Loop, Round, operation and attempt are restored
    b = nav(st, rid, selection=p["token"], command="back")
    assert place(b["selection"]) == place(s) and b["back"] == 0
    # Previous Round selects local R4 (the same node of the same call), the parent command the outer R6 call
    prev = nav(st, rid, selection=b["token"], command="previousRound")
    assert (prev["selection"]["round"], prev["selection"]["node"], prev["selection"]["attempt"],
            prev["selection"]["invocation"]) == (4, "Check", 1, r6)
    assert prev["pane"]["computation"]["inputs"]["sample"] == 79
    up = nav(st, rid, selection=prev["token"], command="parent")
    u = up["selection"]
    assert (u["invocation"], u["callPath"], u["loop"], u["round"], u["node"], u["parents"]) == (
        rid, "", "Tune", 6, "Engineer", [])
    assert u["event"] == s["parents"][0]["event"]
    # back twice returns through R4 to the R5 attempt 2 again
    back = nav(st, rid, selection=nav(st, rid, selection=up["token"], command="back")["token"], command="back")
    assert place(back["selection"]) == place(s)
    with pytest.raises(ApiError) as x:
        nav(st, rid, selection=up["token"], command="parent")
    assert (x.value.status, x.value.code) == (409, "no_parent")
    assert counts(st) == before  # navigation reads: nothing ran and nothing was written


# ====================================================================== TRC-03
def test_trc03_the_round_2_current_76_links_to_round_1_verified_its_child_return_and_the_accepted_spill_check(two):
    st, rid = two.st, two.rid
    c = debug.cut(st.host, st.actor, rid)
    base2 = next(v for v in c["versions"] if v["run"] == rid and v["data"] == "base" and v["round"] == 2)
    assert base2["value"] == 76
    a = nav(st, rid, version=base2["version"])
    p = nav(st, rid, selection=a["token"], command="producer")
    chain = p["trace"]
    r1 = next(c_[1] for c_ in calls_of(st, rid) if c_[0] == 1)
    # the new slot version is a copy of R1's verified output (fed back by the repeat)
    assert (chain[0]["how"], chain[0]["data"], chain[0]["round"]) == ("copy", "base", 2)
    assert (chain[1]["data"], chain[1]["round"], chain[1]["value"]) == ("e_verified", 1, 76)
    assert p["selection"]["version"] == chain[1]["version"] and p["selection"]["round"] == 1
    # … which is the caller's projection of its child's return …
    assert chain[1]["how"] == "projection" and chain[1]["child"]["run"] == r1
    assert chain[1]["mapping"] == {"node": "Tune/Engineer", "from": "verified", "to": "e_verified"}
    assert [(x["how"], x["data"]) for x in chain[2:4]] == [("result", "verified"), ("copy", "r_verified")]
    # … published from the accepted check of the spill candidate: both named outputs stay inspectable
    check = chain[4]
    assert (check["how"], check["callPath"], check["round"], check["control"]["node"]) == (
        "computed", "Tune[1]/Engineer", 2, "Check")
    assert {k: v["value"] for k, v in check["outputs"].items()} == {"verified": 76, "saved": 24, "accepted": True}
    plan = next(v for v in c["versions"] if v["run"] == r1 and v["data"] == "plan" and v["round"] == 2)
    assert plan["value"] == "spill"
    for out in check["outputs"].values():
        got = nav(st, rid, version=out["version"])
        assert got["pane"]["data"]["version"]["value"] == out["value"]
    # back restores the original scope: the root, outer Loop R2, the same version
    b = nav(st, rid, selection=p["token"], command="back")
    assert place(b["selection"]) == place(a["selection"])
    assert (b["selection"]["invocation"], b["selection"]["loop"], b["selection"]["round"]) == (rid, "Tune", 2)


# ====================================================================== TRC-04
def test_trc04_the_parent_comparison_in_both_rounds_across_all_four_views_keeps_selection_and_cursor(two):
    st, rid = two.st, two.rid
    target1 = event_of(st, rid, rid, "Target", 1)
    pinned = debug.pin(st.host, st.actor, rid, {"cursor": target1["cursor"] + 1})["cursor"]
    a = nav(st, rid, event=target1["cursor"], cut=pinned)
    ctl = a["pane"]["control"]
    assert ctl["nodeKind"] == "decision" and ctl["predicate"] == {"operands": {"left": 76, "right": 70},
                                                                  "value": {"value": False}}
    # at the pinned cursor R2 is only entered (the repeat): its comparison does not resolve until the selection is live
    early = nav(st, rid, selection=a["token"], command="nextRound")
    assert (early["selection"]["round"], early["pane"]["control"]["kind"]) == (2, "repeat")
    assert early["selection"]["cut"] == pinned and 69 not in values(early["pane"])
    live = nav(st, rid, selection=a["token"], command="live")
    n = nav(st, rid, selection=live["token"], command="nextRound")
    assert n["pane"]["control"]["predicate"] == {"operands": {"left": 69, "right": 70}, "value": {"value": True}}
    assert 69 in values(n["pane"])
    # one effective repeat, then target_met
    met1 = nav(st, rid, event=event_of(st, rid, rid, "Met", 1)["cursor"])["pane"]["control"]
    met2 = nav(st, rid, event=event_of(st, rid, rid, "Met", 2)["cursor"])["pane"]["control"]
    assert (met1["path"], met2["path"]) == ({"case": "false", "route": {"repeat": "Engineer"}},
                                            {"case": "true", "route": {"exit": "target_met"}})
    rep = [e for e in debug.cut(st.host, st.actor, rid)["events"] if e["run"] == rid and e["kind"] == "repeat"]
    assert len(rep) == 1 and end(st, rid)[1] == "target_met"
    r = nav(st, rid, event=rep[0]["cursor"])["pane"]["control"]
    assert r["predicate"]["value"] == {"value": False} and r["path"]["case"] == "false"
    # switching among the four views keeps the selection and the pinned timeline cursor
    sel, tok = a["selection"], a["token"]
    for view, keys in (("data", {"data"}), ("computation", {"computation"}), ("control", {"control"}),
                       ("combined", {"data", "computation", "control"})):
        v = nav(st, rid, selection=tok, command="view", view=view)
        assert set(v["pane"]) == keys and v["selection"]["view"] == view
        assert place(v["selection"]) == place(sel) and v["selection"]["cut"] == pinned and not v["selection"]["live"]
        tok = v["token"]
    assert nav(st, rid, selection=tok, command="view", view="data")["pane"]["data"]["inputs"]["left"]["value"] == 76


# ====================================================================== DBG-25
def test_dbg25_a_carried_value_resolves_producer_mapping_child_predicate_and_path_across_the_cutoff(seven):
    st, rid = seven.st, seven.rid
    _, fork = seven.fork(rid, "dbg25", side="after", round=6, inputs={"goal": 68})
    c = debug.cut(st.host, st.actor, fork)
    base7 = next(v for v in c["versions"] if v["run"] == fork and v["data"] == "base" and v["round"] == 7)
    assert base7["value"] == 76
    chain = debug.producer(st.host, st.actor, fork, base7["version"])["chain"]
    # the fork imported the carried 76 at its cutoff; its history continues in the source run
    assert chain[0]["how"] == "imported" and chain[0]["root"] == fork and chain[0]["origin"]["run"] == rid
    src = chain[1:]
    assert all(x["root"] == rid for x in src)
    assert (src[0]["how"], src[0]["data"], src[0]["round"], src[0]["version"]) == (
        "copy", "base", 7, chain[0]["origin"]["version"])
    # the predicate and the selected path that routed R6 into R7
    assert src[0]["predicate"]["node"] == "Target" and src[0]["predicate"]["round"] == 6
    assert src[0]["predicate"]["operands"] == {"left": 76, "right": 70} and src[0]["predicate"]["value"] == {
        "value": False}
    assert (src[0]["path"]["node"], src[0]["path"]["case"], src[0]["path"]["route"]) == (
        "Met", "false", {"repeat": "Engineer"})
    # the mapping of the R6 call and the child it returned from
    r6 = next(x[1] for x in calls_of(st, rid) if x[0] == 6)
    assert (src[1]["how"], src[1]["data"], src[1]["round"]) == ("projection", "e_verified", 6)
    assert src[1]["mapping"] == {"node": "Tune/Engineer", "from": "verified", "to": "e_verified"}
    assert src[1]["child"]["run"] == r6 and src[1]["child"]["callPath"] == "Tune[6]/Engineer"
    # into the child: its End result, the published value and the accepted check on attempt 2
    assert [x["how"] for x in src[2:]] == ["result", "copy", "computed"]
    assert (src[4]["control"]["node"], src[4]["round"], src[4]["control"]["kind"]) == ("Check", 5, "node")
    # the general run comparison aligns the same Rounds as the fork view (one implementation, named sides)
    cmp = debug.compare_runs(st.host, st.actor, {"a": rid, "b": fork})
    assert cmp["steps"]["firstChange"] == {"round": 7, "node": "Target", "port": "right", "a": 70, "b": 68}
    assert cmp["steps"]["rounds"] == [
        {**{k: v for k, v in r.items() if k not in ("onlySource", "onlyFork", "missing")},
         "onlyA": r["onlySource"], "onlyB": r["onlyFork"], "missing": {"source": "a", "fork": "b"}.get(r["missing"])}
        for r in forks.diff(st.host, st.actor, fork)["rounds"]]
    # navigation follows the same path: from the fork's selection into the source run, and back
    a = nav(st, fork, version=base7["version"])
    p = nav(st, fork, selection=a["token"], command="producer")
    assert p["selection"]["run"] == rid and p["selection"]["version"] == src[0]["version"]
    q = nav(st, fork, selection=p["token"], command="producer")
    assert (q["selection"]["run"], q["selection"]["round"], q["selection"]["node"]) == (
        rid, 6, "Engineer")
    b = nav(st, fork, selection=nav(st, fork, selection=q["token"], command="back")["token"], command="back")
    assert place(b["selection"]) == place(a["selection"]) and b["selection"]["run"] == fork


# ====================================================================== TRC-11
def test_trc11_comparison_and_navigation_history_of_a_hidden_child_run_leak_nothing(blank):
    st = blank
    x = Restricted(st)
    child, parent = restricted_parent(x)
    rid, other = launch(st, parent, draft="the draft"), launch(st, parent, draft="another draft")
    [inv] = [i["run"] for i in st.run(rid)["invocations"]]
    R = service.REVIEWER
    grant(st, st.actor, access.REVIEW, True)

    def reads(who):
        """The comparison with another run (whole and the invocation), the navigation history (cuts, history steps,
        a navigated selection and the producer of the returned value) as `who` reads them."""
        out = {"compare": debug.compare_runs(st.host, who, {"a": rid, "b": other})}
        try:
            out["inv"] = debug.compare_runs(st.host, who, {"a": {"run": rid, "callPath": "C"}, "b": other})
        except ApiError as exc:
            out["inv"] = {"status": exc.status}
        c = debug.cut(st.host, who, rid)
        out["cut"] = c
        out["history"] = [debug.history(st.host, who, rid, c["cursor"], "prev")]
        back = next(v for v in c["versions"] if v["run"] == rid and v["data"] == "back")
        out["producer"] = debug.producer(st.host, who, rid, back["version"])
        a = nav(st, rid, who, version=back["version"])
        out["nav"] = [a, nav(st, rid, who, selection=a["token"], command="producer") if len(
            out["producer"]["chain"]) > 1 else None]
        return out

    for who in (st.actor, R):
        seen = reads(who)
        assert CONFIDENTIAL in json.dumps(seen["inv"]) and CONFIDENTIAL in json.dumps(seen["nav"][1])
        met = next(v for v in seen["cut"]["versions"] if v["run"] == inv and v["data"] == "met")
        assert met["value"] is False  # the reviewer view reads the inferred outcome
    calls_before = dispatches(st)
    # revoke review: values and the inferred outcome are withheld from comparison and navigation alike
    for who in (st.actor, R):
        grant(st, who, access.REVIEW, False)
        again = reads(who)
        assert CONFIDENTIAL not in json.dumps(again), who
        met = next(v for v in again["cut"]["versions"] if v["run"] == inv and v["data"] == "met")
        assert met["value"] == {"restricted": "reviewer"}
        cmp_met = [d for d in again["inv"]["data"] if d["data"] == "met"]
        assert cmp_met and all("a" not in d or d["a"] is None or "value" not in d["a"] for d in cmp_met)
    # hide the child definition from the reviewer: no name, value, timing, count or branch decision escapes
    st.w(access.set_visibility, service.OWNER, st.project, R, child["definition"], False)
    hidden = reads(R)
    assert hidden["inv"] == {"status": 404}
    text = json.dumps(hidden)
    for leak in (inv, "Restricted child", child["definition"], child["revision"], "Plain reviewer", "Check",
                 "rationale", CONFIDENTIAL):
        assert leak not in text, leak
    assert {e["run"] for e in hidden["cut"]["events"]} == {rid}
    assert [x["how"] for x in hidden["producer"]["chain"]] == ["projection"] and \
        hidden["producer"]["chain"][0]["child"] is None
    with pytest.raises(ApiError) as e:
        debug.navigate(st.host, R, rid, {"event": next(x for x in reads(st.actor)["cut"]["events"]
                                                       if x["run"] == inv)["cursor"]})
    assert e.value.status == 404
    assert inspect_all(st, R, rid, inv)["invocation"] == {"status": 404}
    # the owner still reads it all; inspecting invoked nothing
    assert any(e["run"] == inv for e in debug.cut(st.host, st.actor, rid)["events"])
    assert dispatches(st) == calls_before


def test_trc11_the_general_comparison_aligns_rounds_with_the_fork_diffs_access_rules(priv):
    """The comparison's `steps` are the fork diff's alignment, so they carry its access rules: `read` suffices, a
    restricted operand (and one derived from it) is a placeholder that is never compared or named as a change."""
    st, rid = priv.st, priv.rid
    priv.grant("review")
    p = runs.fork_preview(st.host, st.actor, rid, {"round": 6, "inputs": {"note": GUESS}})
    fork = runs.fork_launch(st.host, st.actor, rid, {"token": p["token"], "requestId": "trc-11-cmp"})["run"]
    st.drive(fork)

    def shape(rounds, a, b):
        return [(r["round"], r[a], r[b], r["missing"], [(x["node"], x["outcome"], x["changed"]) for x in r["steps"]])
                for r in rounds]
    full = debug.compare_runs(st.host, st.actor, {"a": rid, "b": fork})["steps"]
    diff = forks.diff(st.host, st.actor, fork)
    assert full["firstChange"] == {"round": 6, "node": "Peek", "port": "left", "a": NOTE, "b": GUESS}
    assert shape(full["rounds"], "onlyA", "onlyB") == shape(diff["rounds"], "onlySource", "onlyFork")
    # review and run revoked, read kept: the same alignment, no restricted value, no change and no first change
    priv.grant("review", False)
    priv.grant("run", False)
    before = counts(st)
    seen = debug.compare_runs(st.host, st.actor, {"a": rid, "b": fork})
    steps = seen["steps"]
    assert all(not x["changed"] for r in steps["rounds"] for x in r["steps"]) and steps["firstChange"] is None
    assert [(r["round"], [x["node"] for x in r["steps"]]) for r in steps["rounds"]] == \
        [(r["round"], [x["node"] for x in r["steps"]]) for r in full["rounds"]]
    assert NOTE not in json.dumps(seen, default=str) and GUESS not in json.dumps(seen, default=str)
    assert shape(steps["rounds"], "onlyA", "onlyB") == shape(forks.diff(st.host, st.actor, fork)["rounds"],
                                                              "onlySource", "onlyFork")
    assert counts(st) == before
    priv.grant("read", False)
    with pytest.raises(ApiError) as e:
        debug.compare_runs(st.host, st.actor, {"a": rid, "b": fork})
    assert e.value.status in (403, 404)
