"""Agent Studio composition (MS1 C02): converting an Agent leaf into a child workflow, extracting a subgraph, per-site
adoption with preview, commit and rollback by a new caller revision, outcome-route repair, call-path verification,
library compatibility and project export / import. Every graph is hand-built in a blank project through the ordinary
service; the harness alone knows the oracles."""
import asyncio
import copy
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import compose, runs, service
from backend.app.workflows.native import grammar
from studio_support import (TAKE_IFACE, TAKE_SKILL, Studio, agent_node, approval_graph, call, loop_graph, s1_graph,
                            w_graph)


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


def convert(st, draft, site="A", key=None, **extra):
    cur = st.r(service.get_draft, st.actor, draft["draft"])
    body = {"requestId": key or st.key("cv"), "draft": draft["draft"], "generation": cur["generation"], "site": site,
            **extra}
    return st.w(compose.convert, st.actor, body), body


def counts(st):
    def q(db):
        return {t: db.execute(f"SELECT count(*) FROM {t} WHERE project_id=?", (st.project,)).fetchone()[0]
                for t in ("definition", "revision", "draft")}
    return st.r(q)


def model_calls(st, rid=None):
    return st.r(lambda db: db.execute("SELECT count(*) FROM dispatch_record WHERE ? IS NULL OR run_id=?",
                                      (rid, rid)).fetchone()[0])


def refused(fn, *args):
    with pytest.raises(ApiError) as e:
        fn(*args)
    return e.value


def pins(st, rev):
    return {p["site"]: p["revision"] for p in st.r(service.get_revision, st.actor, rev)["pins"]}


def depth2(st, rid):
    return [i for i in st.run(rid)["invocations"] if i["depth"] == 2]


# ====================================================================== converting an Agent leaf
def test_native_convert_the_child_keeps_the_leaf_and_runs_equivalently(st):
    a = st.take_agent()
    agent = a["agent"]["revision"]
    flat = st.draft("workflow", "Counter", s1_graph(agent), layout={"nodes": {"A": {"x": 40, "y": 60}}})
    original = st.freeze(flat)
    ins = counter_inputs(st, large=4)
    before = st.launch(original["revision"], ins)
    calls_before = model_calls(st)

    res, _ = convert(st, flat)
    # no model request is made by the conversion itself
    assert model_calls(st) == calls_before
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])
    assert child["number"] == 1 and child["kind"] == "workflow"
    entry = child["body"]["nodes"][child["body"]["entry"]]
    # the first step is the same Agent leaf: same node id, the same Agent revision, the same ports
    assert child["body"]["entry"] == "A" == res["firstNode"]
    assert entry["handler"] == f"agent.{agent}"
    assert set(entry["in"]) == set(TAKE_IFACE["inputs"]) and set(entry["out"]) == set(TAKE_IFACE["outputs"])
    assert pins(st, child["revision"])["nodes.A.handler"] == agent
    # the Agent's configuration is untouched: no new Agent revision, the same model and Skill pins
    assert st.r(service.get_revision, st.actor, agent)["number"] == 1
    assert pins(st, agent) == {"model": a["model"]["revision"], "skill": a["skill"]["revision"]}
    # the caller's node keeps its id, its wiring and its position; done is routed as the child's completed
    d = st.r(service.get_draft, st.actor, flat["draft"])
    node = d["body"]["nodes"]["A"]
    assert node["kind"] == "workflowAgent" and node["workflow"] == {"id": res["child"]["definition"], "revision": 1}
    assert node["in"] == {"remaining": "count", "width": "small"}
    assert node["out"] == {"left": "a_left", "taken": "a_taken"}
    assert node["next"] == {"completed": {"node": "B"}} and res["outcomes"] == {"done": "completed"}
    assert d["layout"]["nodes"]["A"] == {"x": 40, "y": 60}
    assert res["originMap"] == {"A": "A"}
    # equivalent results before extending: the same outputs and the same number of model requests
    converted = st.freeze(flat)
    after = st.launch(converted["revision"], ins)
    assert st.run(after)["status"] == "completed"
    assert pair(st, after) == pair(st, before) == (7, 2)
    assert model_calls(st, after) == model_calls(st, before) == 2
    calls = depth2(st, after)
    assert [(runs.author_path(c["callPath"]), c["workflow"]) for c in calls] == [("A", res["child"]["revision"])]


def counter_with_ends(st):
    a = st.take_agent()
    return a, st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"]))


def test_native_convert_a_failed_conversion_leaves_no_partial_change(st, monkeypatch):
    a, flat = counter_with_ends(st)
    st.save(flat, st.r(service.get_draft, st.actor, flat["draft"])["body"], {"nodes": {"A": {"x": 1, "y": 2}}})
    before, draft_before = counts(st), st.r(service.get_draft, st.actor, flat["draft"])

    def broken(*args, **kwargs):
        raise OSError("disk full")
    # the write fails after the child definition, revision and draft were created and before the caller is saved
    monkeypatch.setattr(service, "update_draft", broken)
    with pytest.raises(OSError):
        convert(st, flat, key="cv-fail")
    monkeypatch.undo()
    assert counts(st) == before
    assert st.r(service.get_draft, st.actor, flat["draft"]) == draft_before
    # a refused conversion (an Agent with two outcomes) changes nothing either
    two = st.component("agent", "Two", {**st.r(service.get_revision, st.actor, a["agent"]["revision"])["body"],
                                        "interface": {**TAKE_IFACE, "outcomes": {"done": ["left", "taken"],
                                                                                 "rejected": []}}})
    body = draft_before["body"]
    body["nodes"]["A"]["handler"] = f"agent.{two['revision']}"
    body["nodes"]["A"]["next"]["rejected"] = {"node": "B"}
    st.save(flat, body)
    before, draft_before = counts(st), st.r(service.get_draft, st.actor, flat["draft"])
    e = refused(convert, st, flat)
    assert e.status == 422 and [d["code"] for d in e.details["diagnostics"]] == ["outcome_translation"]
    assert counts(st) == before and st.r(service.get_draft, st.actor, flat["draft"]) == draft_before
    # the retry of the failed request (same key) now succeeds once
    st.save(flat, s1_graph(a["agent"]["revision"]))
    res, _ = convert(st, flat, key="cv-fail")
    assert counts(st)["definition"] == before["definition"] + 1 and not res.get("replayed")


def test_wfa15_one_draft_group_replay_conflict_and_no_stale_adoption(st, monkeypatch):
    a, flat = counter_with_ends(st)
    base = counts(st)

    def interrupted(*args, **kwargs):
        raise RuntimeError("process stopped before commit")
    # interrupted before commit: zero draft groups
    monkeypatch.setattr(service, "update_draft", interrupted)
    with pytest.raises(RuntimeError):
        convert(st, flat, key="cv-1")
    monkeypatch.undo()
    assert counts(st) == base
    # committed, then the reply is lost: the retry returns the identical ids, still one draft group
    first, req = convert(st, flat, key="cv-1")
    again = st.w(compose.convert, st.actor, req)
    assert again["replayed"] and {k: v for k, v in again.items() if k != "replayed"} == first
    assert counts(st) == {"definition": base["definition"] + 1, "revision": base["revision"] + 1,
                          "draft": base["draft"] + 1}
    # the same key with another request digest is a conflict and changes nothing
    e = refused(st.w, compose.convert, st.actor, dict(req, site="B"))
    assert (e.status, e.code) == (409, "request_conflict")
    # a parent edit races a conversion read from the earlier generation: the conversion is stale, the edit stays
    other = st.take_agent("Other")
    cur = st.r(service.get_draft, st.actor, flat["draft"])
    body = copy.deepcopy(cur["body"])
    body["nodes"]["B"]["handler"] = f"agent.{other['agent']['revision']}"
    st.save(flat, body)
    snapshot = counts(st)
    e = refused(st.w, compose.convert, st.actor, {"requestId": "cv-2", "draft": flat["draft"],
                                                  "generation": cur["generation"], "site": "B"})
    assert (e.status, e.code) == (409, "stale_generation")
    assert counts(st) == snapshot
    # the independently saved pin is still readable, in the draft and in the revision frozen from it
    assert st.r(service.get_draft, st.actor, flat["draft"])["body"]["nodes"]["B"]["handler"] == \
        f"agent.{other['agent']['revision']}"
    fr = st.freeze(flat)
    assert pins(st, fr["revision"])["nodes.B.handler"] == other["agent"]["revision"]
    assert pins(st, fr["revision"])["nodes.A.workflow"] == first["child"]["revision"]


# ====================================================================== binding one site: preview, commit, rollback
def take_all(body):
    """W revision 2: the leaf takes everything that remains (width is bound to remaining)."""
    body["nodes"]["A"]["in"]["width"] = "remaining"


def two_sites(st):
    a = st.take_agent()
    W1 = st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))
    P1 = st.freeze(st.draft("workflow", "Caller", loop_graph(call(W1))))
    return a, W1, P1


def preview(st, rev, site, target, **extra):
    return st.r(compose.preview_binding, st.actor, {"revision": rev, "site": site, "target": target, **extra})


def adopt(st, rev, site, target, key=None, **extra):
    pv = preview(st, rev, site, target, **{k: v for k, v in extra.items() if k == "repair"})
    body = {"requestId": key or st.key("adopt"), "revision": rev, "site": site, "target": target,
            "token": pv["token"], **extra}
    return st.w(compose.commit_binding, st.actor, body), body


def site_revisions(st, rid):
    return sorted({(runs.author_path(i["callPath"]).split("/")[-1], i["workflow"]) for i in depth2(st, rid)})


def test_native_workflow_reuse_two_sites_preview_edit_one_and_refuse_recursion(st):
    a, W1, P1 = two_sites(st)
    W2 = st.edit(W1["revision"], take_all)
    assert pins(st, P1["revision"]) == {"nodes.Loop/A.workflow": W1["revision"], "nodes.Loop/B.workflow": W1["revision"]}
    rid = st.launch(P1["revision"], counter_inputs(st))
    assert len({i["run"] for i in depth2(st, rid)}) == 6  # two sites, three rounds: distinct invocations
    pv = preview(st, P1["revision"], "nodes.Loop/A.workflow", W2["revision"])
    assert pv["runnable"] and pv["diagnostics"] == []
    assert pv["from"]["number"] == 1 and pv["to"]["number"] == 2
    assert pv["node"]["from"]["workflow"] == {"id": W1["definition"], "revision": 1}
    assert pv["node"]["to"]["workflow"] == {"id": W1["definition"], "revision": 2}
    assert pv["kept"] == {"in": ["remaining", "width"], "out": ["left", "taken"], "next": ["completed"]}
    assert pv["otherSites"] == [{"site": "nodes.Loop/B.workflow", "revision": 1}]
    assert [c["node"] for c in pv["versions"]["nodes"]] == ["A"]
    assert pv["dependencies"] == {"from": ["W r1"], "to": ["W r2"]}
    # preview stores nothing
    assert counts(st)["revision"] == 6
    res, _ = adopt(st, P1["revision"], "nodes.Loop/A.workflow", W2["revision"])
    assert res["activated"] and res["number"] == 2
    assert pins(st, res["revision"]) == {"nodes.Loop/A.workflow": W2["revision"],
                                         "nodes.Loop/B.workflow": W1["revision"]}
    # the recursive reference is refused at the site, with the path
    rec = st.draft_from(W2["revision"])
    body = loop_graph(call({"definition": P1["definition"], "number": 2}))
    st.save(rec, body)
    v = st.validate(rec)
    cyc = [d for d in v["diagnostics"] if d["code"] == "call_cycle"]
    assert len(cyc) == 1 and cyc[0]["path"] == "nodes.Loop/A.workflow"
    assert "W (this draft) → Caller r2 (at nodes.Loop/A.workflow) → W r2 (at nodes.Loop/A.workflow)" in cyc[0]["message"]
    e = refused(st.freeze, rec)
    assert e.status == 422 and "call_cycle" in [d["code"] for d in e.details["diagnostics"]]


def test_wfa05_each_site_pins_an_exact_version_choices_are_visible_data_and_another_caller_keeps_its_pin(st):
    a, W1, P1 = two_sites(st)
    other = st.freeze(st.draft("workflow", "Other caller", loop_graph(call(W1))))
    # the child gets a saved Single Agent and a new one created for it
    new_agent = st.agent("Fresh", TAKE_IFACE, TAKE_SKILL)

    def second_agent(body):
        body["nodes"]["A"]["handler"] = f"agent.{new_agent['agent']['revision']}"
    W2 = st.edit(W1["revision"], second_agent)
    assert pins(st, W2["revision"])["nodes.A.handler"] == new_agent["agent"]["revision"]
    ps = pins(st, P1["revision"])
    assert set(ps) == {"nodes.Loop/A.workflow", "nodes.Loop/B.workflow"}
    pv = preview(st, P1["revision"], "nodes.Loop/A.workflow", W2["revision"])
    # the input choices are the data records visible at the site (the workflow's and its Loop's) of the port's type
    body = st.r(service.get_revision, st.actor, P1["revision"])["body"]
    visible = set(body["data"]) | set(body["nodes"]["Loop"]["data"])
    ints = {k for k in visible if (body["data"].get(k) or body["nodes"]["Loop"]["data"].get(k))["type"] == "Integer"}
    assert set(pv["choices"]["remaining"]) == set(pv["choices"]["width"]) == ints
    assert "rem" in pv["choices"]["remaining"] and "round" not in pv["choices"]["remaining"]
    # a binding to a record the site cannot see is refused with its location
    flat = st.freeze(st.draft("workflow", "Flat caller", s1_graph(a["agent"]["revision"])))
    caller = st.edit(flat["revision"], lambda b: b["nodes"].__setitem__("A", call(W1)(
        {"remaining": "count", "width": "small"}, {"left": "a_left", "taken": "a_taken"}, {"done": {"node": "B"}})))
    bad = preview(st, caller["revision"], "nodes.A.workflow", W2["revision"], repair={"in": {"width": "rem"}})
    assert [(d["path"], d["code"]) for d in bad["diagnostics"]][:1] == [("nodes.A.in.width", "invisible_data")]
    assert not bad["runnable"]
    res, _ = adopt(st, P1["revision"], "nodes.Loop/A.workflow", W2["revision"])
    after = pins(st, res["revision"])
    assert after["nodes.Loop/A.workflow"] == W2["revision"] and after["nodes.Loop/B.workflow"] == W1["revision"]
    # the unrelated caller keeps its pin; it has no new revision
    assert pins(st, other["revision"]) == {"nodes.Loop/A.workflow": W1["revision"],
                                           "nodes.Loop/B.workflow": W1["revision"]}
    assert st.r(compose.site_history, st.actor, other["revision"], "nodes.Loop/A.workflow")[-1]["number"] == 1


def held_run(st, P, W):
    plan = runs.create_plan(st.host, st.actor, {"project": st.project, "rules": [
        {"id": "stop", "kind": "break", "site": "A", "call": "Loop[2]/A", "workflow": W["revision"]}]})
    rid = st.launch(P["revision"], counter_inputs(st), mode="debug", plan=plan["plan"])
    assert st.run(rid)["status"] == "waiting"
    return rid


def resume(st, rid):
    gate = st.run(rid)["gate"]
    return asyncio.run(runs.command(st.host, st.actor, rid, {"command": "continue", "gate": gate["gate"]}))


def test_wfa12_adopt_at_one_site_then_roll_back_by_a_new_caller_revision(st):
    a, W1, P1 = two_sites(st)
    W2 = st.edit(W1["revision"], take_all)
    running = held_run(st, P1, W1)
    res, _ = adopt(st, P1["revision"], "nodes.Loop/A.workflow", W2["revision"])
    P2 = res["revision"]
    # only the selected site changed
    b1, b2 = (st.r(service.get_revision, st.actor, r)["body"] for r in (P1["revision"], P2))
    b1["nodes"]["Loop"]["nodes"]["A"]["workflow"]["revision"] = 2
    assert b1 == b2
    # the running operation keeps revision 1 at both sites
    assert resume(st, running)["status"] == "completed"
    assert site_revisions(st, running) == [("A", W1["revision"]), ("B", W1["revision"])]
    assert pair(st, running) == (0, 1)
    # new calls at the selected site use revision 2, the sibling stays at 1
    new = st.launch(P2, counter_inputs(st))
    assert site_revisions(st, new) == [("A", W2["revision"]), ("B", W1["revision"])]
    assert pair(st, new) == (0, 0)
    # an unrelated edit, then the rollback: a new caller revision that keeps the edit
    P3 = st.edit(P2, lambda b: b["nodes"]["Loop"].__setitem__("maxIterations", 5))
    rb = st.w(compose.rollback, st.actor, {"requestId": "rb-1", "revision": P3["revision"],
                                           "site": "nodes.Loop/A.workflow"})
    assert rb["activated"] and rb["created"] and rb["number"] == 4 and rb["restored"] == {"from": 1}
    P4 = st.r(service.get_revision, st.actor, rb["revision"])
    assert P4["body"]["nodes"]["Loop"]["maxIterations"] == 5
    assert pins(st, P4["revision"]) == {"nodes.Loop/A.workflow": W1["revision"],
                                        "nodes.Loop/B.workflow": W1["revision"]}
    hist = st.r(compose.site_history, st.actor, P4["revision"], "nodes.Loop/A.workflow")
    assert [(h["number"], h["binding"]["number"]) for h in hist] == [(1, 1), (2, 2), (3, 2), (4, 1)]
    after = st.launch(P4["revision"], counter_inputs(st))
    assert site_revisions(st, after) == [("A", W1["revision"]), ("B", W1["revision"])]
    # the earlier runs still read their own revisions
    assert site_revisions(st, new) == [("A", W2["revision"]), ("B", W1["revision"])]


def test_agt04_a_restarted_run_resumes_its_pinned_child_and_only_the_selected_site_updates(st):
    a, W1, P1 = two_sites(st)
    W2 = st.edit(W1["revision"], take_all)
    running = held_run(st, P1, W1)
    res, _ = adopt(st, P1["revision"], "nodes.Loop/B.workflow", W2["revision"])
    st.restart()
    assert resume(st, running)["status"] == "completed"
    assert site_revisions(st, running) == [("A", W1["revision"]), ("B", W1["revision"])]
    new = st.launch(res["revision"], counter_inputs(st))
    assert site_revisions(st, new) == [("A", W1["revision"]), ("B", W2["revision"])]
    assert pins(st, res["revision"]) == {"nodes.Loop/A.workflow": W1["revision"],
                                         "nodes.Loop/B.workflow": W2["revision"]}


def partial_child(st, a):
    """A child with the leaf's ports that returns completed or partial (a local Loop with a budget)."""
    from studio_support import enclosing_graph
    W = st.freeze(st.draft("workflow", "Inner", w_graph(a["agent"]["revision"])))
    return st.freeze(st.draft("workflow", "Two returns", enclosing_graph(W)))


def test_agt02_replacing_a_leaf_with_a_two_return_child_requires_route_repair(st):
    a = st.take_agent()
    flat = st.freeze(st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"])))
    child = partial_child(st, a)
    ins = counter_inputs(st, large=4)
    earlier = st.launch(flat["revision"], ins)
    pv = preview(st, flat["revision"], "nodes.A.handler", child["revision"])
    route = [d for d in pv["diagnostics"] if d["code"] == "route_repair"]
    assert len(route) == 1 and route[0]["path"] == "nodes.A.next" and route[0]["repair"]
    assert route[0]["unrouted"] == ["completed", "partial"] and route[0]["lost"] == ["done"]
    assert pv["kept"]["next"] == [] and not pv["runnable"]
    assert pv["node"]["to"]["kind"] == "workflowAgent" and pv["node"]["to"]["next"] == {}
    # activation is refused until every return is routed; nothing changes
    before = counts(st)
    e = refused(adopt, st, flat["revision"], "nodes.A.handler", child["revision"])
    assert (e.status, e.code) == (422, "binding_invalid") and counts(st) == before
    # the repair names a destination for each return
    repair = {"next": {"completed": {"node": "B"}, "partial": {"node": "B"}}}
    res, _ = adopt(st, flat["revision"], "nodes.A.handler", child["revision"], repair=repair)
    assert res["activated"] and res["number"] == 2
    node = st.r(service.get_revision, st.actor, res["revision"])["body"]["nodes"]["A"]
    assert node["workflow"] == {"id": child["definition"], "revision": 1} and node["next"] == repair["next"]
    assert pins(st, res["revision"])["nodes.A.workflow"] == child["revision"]
    # the existing saved revision still runs, unchanged
    again = st.launch(flat["revision"], ins)
    assert st.run(again)["status"] == "completed" and pair(st, again) == pair(st, earlier) == (7, 2)
    assert "nodes.A.handler" in pins(st, flat["revision"])


def test_wfa07_done_reaches_the_successor_and_an_ambiguous_translation_stays_a_draft(st):
    a = st.take_agent()
    flat = st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"]))
    res, _ = convert(st, flat)
    assert res["outcomes"] == {"done": "completed"}
    rid = st.launch(st.freeze(flat)["revision"], counter_inputs(st, large=4))
    root = [(e["kind"], e["node"], e["outcome"]) for e in st.events(rid) if e["run"] == rid]
    assert root.index(("return", "A", "completed")) + 1 == root.index(("node", "B", "done"))
    assert pair(st, rid) == (7, 2)
    # a three-outcome leaf is not converted: no outcome is folded into completed
    three = st.component("agent", "Three", {**st.r(service.get_revision, st.actor, a["agent"]["revision"])["body"],
                                            "interface": {**TAKE_IFACE, "outcomes": {"done": ["left", "taken"],
                                                                                     "partial": ["left"],
                                                                                     "rejected": []}}})
    tri = s1_graph(three["revision"])
    tri["nodes"]["A"]["next"] |= {"partial": {"node": "B"}, "rejected": {"node": "B"}}
    d3 = st.draft("workflow", "Three ways", tri)
    e = refused(convert, st, d3)
    diag = e.details["diagnostics"][0]
    assert (diag["code"], diag["path"]) == ("outcome_translation", "nodes.A.next")
    assert "done, partial, rejected" in diag["message"] and diag["repair"]
    # binding the leaf to a child that returns completed and partial without translating every outcome: the
    # candidate is kept as a draft, and that draft cannot be frozen until it is repaired
    flat2 = st.freeze(st.draft("workflow", "Counter two", s1_graph(a["agent"]["revision"])))
    child = partial_child(st, a)
    kept, _ = adopt(st, flat2["revision"], "nodes.A.handler", child["revision"],
                    repair={"next": {"completed": {"node": "B"}}}, asDraft=True)
    assert not kept["activated"] and "revision" not in kept
    assert [d["code"] for d in kept["diagnostics"] if d["severity"] == "error"][:1] == ["route_repair"]
    draft = st.r(service.get_draft, st.actor, kept["draft"])
    assert draft["body"]["nodes"]["A"]["next"] == {"completed": {"node": "B"}}
    e = refused(st.freeze, {"draft": kept["draft"]})
    assert e.status == 422
    assert st.r(lambda db: db.execute("SELECT max(number) FROM revision WHERE def_id=?",
                                      (flat2["definition"],)).fetchone()[0]) == 1
    body = draft["body"]
    body["nodes"]["A"]["next"]["partial"] = {"node": "B"}
    st.save({"draft": kept["draft"]}, body)
    assert st.freeze({"draft": kept["draft"]})["number"] == 2


def new_revision(st, definition, body):
    d = st.w(service.create_draft, st.actor, {"project": st.project, "definition": definition, "body": body})
    return st.freeze(d)


def shared_skill(st):
    sk = st.skill("Shared skill", TAKE_SKILL)
    mo = st.model("Shared model")
    agents = [st.component("agent", name, {"interface": TAKE_IFACE, "instructions": f"You are {name}.",
                                           "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                           "policy": None}) for name in ("First", "Second")]
    return sk, mo, agents


def digest(st, rev):
    return st.r(service.get_revision, st.actor, rev)["digest"]


def test_lib01_a_new_skill_revision_changes_no_binding_until_one_caller_adopts_it(st):
    sk, mo, (first, second) = shared_skill(st)
    digests = {r["revision"]: digest(st, r["revision"]) for r in (first, second)}
    # a saved draft and a new revision of the Skill change neither caller
    d = st.w(service.create_draft, st.actor, {"project": st.project, "fromRevision": sk["revision"]})
    st.save(d, d["body"])
    sk2 = new_revision(st, sk["definition"], {"root": "take-width", "files": {"SKILL.md": {
        "text": TAKE_SKILL.replace("Take up to width", "Take at most width")}}})
    assert sk2["number"] == 2
    for r in (first, second):
        assert pins(st, r["revision"])["skill"] == sk["revision"] and digest(st, r["revision"]) == digests[r["revision"]]
    pv = preview(st, first["revision"], "skill", sk2["revision"])
    assert pv["runnable"] and pv["node"] == {"from": sk["revision"], "to": sk2["revision"]}
    res, _ = adopt(st, first["revision"], "skill", sk2["revision"])
    assert res["activated"] and res["number"] == 2
    assert pins(st, res["revision"]) == {"skill": sk2["revision"], "model": mo["revision"]}
    assert digest(st, res["revision"]) != digests[first["revision"]]
    # only the selected caller: the other Agent has no new revision and the same digest
    latest = st.r(lambda db: db.execute("SELECT max(number) FROM revision WHERE def_id=?",
                                        (second["definition"],)).fetchone()[0])
    assert latest == 1 and digest(st, second["revision"]) == digests[second["revision"]]
    assert pins(st, second["revision"])["skill"] == sk["revision"]


def test_lib02_two_previews_race_one_revision_wins_and_the_lost_reply_replays(st):
    sk, mo, (first, _) = shared_skill(st)
    sk2 = new_revision(st, sk["definition"], {"root": "take-width", "files": {"SKILL.md": {
        "text": TAKE_SKILL.replace("Take up to width", "Take at most width")}}})
    mo2 = new_revision(st, mo["definition"], {"provider": "provider.expr@1", "settings": {"seed": 3}})
    p1 = preview(st, first["revision"], "skill", sk2["revision"])
    p2 = preview(st, first["revision"], "model", mo2["revision"])
    assert p1["head"] == p2["head"] == {"revision": first["revision"], "number": 1}
    win = {"requestId": "win", "revision": first["revision"], "site": "skill", "target": sk2["revision"],
           "token": p1["token"]}
    res = st.w(compose.commit_binding, st.actor, win)
    assert res["activated"] and res["number"] == 2 and res["by"] == st.actor
    # the other preview is stale: the head moved
    e = refused(st.w, compose.commit_binding, st.actor, {"requestId": "lose", "revision": first["revision"],
                                                         "site": "model", "target": mo2["revision"],
                                                         "token": p2["token"]})
    assert (e.status, e.code) == (409, "stale_head") and e.details["head"]["number"] == 2
    # the winner's reply was lost: the retry returns the original receipt, still one new revision
    again = st.w(compose.commit_binding, st.actor, win)
    assert again["replayed"] and {k: v for k, v in again.items() if k != "replayed"} == res
    assert st.r(lambda db: db.execute("SELECT count(*) FROM revision WHERE def_id=?",
                                      (first["definition"],)).fetchone()[0]) == 2
    # a token from another preview is refused
    e = refused(st.w, compose.commit_binding, st.actor, {"requestId": "t", "revision": res["revision"],
                                                         "site": "model", "target": mo2["revision"],
                                                         "token": p2["token"]})
    assert e.code == "stale_preview"


def test_adp02_a_model_lacking_a_required_capability_is_marked_and_not_activated(st):
    sk = st.skill("Take skill", TAKE_SKILL)
    mo = st.model("Model", {"seed": 5})
    agent = st.component("agent", "Needs text", {"interface": TAKE_IFACE, "instructions": "Take.", "needs": ["text"],
                                                 "model": mo["revision"], "skill": sk["revision"], "tools": [],
                                                 "policy": None})
    wf = st.freeze(st.draft("workflow", "Counter", s1_graph(agent["revision"])))
    ins = counter_inputs(st, large=4)
    earlier = st.launch(wf["revision"], ins)
    # revision 2 of the model offers structured output only
    mo2 = new_revision(st, mo["definition"], {"provider": "provider.expr@1", "settings": {"seed": 5},
                                              "capabilities": ["structured"]})
    pv = preview(st, agent["revision"], "model", mo2["revision"])
    probs = [d for d in pv["diagnostics"] if d["code"] == "missing_capability"]
    assert len(probs) == 1 and probs[0]["path"] == "model" and "text" in probs[0]["message"] and probs[0]["repair"]
    assert not pv["runnable"]
    before = counts(st)
    e = refused(adopt, st, agent["revision"], "model", mo2["revision"])
    assert e.code == "binding_invalid" and counts(st) == before
    assert pins(st, agent["revision"])["model"] == mo["revision"]
    # the earlier run keeps its own settings: its release still pins revision 1 with seed 5
    assert st.r(service.get_revision, st.actor, pins(st, agent["revision"])["model"])["body"]["settings"] == {"seed": 5}
    again = st.launch(wf["revision"], ins)
    assert pair(st, again) == pair(st, earlier) == (7, 2)
    assert st.run(earlier)["revision"] == wf["revision"]


# ====================================================================== conversion: configuration, round trip, ports
VALIDATE_SKILL = """---
name: margin-check
description: The margin of a score over a threshold.
parameters: [score, threshold]
outputs:
  value: "score - threshold"
---
# Margin check

Return `value = score - threshold`.
"""
VALIDATE_IFACE = {"inputs": {"score": "Integer", "threshold": "Integer"}, "outputs": {"value": "Integer"},
                  "outcomes": {"done": ["value"]}}


def validator(st):
    sk = st.skill("Margin skill", VALIDATE_SKILL)
    mo = st.model("Tuned model", {"seed": 42})
    tool = st.component("tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read"})
    pol = st.component("policy", "Read only", {"allow": ["read"], "budget": 50})
    ag = st.component("agent", "Validator", {
        "interface": VALIDATE_IFACE, "instructions": "Report the margin; never round.", "model": mo["revision"],
        "skill": sk["revision"], "tools": [tool["revision"]], "policy": pol["revision"],
        "x-extension": {"opaque": [1, {"kept": True}]}})
    graph = {"schemaVersion": 4, "registry": "studio@1", "entry": "Check", "returns": ["completed"],
             "data": {"score": {"type": "Integer", "input": "score"},
                      "threshold": {"type": "Integer", "literal": 3},
                      "margin": {"type": "Integer"}, "result": {"type": "Integer"}},
             "nodes": {"Check": agent_node(ag["revision"], {"score": "score", "threshold": "threshold"},
                                           {"value": "margin"}, {"done": {"node": "End"}}),
                       "End": {"kind": "end", "handler": "core.value-end@1", "in": {"value": "margin"},
                               "out": {"value": "result"}}}}
    return ag, tool, pol, graph


def effective(st, body):
    """The complete effective configuration of every Agent a body reaches: its role (instructions, Skill, model),
    the authority it holds and the node bindings of its sites."""
    def read(db):
        realm = compose.Realm(db, st.project, body)
        roles = {h.name: (h.role.title, h.role.instructions, h.role.skill, h.role.model)
                 for h in realm.reg.handlers.values() if h.kind == "agent"}
        return roles, realm.authority()
    return st.r(read)


def test_wfa01_conversion_keeps_the_complete_effective_configuration_without_a_model_request(st):
    ag, tool, pol, graph = validator(st)
    d = st.draft("workflow", "Gate", graph)
    roles, auth = effective(st, graph)
    calls = model_calls(st)
    res, _ = convert(st, d, site="Check")
    assert model_calls(st) == calls
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])
    croles, cauth = effective(st, child["body"])
    # the same Agent revision with the same role, Skill, model, tools, policy and opaque extension
    assert croles == roles and len(roles) == 1
    assert [(x["agent"], x["allow"], x["tools"]) for x in cauth] == [(x["agent"], x["allow"], x["tools"]) for x in auth]
    assert cauth[0]["tools"] == [f"{tool['revision']}:read"] and cauth[0]["allow"] == ["read"]
    assert st.r(service.get_revision, st.actor, ag["revision"])["body"]["x-extension"] == {"opaque": [1, {"kept": True}]}
    # the 3 threshold stays the leaf's literal (copied into the child); the score becomes the child's input
    assert child["body"]["data"]["threshold"] == {"type": "Integer", "literal": 3}
    assert child["body"]["nodes"]["Check"]["in"] == {"score": "score", "threshold": "threshold"}
    assert child["body"]["data"]["score"] == {"type": "Integer", "input": "score"}
    assert res["presence"] == {"score": "bound", "threshold": "literal"}
    call_node = st.r(service.get_draft, st.actor, d["draft"])["body"]["nodes"]["Check"]
    assert call_node["in"] == {"score": "score"} and call_node["out"] == {"value": "margin"}
    # the child opens as its own draft with the Agent as its entry
    cd = st.r(service.get_draft, st.actor, res["child"]["draft"])
    assert cd["body"]["entry"] == res["firstNode"] == "Check" and cd["baseRevision"] == res["child"]["revision"]
    # the caller's effective configuration is unchanged through the call
    proles, pauth = effective(st, st.r(service.get_draft, st.actor, d["draft"])["body"])
    assert proles == roles and [x["sites"] for x in pauth] == [["Check>Check"]]
    rid = st.launch(st.freeze(d)["revision"], {"score": st.input("score", "Integer", 10)})
    assert st.outputs(rid) == {"value": 7} and model_calls(st, rid) == 1


def test_wfa02_unsaved_edits_survive_the_conversion_and_the_prior_node_is_returned(st):
    a, flat = counter_with_ends(st)
    saved = st.r(service.get_draft, st.actor, flat["draft"])
    # the editor's unsaved edit (B reads large) and viewport travel with the conversion and are saved with it
    edited = copy.deepcopy(saved["body"])
    edited["nodes"]["B"]["in"]["width"] = "large"
    layout = {"nodes": {"A": {"x": 10, "y": 20}, "B": {"x": 300, "y": 20}}, "viewport": {"x": -5, "y": 7, "zoom": 1.5}}
    res, _ = convert(st, flat, body=edited, layout=layout)
    after = st.r(service.get_draft, st.actor, flat["draft"])
    assert after["body"]["nodes"]["B"]["in"]["width"] == "large" and after["layout"] == layout
    assert after["generation"] == saved["generation"] + 1 == res["generation"]
    # the exact prior node is part of the reply: restoring it gives back the edited body unchanged
    assert res["before"] == edited["nodes"]["A"]
    restored = copy.deepcopy(after["body"])
    restored["nodes"]["A"] = res["before"]
    assert restored == edited
    rid = st.launch(st.freeze(flat)["revision"], counter_inputs(st, large=4))
    assert pair(st, rid) == (5, 4)


def test_convert_keeps_the_consumers_and_an_unbound_optional_input(st):
    sk = st.skill("Opt skill", TAKE_SKILL)
    mo = st.model("Opt model")
    iface = {"inputs": {"remaining": "Integer", "width": "Integer", "hint": {"type": "Text", "required": False}},
             "outputs": {"left": "Integer", "taken": "Integer"}, "outcomes": {"done": ["left", "taken"]}}
    ag = st.component("agent", "Optional", {"interface": iface, "instructions": "Take.", "model": mo["revision"],
                                            "skill": sk["revision"], "tools": [], "policy": None})
    graph = s1_graph(ag["revision"])
    # both outputs of A have two consumers (B and the Add task)
    graph["data"]["sum"] = {"type": "Integer"}
    graph["nodes"]["A"]["next"] = {"done": {"node": "Sum"}}
    graph["nodes"]["Sum"] = {"kind": "task", "handler": "core.add@1", "in": {"left": "a_left", "right": "a_taken"},
                             "out": {"value": "sum"}, "next": {"done": {"node": "B"}}}
    d = st.draft("workflow", "Consumers", graph)
    ins = counter_inputs(st, large=4)
    before = st.launch(st.freeze(d)["revision"], ins)
    res, _ = convert(st, d)
    # the external ids stay: the node id, the public port ids and the data ids its consumers read
    assert res["ports"] == {"left": "left", "taken": "taken"} and res["firstNode"] == "A"
    body = st.r(service.get_draft, st.actor, d["draft"])["body"]
    assert body["nodes"]["A"]["out"] == {"left": "a_left", "taken": "a_taken"}
    assert body["nodes"]["Sum"]["in"] == {"left": "a_left", "right": "a_taken"}
    assert body["nodes"]["B"]["in"]["remaining"] == "a_left"
    # the absent optional input stays absent: not a child input, unbound at the leaf
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])["body"]
    assert res["presence"]["hint"] == "absent" and "hint" not in child["nodes"]["A"]["in"]
    assert "hint" not in child["data"] and "hint" not in body["nodes"]["A"]["in"]
    after = st.launch(st.freeze(d)["revision"], ins)
    assert st.outputs(after) == st.outputs(before) and st.run(after)["status"] == st.run(before)["status"]

    def sums(rid):
        return [v for v in runs.data(st.host, st.actor, rid)["versions"] if v["data"] == "sum"]
    assert [v["sha256"] for v in sums(after)] == [v["sha256"] for v in sums(before)] and len(sums(after)) == 1
    # the pass-through End runs once per call, the Agent once
    inner = depth2(st, after)
    assert len(inner) == 1
    ev = [(e["kind"], e["node"]) for e in st.events(after) if e["run"] == inner[0]["run"]]
    assert ev.count(("node", "A")) == 1 and ev.count(("end", "End")) == 1


def test_convert_the_wrapper_holds_no_skill_and_wider_grants_are_refused(st):
    ag, tool, pol, graph = validator(st)
    d = st.draft("workflow", "Gate", graph)
    _, auth = effective(st, graph)
    res, _ = convert(st, d, site="Check")
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])
    # the first step keeps the reference to the same Agent revision
    assert child["body"]["nodes"]["Check"]["handler"] == f"agent.{ag['revision']}"
    # the wrapper is a workflow: no Skill, model, tools or policy of its own; its only pins are the Agent's site
    assert {"skill", "model", "tools", "policy", "instructions"}.isdisjoint(child["body"])
    assert pins(st, child["revision"]) == {"nodes.Check.handler": ag["revision"]}
    _, cauth = effective(st, child["body"])
    assert [(x["allow"], x["tools"]) for x in cauth] == [(x["allow"], x["tools"]) for x in auth]
    # wider access in the child is refused: a write-scoped tool of a read capability, a grant beyond the host
    wider = st.draft("tool", "Wider", {"capability": "tool.read-echo@1", "scope": "write"})
    assert "grant_escalation" in [x["code"] for x in st.validate(wider)["diagnostics"]]
    pol2 = st.draft("policy", "Wider policy", {"allow": ["read", "network"]})
    assert [(x["path"], x["code"]) for x in st.validate(pol2)["diagnostics"]] == [("allow", "grant_escalation")]


# ====================================================================== conversion: units, presence, projections
MEASURE_SKILL = """---
name: measure
description: Split a time budget into the spent part and the rest.
parameters: [elapsed, budget]
outputs:
  spent: "min(elapsed, budget)"
  rest: "budget - min(elapsed, budget)"
---
# Measure

Return the spent part of the budget and what is left.
"""
REPORT_SKILL = """---
name: report
description: The total of two durations.
parameters: [spent, rest]
outputs:
  total: "spent + rest"
---
# Report

Return `total = spent + rest`.
"""


def unit_types(st):
    st.component("type", "Micros", {"type": {"kind": "scalar", "base": "integer", "unit": "µs"}})
    st.component("type", "Note", {"type": {"kind": "scalar", "base": "string", "nullable": True}})


def measure_graph(st):
    """M (two named inputs and an optional nullable note) → R → a projection End; both outputs of M have two
    consumers (R and the End), and every value carries the µs unit (no installed End returns it)."""
    unit_types(st)
    m = st.agent("Measure", {"inputs": {"elapsed": "Micros", "budget": "Micros",
                                        "note": {"type": "Note", "required": False}},
                             "outputs": {"spent": "Micros", "rest": "Micros"}, "outcomes": {"done": ["spent", "rest"]}},
                 MEASURE_SKILL)
    r = st.agent("Report", {"inputs": {"spent": "Micros", "rest": "Micros"}, "outputs": {"total": "Micros"},
                            "outcomes": {"done": ["total"]}}, REPORT_SKILL)
    mi = {"type": "Micros"}
    graph = {"schemaVersion": 4, "registry": "studio@1", "entry": "M", "returns": ["completed"],
             "data": {"elapsed": {"type": "Micros", "input": "elapsed"}, "budget": {"type": "Micros", "input": "budget"},
                      "note": {"type": "Note", "input": "note", "required": False},
                      "m_spent": mi, "m_rest": mi, "total": mi, "o_spent": mi, "o_rest": mi, "o_total": mi},
             "nodes": {"M": agent_node(m["agent"]["revision"], {"elapsed": "elapsed", "budget": "budget", "note": "note"},
                                       {"spent": "m_spent", "rest": "m_rest"}, {"done": {"node": "R"}}),
                       "R": agent_node(r["agent"]["revision"], {"spent": "m_spent", "rest": "m_rest"},
                                       {"total": "total"}, {"done": {"node": "End"}}),
                       "End": {"kind": "end", "handler": "core.project@1",
                               "in": {"spent": "m_spent", "rest": "m_rest", "total": "total"},
                               "out": {"spent": "o_spent", "rest": "o_rest", "total": "o_total"}}}}
    return m, graph


def dispatch_digests(st, rid):
    return st.r(lambda db: [r[0] for r in db.execute("SELECT inputs_digest FROM dispatch_record WHERE run_id=? "
                                                     "ORDER BY recorded_seq", (rid,))])


def versions(st, rid, data, invocation=None):
    return [v for v in runs.data(st.host, st.actor, rid, invocation)["versions"] if v["data"] == data]


def test_wfa03_ids_presence_units_projections_and_consumers_are_kept_and_every_transform_runs_once(st):
    m, graph = measure_graph(st)
    d = st.draft("workflow", "Measure flow", graph)
    assert st.validate(d)["diagnostics"] == []
    base = {"elapsed": st.input("elapsed", "Micros", 30), "budget": st.input("budget", "Micros", 50)}
    cases = {"absent": base, "null": {**base, "note": st.input("note", "Note", None)}}
    before = {k: st.launch(st.freeze(d)["revision"], ins) for k, ins in cases.items()}
    res, _ = convert(st, d, site="M")
    # stable external ids: the node id, the public port ids, the caller's data ids and its consumer set
    assert res["firstNode"] == "M" and res["ports"] == {"spent": "spent", "rest": "rest"}
    body = st.r(service.get_draft, st.actor, d["draft"])["body"]
    assert body["nodes"]["M"]["in"] == {"elapsed": "elapsed", "budget": "budget", "note": "note"}
    assert body["nodes"]["M"]["out"] == {"spent": "m_spent", "rest": "m_rest"}
    assert body["nodes"]["R"]["in"] == {"spent": "m_spent", "rest": "m_rest"}
    assert body["nodes"]["End"]["in"] == {"spent": "m_spent", "rest": "m_rest", "total": "total"}
    # presence: the optional input stays optional in the child (absent stays absent), the others are bound
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])["body"]
    assert res["presence"] == {"elapsed": "bound", "budget": "bound", "note": "bound"}
    assert child["data"]["note"] == {"type": "Note", "input": "note", "required": False}
    # units and projections: every port keeps its µs type; the child returns through the pass-through projection
    assert res["end"] == "core.project@1" and child["nodes"]["End"]["handler"] == "core.project@1"
    assert {child["data"][x]["type"] for x in ("elapsed", "budget", *child["nodes"]["End"]["out"].values())} == {"Micros"}
    after = {k: st.launch(st.freeze(d)["revision"], ins) for k, ins in cases.items()}
    for k in cases:
        b, a = before[k], after[k]
        # the same public outcome and data
        assert st.run(a)["status"] == st.run(b)["status"] == "completed"
        assert st.outputs(a) == st.outputs(b) == {"spent": 30, "rest": 20, "total": 50}
        for did in ("m_spent", "m_rest", "total"):
            assert [v["sha256"] for v in versions(st, a, did)] == [v["sha256"] for v in versions(st, b, did)]
            assert len(versions(st, a, did)) == 1
        # every transform runs once: the Agent requests are the same (same inputs, same presence) and as many
        assert dispatch_digests(st, a) == dispatch_digests(st, b) and len(dispatch_digests(st, a)) == 2
        inner = depth2(st, a)
        assert len(inner) == 1
        ev = [(e["kind"], e["node"]) for e in st.events(a)]
        assert ev.count(("node", "M")) == 1 and ev.count(("node", "R")) == 1
        assert [(e["kind"], e["node"]) for e in st.events(a) if e["run"] == inner[0]["run"]].count(("end", "End")) == 1
    # an absent optional input has no version at the child's boundary; an explicit null is a present version
    absent_inner, null_inner = depth2(st, after["absent"])[0]["run"], depth2(st, after["null"])[0]["run"]
    assert versions(st, after["absent"], "note", absent_inner) == []
    nulls = versions(st, after["null"], "note", null_inner)
    assert [(v["source"], v["value"]) for v in nulls] == [("input", None)]
    assert dispatch_digests(st, after["absent"])[0] != dispatch_digests(st, after["null"])[0]


def test_an_optional_input_reaches_only_optional_ports_and_null_needs_a_nullable_type(st):
    m, graph = measure_graph(st)
    # a required port may not read an optional run input: it may be absent
    g = copy.deepcopy(graph)
    g["data"]["elapsed"]["required"] = False
    diags = st.validate(st.draft("workflow", "Optional elapsed", g))["diagnostics"]
    assert [(x["code"], x["path"]) for x in diags] == [("optional_input", "nodes.M.in.elapsed")] and diags[0]["repair"]
    # required applies to a run input only
    g = copy.deepcopy(graph)
    g["data"]["total"]["required"] = False
    assert "bad_data" in [x["code"] for x in st.validate(st.draft("workflow", "Bad flag", g))["diagnostics"]]
    # leaving out a required input is still refused (a run without the optional one: test_wfa03)
    rev = st.freeze(st.draft("workflow", "Flow", graph))["revision"]
    e = refused(st.launch, rev, {"elapsed": st.input("elapsed", "Micros", 1)})
    assert e.code == "missing_input"
    # null is a value of a nullable type only; false stays distinct from it
    assert refused(st.input, "elapsed", "Micros", None).code == "type_mismatch"
    assert st.input("note", "Note", None)
    assert refused(st.input, "note", "Note", False).code == "type_mismatch"


def test_a_projection_end_returns_each_value_with_its_type_and_refuses_a_conversion(st):
    m, graph = measure_graph(st)
    # the projection's output port has the type of its input: an Integer destination is a unit mismatch
    g = copy.deepcopy(graph)
    g["data"]["o_total"] = {"type": "Integer"}
    diags = st.validate(st.draft("workflow", "Lossy", g))["diagnostics"]
    assert [(x["code"], x["path"]) for x in diags] == [("unit_mismatch", "nodes.End.out.total")]
    assert diags[0]["message"].startswith("core.project@1.total is Micros")  # no realised typing digest is shown
    # an output port the projection is not given is not one of its ports
    g = copy.deepcopy(graph)
    g["nodes"]["End"]["out"]["extra"] = "o_total"
    assert st.validate(st.draft("workflow", "Extra", g))["diagnostics"]
    # sites with different typings get different handlers in one release; the same typing shares one
    g = copy.deepcopy(graph)
    g["data"] |= {"txt": {"type": "Text", "literal": "x"}, "o_txt": {"type": "Text"}}
    g["nodes"]["End"]["in"]["txt"], g["nodes"]["End"]["out"]["txt"] = "txt", "o_txt"
    d = st.draft("workflow", "Mixed", g)
    assert st.validate(d)["diagnostics"] == []
    rid = st.launch(st.freeze(d)["revision"], {"elapsed": st.input("elapsed", "Micros", 70),
                                               "budget": st.input("budget", "Micros", 50)})
    assert st.outputs(rid) == {"spent": 50, "rest": 0, "total": 50, "txt": "x"}


# ====================================================================== conversion: secrets, private data, tool limits
SECRET = "tok-9f3c2e71-local-only"
FETCH_SKILL = """---
name: fetch-signed
description: Read a path with a signed request, then an unsigned one if the site allows it.
parameters: [path]
tools:
  - action: tool.signed-echo@1
    args: {path: "path"}
    credential: STUDIO_TEST_TOKEN
    as: signed
  - action: tool.read-echo@1
    args: {path: "path"}
    as: plain
    optional: true
outputs:
  signature: "signed.signature"
---
# Fetch signed

Sign the read with the host credential; never print it.
"""


def signature(args):
    import hashlib
    import hmac

    body = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def fetcher(st, secret=True):
    from backend.app.studio.host import secrets_root

    if secret:
        root = secrets_root(st.host.path)
        root.mkdir(exist_ok=True)
        (root / "STUDIO_TEST_TOKEN").write_text(SECRET + "\n")
    st.component("type", "PrivateTrace", {"type": {"kind": "scalar", "base": "string", "visibility": "reviewer"}})
    echo = st.component("tool", "Echo", {"capability": "tool.read-echo@1", "scope": "read"})
    signed = st.component("tool", "Signed", {"capability": "tool.signed-echo@1", "scope": "read"})
    pol = st.component("policy", "Read only", {"allow": ["read"], "budget": 50})
    sk = st.skill("Fetch skill", FETCH_SKILL)
    mo = st.model("Tool model", provider="provider.tools@1")
    ag = st.component("agent", "Fetcher", {
        "interface": {"inputs": {"path": "Text"}, "outputs": {"signature": "Text"}, "outcomes": {"done": ["signature"]}},
        "instructions": "Fetch the path.", "model": mo["revision"], "skill": sk["revision"],
        "tools": [echo["revision"], signed["revision"]], "policy": pol["revision"], "secrets": ["STUDIO_TEST_TOKEN"]})
    graph = {"schemaVersion": 4, "registry": "studio@1", "entry": "F", "returns": ["completed"],
             "data": {"path": {"type": "Text", "input": "path"}, "trace": {"type": "PrivateTrace", "input": "trace"},
                      "sig": {"type": "Text"}, "result": {"type": "Text"}},
             "nodes": {"F": dict(agent_node(ag["revision"], {"path": "path"}, {"signature": "sig"},
                                            {"done": {"node": "End"}}),
                                 limits={"tools": ["tool.signed-echo@1"], "maxToolCalls": 2}),
                       "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "sig"},
                               "out": {"text": "result"}}}}
    return ag, graph


def audit(st, rid):
    rows = st.r(lambda db: [json.loads(r[0]) for r in db.execute(
        "SELECT body FROM local_artifact WHERE run_id=? AND kind='tool_call' ORDER BY seq", (rid,))])
    return [(r["capability"], r["status"]) for r in rows], rows


@pytest.fixture
def tool_calls(monkeypatch):
    """How many times each tool implementation actually ran."""
    from backend.app.studio import impls

    impls.load()
    seen = {}
    for name, fn in list(impls.TOOLS.items()):
        def wrapped(ctx, args, config, _fn=fn, _name=name):
            seen[_name] = seen.get(_name, 0) + 1
            return _fn(ctx, args, config)
        monkeypatch.setitem(impls.TOOLS, name, wrapped)
    return seen


def fetch_inputs(st):
    return {"path": st.input("path", "Text", "docs/a.md"), "trace": st.input("trace", "PrivateTrace", "trace-7")}


def store_text(st):
    return st.r(lambda db: "\n".join(db.iterdump()))


def test_wfa04_the_reference_stays_the_wrapper_holds_nothing_and_a_denied_tool_is_never_called(st, tool_calls):
    ag, graph = fetcher(st)
    d = st.draft("workflow", "Fetch", graph)
    # the private trace is the caller's context: no step reads it (an unread input is a warning only)
    assert [(x["code"], x["severity"]) for x in st.validate(d)["diagnostics"]] == [("unused_data", "warning")]
    before = st.launch(st.freeze(d)["revision"], fetch_inputs(st))
    assert st.run(before)["status"] == "completed"
    assert st.outputs(before) == {"text": signature({"path": "docs/a.md"})}
    # the call-site limit leaves the unsigned read out: refused, recorded, never called
    pattern, rows = audit(st, before)
    assert pattern == [("tool.signed-echo@1", "ok"), ("tool.read-echo@1", "denied")]
    assert rows[0]["credential"] == "STUDIO_TEST_TOKEN" and rows[1]["result"] is None
    assert "call-site limit at F" in rows[1]["reason"]
    assert tool_calls == {"tool.signedRead": 1}

    res, _ = convert(st, d, site="F")
    child_rev = st.r(service.get_revision, st.actor, res["child"]["revision"])
    child = child_rev["body"]
    # the first step keeps the reference: the same Agent revision (its tools, policy and secret reference)
    assert child["nodes"]["F"]["handler"] == f"agent.{ag['revision']}"
    assert pins(st, child_rev["revision"]) == {"nodes.F.handler": ag["revision"]}
    assert st.r(service.get_revision, st.actor, ag["revision"])["body"]["secrets"] == ["STUDIO_TEST_TOKEN"]
    # the wrapper holds no Skill, model, tools, policy, credentials or private context
    assert {"skill", "model", "tools", "policy", "instructions", "secrets"}.isdisjoint(child)
    assert "trace" not in child["data"] and "limits" not in child["nodes"]["F"]
    call_node = st.r(service.get_draft, st.actor, d["draft"])["body"]["nodes"]["F"]
    assert call_node["in"] == {"path": "path"} and "secrets" not in call_node
    # the call-specific limit stays at the caller's site
    assert call_node["limits"] == {"tools": ["tool.signed-echo@1"], "maxToolCalls": 2}
    caller = st.freeze(d)
    after = st.launch(caller["revision"], fetch_inputs(st))
    assert st.outputs(after) == st.outputs(before) and st.run(after)["status"] == "completed"
    assert audit(st, after)[0] == pattern and tool_calls == {"tool.signedRead": 2}

    # the child asks for wider access: a tool its Agent does not hold is refused as an escalation
    cd = st.draft_from(child_rev["revision"])
    wide = copy.deepcopy(cd["body"])
    wide["nodes"]["F"]["limits"] = {"tools": ["tool.signed-echo@1", "tool.read-echo@1", "tool.isolated-sink@1"]}
    st.save(cd, wide)
    diags = st.validate(cd)["diagnostics"]
    assert [(x["code"], x["path"]) for x in diags] == [("grant_escalation", "nodes.F.limits.tools")]
    assert "tool.isolated-sink@1" in diags[0]["message"]
    # ... and the unsigned read it may name is still cut by the caller's call-site limit (an intersection)
    wide["nodes"]["F"]["limits"] = {"tools": ["tool.signed-echo@1", "tool.read-echo@1"], "maxToolCalls": 5}
    st.save(cd, wide)
    child2 = st.freeze(cd)
    caller2 = st.edit(caller["revision"], lambda b: b["nodes"]["F"]["workflow"].update(revision=child2["number"]))
    wider = st.launch(caller2["revision"], fetch_inputs(st))
    assert st.run(wider)["status"] == "completed" and audit(st, wider)[0] == pattern
    assert tool_calls == {"tool.signedRead": 3}
    # a child stored unchecked with the escalating limit still cannot reach a tool its Agent does not hold
    wide["nodes"]["F"]["limits"] = {"tools": ["tool.signed-echo@1", "tool.read-echo@1", "tool.isolated-sink@1"]}
    raw = publish_unchecked(st, res["child"]["definition"], wide)
    caller3 = st.edit(caller2["revision"], lambda b: b["nodes"]["F"]["workflow"].update(revision=raw["number"]))
    unchecked = st.launch(caller3["revision"], fetch_inputs(st))
    assert st.run(unchecked)["status"] == "completed" and audit(st, unchecked)[0] == pattern
    assert tool_calls == {"tool.signedRead": 4}
    # the child cannot reach the caller's private trace: a child that declares it as an input is not given it
    child3 = st.edit(child2["revision"], lambda b: b["data"].update(trace={"type": "PrivateTrace", "input": "trace"}))
    g = copy.deepcopy(st.r(service.get_revision, st.actor, caller2["revision"])["body"])
    g["nodes"]["F"]["workflow"]["revision"] = child3["number"]
    g["nodes"]["F"]["in"]["trace"] = "trace"
    assert [(x["code"], x["path"]) for x in st.validate(st.draft("workflow", "Leak", g))["diagnostics"]] == \
        [("restricted_transfer", "nodes.F.in.trace")]
    # wider grants are refused where they are made: a write scope of a read tool, a grant beyond the host
    more = st.draft("tool", "Wider", {"capability": "tool.read-echo@1", "scope": "write"})
    assert "grant_escalation" in [x["code"] for x in st.validate(more)["diagnostics"]]
    pol2 = st.draft("policy", "Wider policy", {"allow": ["read", "network"]})
    assert [(x["path"], x["code"]) for x in st.validate(pol2)["diagnostics"]] == [("allow", "grant_escalation")]
    # the secret value is in no body, preview, record, trace or export: only its reference is
    exported = json.dumps(st.r(compose.export_project, st.actor, st.project))
    assert "STUDIO_TEST_TOKEN" in exported and SECRET not in exported
    assert SECRET not in json.dumps(res) and SECRET not in json.dumps([st.events(r) for r in (before, after, wider)])
    assert SECRET not in store_text(st) and "STUDIO_TEST_TOKEN" in store_text(st)


def test_call_site_limits_narrow_and_a_secret_resolves_only_for_its_agent(st, tool_calls):
    ag, graph = fetcher(st)
    # a cap of one tool call: the second call is refused without running
    g = copy.deepcopy(graph)
    g["nodes"]["F"]["limits"] = {"maxToolCalls": 1}
    rid = st.launch(st.freeze(st.draft("workflow", "Capped", g))["revision"], fetch_inputs(st))
    pattern, rows = audit(st, rid)
    assert st.run(rid)["status"] == "completed"
    assert pattern == [("tool.signed-echo@1", "ok"), ("tool.read-echo@1", "denied")]
    assert "allows 1 tool call" in rows[1]["reason"] and tool_calls == {"tool.signedRead": 1}
    # without a limit both reads run; a malformed limit is a diagnostic
    g["nodes"]["F"].pop("limits")
    rid = st.launch(st.freeze(st.draft("workflow", "Open", g))["revision"], fetch_inputs(st))
    assert audit(st, rid)[0] == [("tool.signed-echo@1", "ok"), ("tool.read-echo@1", "ok")]
    assert tool_calls == {"tool.signedRead": 2, "tool.read": 1}
    g["nodes"]["F"]["limits"] = {"maxToolCalls": -1, "other": 1}
    assert [x["code"] for x in st.validate(st.draft("workflow", "Bad", g))["diagnostics"]
            if x["severity"] == "error"] == ["invalid_limits"]
    # an Agent without the secret reference is refused the credential: the signed read never runs
    a2 = st.edit(ag["revision"], lambda b: b.pop("secrets"))
    g = copy.deepcopy(graph)
    g["nodes"]["F"]["handler"] = f"agent.{a2['revision']}"
    rid = st.launch(st.freeze(st.draft("workflow", "No secret", g))["revision"], fetch_inputs(st))
    assert st.run(rid)["status"] == "failed" and st.run(rid)["exitReason"] == "access_denied"
    pattern, rows = audit(st, rid)
    assert pattern == [("tool.signed-echo@1", "denied")] and "holds no secret reference" in rows[0]["reason"]
    assert tool_calls == {"tool.signedRead": 2, "tool.read": 1}
    # a secret reference names a secret, never a value
    bad = st.draft("agent", "Bad", dict(st.r(service.get_revision, st.actor, ag["revision"])["body"],
                                        secrets=["tok-raw-value"]))
    assert "invalid_secrets" in [x["code"] for x in st.validate(bad)["diagnostics"]]


def test_an_extraction_keeps_call_site_limits_and_site_typed_handlers(st, tool_calls):
    ag, graph = fetcher(st)
    d = st.draft("workflow", "Fetch", graph)
    cur = st.r(service.get_draft, st.actor, d["draft"])
    res = st.w(compose.extract, st.actor, {"requestId": "x-l", "draft": d["draft"], "nodes": ["F"],
                                           "generation": cur["generation"]})
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])["body"]
    assert child["nodes"]["F"]["limits"] == {"tools": ["tool.signed-echo@1"], "maxToolCalls": 2}
    rid = st.launch(st.freeze(d)["revision"], fetch_inputs(st))
    assert audit(st, rid)[0] == [("tool.signed-echo@1", "ok"), ("tool.read-echo@1", "denied")]
    assert tool_calls == {"tool.signedRead": 1}
    # a site-typed End is realised under a typing digest and read back as its descriptor ref
    m, mg = measure_graph(st)

    def back(db):
        realm = compose.Realm(db, st.project, mg)
        return realm.root["nodes"]["End"]["handler"], realm.body(realm.root)["nodes"]["End"]["handler"]
    realised, studio = st.r(back)
    assert realised.startswith("core.project@1#") and studio == "core.project@1"


def test_an_extraction_no_installed_end_fits_returns_through_the_site_typed_end(st):
    m, graph = measure_graph(st)
    d = st.draft("workflow", "Measure flow", graph)
    ins = {"elapsed": st.input("elapsed", "Micros", 30), "budget": st.input("budget", "Micros", 50)}
    before = st.launch(st.freeze(d)["revision"], ins)
    cur = st.r(service.get_draft, st.actor, d["draft"])
    pv = st.r(compose.extract, st.actor, {"draft": d["draft"], "nodes": ["R"], "preview": True})
    # R exports total (Micros): no installed End returns it unchanged, the projection End does
    assert pv["diagnostics"] == [] and pv["interface"]["outputs"] == {"total": "Micros"}
    assert pv["child"]["nodes"]["return"]["handler"] == "core.project@1"
    res = st.w(compose.extract, st.actor, {"requestId": "x-p", "draft": d["draft"], "nodes": ["R"],
                                           "generation": cur["generation"]})
    child = st.r(service.get_revision, st.actor, res["child"]["revision"])["body"]
    assert child["nodes"]["return"] == {"kind": "end", "handler": "core.project@1", "in": {"total": "total"},
                                        "out": {"total": "totalOut"}}
    assert child["data"]["totalOut"] == {"type": "Micros"}
    after = st.launch(st.freeze(d)["revision"], ins)
    assert st.run(after)["status"] == st.run(before)["status"] == "completed"
    assert st.outputs(after) == st.outputs(before) == {"spent": 30, "rest": 20, "total": 50}
    assert len(depth2(st, after)) == 1


def test_an_unconfigured_secret_fails_the_tool_call_without_a_value(st, tool_calls):
    ag, graph = fetcher(st, secret=False)
    rid = st.launch(st.freeze(st.draft("workflow", "Fetch", graph))["revision"], fetch_inputs(st))
    assert st.run(rid)["status"] == "failed"
    pattern, rows = audit(st, rid)
    assert pattern == [("tool.signed-echo@1", "failed")] and "not configured on this host" in rows[0]["reason"]


# ====================================================================== call paths: cycles and depth
def chain_graph(child, extra=None):
    """A workflow that calls `child` once (remaining, width → left, taken) and returns its pair."""
    g = {"schemaVersion": 4, "registry": "studio@1", "entry": "C", "returns": ["completed"],
         "data": {"remaining": {"type": "Integer", "input": "remaining"}, "width": {"type": "Integer", "input": "width"},
                  "c_left": {"type": "Integer"}, "c_taken": {"type": "Integer"},
                  "left": {"type": "Integer"}, "taken": {"type": "Integer"}},
         "nodes": {"C": call(child)({"remaining": "remaining", "width": "width"}, {"left": "c_left", "taken": "c_taken"},
                                    {"done": {"node": "End"}}),
                   "End": {"kind": "end", "handler": "core.pair-end@1", "in": {"left": "c_left", "taken": "c_taken"},
                           "out": {"left": "left", "taken": "taken"}}}}
    return g


def pair_inputs(st, remaining=11, width=2):
    return {"remaining": st.input("remaining", "Integer", remaining), "width": st.input("width", "Integer", width)}


def cycle_of(diags):
    return [d for d in diags if d["code"] == "call_cycle"]


def publish_unchecked(st, definition, body):
    """A revision stored without validation (as an older build or a direct write could have left it)."""
    return st.w(lambda db: service.publish_revision(db, st.actor, service.definition(db, definition), body, {}))


def inactive_branch_graph(w, never):
    """W is called on the taken route; `never` is called only when remaining is 0, which no test input is."""
    g = chain_graph(w)
    g["entry"] = "Zero"
    g["data"] |= {"zero": {"type": "Integer", "literal": 0}, "is_zero": {"type": "Boolean"}, "case": {"type": "Text"},
                  "n_left": {"type": "Integer"}, "n_taken": {"type": "Integer"}}
    g["nodes"] |= {
        "Zero": {"kind": "decision", "op": "eq", "in": {"left": "remaining", "right": "zero"},
                 "out": {"value": "is_zero"}, "next": {"done": {"node": "Pick"}}},
        "Pick": {"kind": "branch", "in": {"selector": "is_zero"}, "out": {"selected": "case"},
                 "next": {"true": {"node": "Never"}, "false": {"node": "C"}}},
        "Never": call(never)({"remaining": "remaining", "width": "width"}, {"left": "n_left", "taken": "n_taken"},
                             {"done": {"node": "C"}})}
    return g


def test_wfa13_every_kind_of_call_cycle_is_refused_at_insertion_import_freeze_and_launch(st):
    _, W = workflow_w_(st)
    A = st.freeze(st.draft("workflow", "A", chain_graph(W)))
    B = st.freeze(st.draft("workflow", "B", chain_graph(A)))
    X = st.freeze(st.draft("workflow", "X", chain_graph(B)))   # an alias that forwards to B

    def refused_draft(revision, body, expect):
        d = st.draft_from(revision)
        st.save(d, body)
        v = st.validate(d)
        cyc = cycle_of(v["diagnostics"])
        assert len(cyc) == 1 and cyc[0]["severity"] == "error", v["diagnostics"]
        assert cyc[0]["path"] == expect[0] and expect[1] in cyc[0]["message"], cyc[0]
        e = refused(st.freeze, d)
        assert e.status == 422 and cycle_of(e.details["diagnostics"])
        return cyc[0]
    # self-reference
    refused_draft(A["revision"], chain_graph(A), ("nodes.C.workflow", "A (this draft) → A r1 (at nodes.C.workflow)"))
    # A to B to A
    refused_draft(A["revision"], chain_graph(B),
                  ("nodes.C.workflow", "A (this draft) → B r1 (at nodes.C.workflow) → A r1 (at nodes.C.workflow)"))
    # an alias loop: A → X → B → A
    refused_draft(A["revision"], chain_graph(X), ("nodes.C.workflow", "→ X r1 (at nodes.C.workflow) → B r1"))
    # a cross-revision ancestor: A r2 calls B, which calls A r1 (another revision of the same definition)
    A2 = st.edit(A["revision"], lambda b: b["data"].__setitem__("unused", {"type": "Integer", "literal": 1}))
    c = refused_draft(A2["revision"], chain_graph(B), ("nodes.C.workflow", "→ A r1"))
    assert [s["revision"] for s in c["cycle"]] == [1, 1]
    # a cycle on a route no run takes
    refused_draft(A["revision"], inactive_branch_graph(W, B), ("nodes.Never.workflow", "→ B r1 (at nodes.Never.workflow)"))
    # insertion through a binding preview is refused alike
    pv = preview(st, A["revision"], "nodes.C.workflow", B["revision"])
    assert cycle_of(pv["diagnostics"]) and not pv["runnable"]
    assert cycle_of(pv["diagnostics"])[0]["path"] == "nodes.C.workflow"
    # launch: a stored cyclic revision (written without validation) dispatches nothing
    bad = publish_unchecked(st, A["definition"], chain_graph(B))
    calls = model_calls(st)
    runs_before = st.r(lambda db: db.execute("SELECT count(*) FROM run_meta").fetchone()[0])
    e = refused(st.launch, bad["revision"], pair_inputs(st))
    assert (e.status, e.code) == (422, "call_cycle")
    d = e.details["diagnostics"][0]
    assert d["path"] == "nodes.C.workflow" and "A r3 → B r1 (at nodes.C.workflow) → A r1" in d["message"]
    assert model_calls(st) == calls
    assert st.r(lambda db: db.execute("SELECT count(*) FROM run_meta").fetchone()[0]) == runs_before
    # import: a document whose calls form a cycle is refused with the path, nothing is stored
    doc = st.r(compose.export_project, st.actor, st.project)
    docs = {x["name"]: x for x in doc["definitions"]}
    docs["A"]["revisions"] = docs["A"]["revisions"][:1]
    docs["A"]["revisions"][0]["body"]["nodes"]["C"]["workflow"] = {"id": docs["B"]["key"], "revision": 1}
    doc.pop("digest")
    projects = st.r(lambda db: db.execute("SELECT count(*) FROM project").fetchone()[0])
    e = refused(st.w, compose.import_project, st.actor, {"document": doc, "name": "Copy"})
    assert e.code == "call_cycle"
    d = e.details["diagnostics"][0]
    assert d["path"].startswith("definitions[") and "A r1" in d["message"] and "B r1" in d["message"] and d["repair"]
    assert st.r(lambda db: db.execute("SELECT count(*) FROM project").fetchone()[0]) == projects
    # sibling reuse stays legal: one workflow calls B at two sites
    two = chain_graph(B)
    two["data"] |= {"d_left": {"type": "Integer"}, "d_taken": {"type": "Integer"}}
    two["nodes"]["C"]["next"] = {"completed": {"node": "D"}}
    two["nodes"]["D"] = call(B)({"remaining": "c_left", "width": "width"}, {"left": "d_left", "taken": "d_taken"},
                                {"done": {"node": "End"}})
    two["nodes"]["End"]["in"] = {"left": "d_left", "taken": "d_taken"}
    S = st.freeze(st.draft("workflow", "Siblings", two))
    rid = st.launch(S["revision"], pair_inputs(st))
    assert st.run(rid)["status"] == "completed" and pair(st, rid) == (7, 2)


def workflow_w_(st):
    a = st.take_agent()
    return a, st.freeze(st.draft("workflow", "W", w_graph(a["agent"]["revision"])))


def test_wfa14_depth_eight_runs_and_nine_is_refused_even_after_a_short_path_ran(st):
    _, W = workflow_w_(st)
    # the shared child is reached by a short path first
    short = st.freeze(st.draft("workflow", "Short", chain_graph(W)))
    rid = st.launch(short["revision"], pair_inputs(st))
    assert st.run(rid)["status"] == "completed"
    level = W
    for k in range(2, 9):
        level = st.freeze(st.draft("workflow", f"Level {k}", chain_graph(level)))
    eight = st.launch(level["revision"], pair_inputs(st))
    r = st.run(eight)
    assert r["status"] == "completed" and pair(st, eight) == (9, 2)
    assert max(i["depth"] for i in r["invocations"]) == 8
    nine = st.draft("workflow", "Level 9", chain_graph(level))
    v = st.validate(nine)
    deep = [d for d in v["diagnostics"] if d["code"] == "depth_exceeded"]
    assert deep and not v["valid"], v["diagnostics"]
    e = refused(st.freeze, nine)
    assert "depth_exceeded" in [d["code"] for d in e.details["diagnostics"]]
    # a ninth level stored without validation is refused at launch with the chain, and nothing is dispatched
    stored = publish_unchecked(st, nine["definition"], chain_graph(level))
    calls = model_calls(st)
    e = refused(st.launch, stored["revision"], pair_inputs(st))
    assert e.code == "depth_exceeded"
    msg = e.details["diagnostics"][0]["message"]
    assert "reaches 9" in msg and msg.count(" → ") == 8 and msg.endswith("W r1")
    assert model_calls(st) == calls


def test_nlp06_a_three_level_path_resolves_and_each_invalid_draft_fails_before_dispatch(st):
    _, W = workflow_w_(st)
    B = st.freeze(st.draft("workflow", "B", chain_graph(W)))
    C = st.freeze(st.draft("workflow", "C", chain_graph(B)))
    rid = st.launch(C["revision"], pair_inputs(st))
    inv = st.run(rid)["invocations"]
    assert sorted((i["depth"], i["workflow"]) for i in inv) == [(2, B["revision"]), (3, W["revision"])]
    assert pair(st, rid) == (9, 2)
    calls = model_calls(st)
    # recursion
    rec = st.draft_from(W["revision"])
    body = copy.deepcopy(rec["body"])
    body["data"] |= {"c_left": {"type": "Integer"}, "c_taken": {"type": "Integer"}}
    body["nodes"]["Pass"]["next"] = {"done": {"node": "Back"}}
    body["nodes"]["Back"] = call(C)({"remaining": "p_left", "width": "width"}, {"left": "c_left", "taken": "c_taken"},
                                    {"done": {"node": "End"}})
    st.save(rec, body)
    v = st.validate(rec)
    assert [(d["path"], d["code"]) for d in cycle_of(v["diagnostics"])] == [("nodes.Back.workflow", "call_cycle")]
    # hidden state capture: the child reads its caller's record instead of an input
    cap = st.draft_from(W["revision"])
    body = copy.deepcopy(cap["body"])
    body["nodes"]["A"]["in"]["width"] = "c_taken"
    st.save(cap, body)
    v = st.validate(cap)
    assert not v["valid"] and [d["path"] for d in v["diagnostics"] if d["severity"] == "error"][0] == \
        "nodes.A.in.width"
    # a wider tool grant
    pol = st.draft("policy", "Wide", {"allow": ["read", "credentials"]})
    v = st.validate(pol)
    assert [(d["path"], d["code"]) for d in v["diagnostics"]] == [("allow", "grant_escalation")]
    for d in (rec, cap, pol):
        assert refused(st.freeze, d).status == 422
    assert model_calls(st) == calls
    # the existing run keeps its bindings
    inv2 = st.run(rid)["invocations"]
    assert [(i["depth"], i["workflow"]) for i in inv2] == [(i["depth"], i["workflow"]) for i in inv]


# ====================================================================== extraction
def test_vis02_a_valid_extraction_keeps_behaviour_and_grants_and_half_a_fork_names_the_boundary(st):
    a = st.take_agent()
    d = st.draft("workflow", "Counter", s1_graph(a["agent"]["revision"]))
    ins = counter_inputs(st, large=4)
    before = st.launch(st.freeze(d)["revision"], ins)
    snapshot = counts(st)
    pv = st.r(compose.extract, st.actor, {"draft": d["draft"], "nodes": ["A", "B"], "preview": True})
    assert pv["diagnostics"] == [] and pv["boundary"]["entry"] == ["A"] and pv["boundary"]["exit"] == ["End"]
    assert pv["interface"] == {"inputs": {"count": "Integer", "small": "Integer"},
                               "outputs": {"left": "Integer", "taken": "Integer"}, "returns": ["completed"]}
    assert counts(st) == snapshot  # the preview stores nothing
    cur = st.r(service.get_draft, st.actor, d["draft"])
    res = st.w(compose.extract, st.actor, {"requestId": "x-1", "draft": d["draft"], "nodes": ["A", "B"],
                                           "generation": cur["generation"], "name": "Two takes"})
    body = st.r(service.get_draft, st.actor, d["draft"])["body"]
    assert res["child"]["number"] == 1 and set(body["nodes"]) == {res["callNode"], "End"}
    assert body["nodes"][res["callNode"]]["workflow"] == {"id": res["child"]["definition"], "revision": 1}
    after = st.launch(st.freeze(d)["revision"], ins)
    assert st.outputs(after) == st.outputs(before) and model_calls(st, after) == model_calls(st, before) == 2
    # the grants are preserved: an Agent with a tool and a policy holds the same authority through the call
    ag, tool, pol, graph = validator(st)
    g = st.draft("workflow", "Gate", graph)
    cur = st.r(service.get_draft, st.actor, g["draft"])
    res = st.w(compose.extract, st.actor, {"requestId": "x-3", "draft": g["draft"], "nodes": ["Check"],
                                           "generation": cur["generation"]})
    assert res["before"] == [{"agent": ag["revision"], "allow": ["read"], "tools": [f"{tool['revision']}:read"],
                              "sites": ["Check"]}]
    assert [(x["agent"], x["allow"], x["tools"]) for x in res["after"]] == \
        [(x["agent"], x["allow"], x["tools"]) for x in res["before"]]
    assert res["after"][0]["sites"] == [f"{res['callNode']}>Check"]
    rid = st.launch(st.freeze(g)["revision"], {"score": st.input("score", "Integer", 10)})
    assert st.outputs(rid) == {"value": 7}
    # half of a fork: the missing boundary nodes are named, nothing is stored
    ap = st.draft("workflow", "Review", approval_graph(a["agent"]["revision"]))
    snapshot = counts(st)
    pv = st.r(compose.extract, st.actor, {"draft": ap["draft"], "nodes": ["Fork", "A"], "preview": True})
    cut = [x for x in pv["diagnostics"] if x["code"] == "incomplete_boundary"]
    assert len(cut) == 1 and cut[0]["boundary"] == "Fork" and cut[0]["missing"] == ["Approve", "Join", "Record"]
    assert cut[0]["repair"]
    cur = st.r(service.get_draft, st.actor, ap["draft"])
    e = refused(st.w, compose.extract, st.actor, {"requestId": "x-2", "draft": ap["draft"], "nodes": ["Fork", "A"],
                                                  "generation": cur["generation"]})
    assert e.code == "not_extractable" and counts(st) == snapshot
    assert st.r(service.get_draft, st.actor, ap["draft"]) == cur


# ====================================================================== a child used like a Single Agent
def single_agent_graph(agent_rev):
    g = chain_graph({"definition": "unused", "number": 1})
    g["nodes"]["C"] = agent_node(agent_rev, {"remaining": "remaining", "width": "width"},
                                 {"left": "c_left", "taken": "c_taken"}, {"done": {"node": "End"}})
    return g


def twice_graph(child):
    g = chain_graph(child)
    g["data"] |= {"d_left": {"type": "Integer"}, "d_taken": {"type": "Integer"}}
    g["nodes"]["C"]["next"] = {"completed": {"node": "D"}}
    g["nodes"]["D"] = call(child)({"remaining": "c_left", "width": "width"}, {"left": "d_left", "taken": "d_taken"},
                                  {"done": {"node": "End"}})
    g["nodes"]["End"]["in"] = {"left": "d_left", "taken": "d_taken"}
    return g


def test_wfa06_a_called_child_has_the_single_agent_request_and_receipt_and_distinct_invocations(st):
    a, W = workflow_w_(st)
    single = st.freeze(st.draft("workflow", "Single", single_agent_graph(a["agent"]["revision"])))
    B = st.freeze(st.draft("workflow", "B", twice_graph(W)))
    C = st.freeze(st.draft("workflow", "C", chain_graph(B)))
    ins = pair_inputs(st)

    def launch(rev):
        body = {"project": st.project, "requestId": st.key("run"), "revision": rev, "inputs": ins, "mode": "normal"}
        res = runs.launch(st.host, st.actor, body)
        st.drive(res["run"])
        return body, res
    sreq, sres = launch(single["revision"])
    creq, cres = launch(C["revision"])
    # the same public request and receipt structure
    assert set(sreq) == set(creq) and set(sres) == set(cres)
    srun, crun = st.run(sres["run"]), st.run(cres["run"])
    assert set(srun) == set(crun) and srun["status"] == crun["status"] == "completed"
    assert set(srun["outputs"]) == set(crun["outputs"])
    sdata, cdata = (runs.data(st.host, st.actor, r["run"]) for r in (sres, cres))
    assert set(sdata) == set(cdata)
    assert {frozenset(v) for v in sdata["versions"]} == {frozenset(v) for v in cdata["versions"]}
    # each call of W (two sites of B, inside C) is its own invocation with its own state, inputs, outputs and path
    calls = [i for i in crun["invocations"] if i["depth"] == 3]
    assert len(calls) == 2 and len({i["run"] for i in calls}) == 2
    assert all(i["workflow"] == W["revision"] and i["status"] == "completed" for i in calls)
    assert sorted(runs.author_path(i["callPath"]) for i in calls) == ["C → C", "C → D"]

    def values(inv, source):
        vs = runs.data(st.host, st.actor, cres["run"], inv["run"])["versions"]
        return {v["data"]: v["value"] for v in vs if v["source"] == source or (source == "end" and v["data"] in
                                                                                   ("left", "taken"))}
    first, second = sorted(calls, key=lambda i: runs.author_path(i["callPath"]))
    assert values(first, "input") == {"remaining": 11, "width": 2}
    assert values(second, "input") == {"remaining": 9, "width": 2}
    assert values(first, "end") == {"left": 9, "taken": 2} and values(second, "end") == {"left": 7, "taken": 2}
    assert pair(st, cres["run"]) == (7, 2)


# ====================================================================== export and import
def import_doc(st, doc, name="Imported"):
    return st.w(compose.import_project, st.actor, {"requestId": st.key("imp"), "document": doc, "name": name})


def three_levels(st):
    a, W = workflow_w_(st)
    lay = {"nodes": {"C": {"x": 120, "y": 40}, "End": {"x": 400, "y": 40}}, "viewport": {"x": 0, "y": 0, "zoom": 1},
           "collapsed": ["C"]}
    B = st.freeze(st.draft("workflow", "B", twice_graph(W), layout=lay))
    C = st.freeze(st.draft("workflow", "C", chain_graph(B), layout=dict(lay, collapsed=[])))
    return a, W, B, C


def remap(v, ids):
    if isinstance(v, str):
        for old, new in ids.items():
            v = v.replace(old, new)
        return v
    if isinstance(v, dict):
        return {remap(k, ids): remap(x, ids) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return type(v)(remap(x, ids) for x in v)
    return v


def test_cmp01_an_exported_nested_graph_imports_with_the_same_graph_boundaries_layout_and_leaf_bindings(st):
    a, W, B, C = three_levels(st)
    ins = pair_inputs(st)
    rid = st.launch(C["revision"], ins)
    doc = st.r(compose.export_project, st.actor, st.project)
    assert doc["format"] == "agent-studio-project@1" and len(doc["blobs"]) == 1
    res = import_doc(st, json.loads(json.dumps(doc)))
    ids = {**res["definitions"], **res["revisions"]}
    for d in doc["definitions"]:
        for r in d["revisions"]:
            new = st.r(service.get_revision, st.actor, res["revisions"][r["key"]])
            # the same executable graph (references mapped to the new project), its layout restored exactly
            assert new["body"] == remap(r["body"], ids) and new["layout"] == r["layout"]
            assert new["number"] == r["number"] and new["kind"] == d["kind"] and new["name"] == d["name"]
            assert new["project"] == res["project"]
    newC = st.r(service.get_revision, st.actor, res["revisions"][C["revision"]])
    assert newC["layout"]["collapsed"] == [] and \
        st.r(service.get_revision, st.actor, res["revisions"][B["revision"]])["layout"]["collapsed"] == ["C"]

    # the typed boundaries are the same
    def face(rev):
        row = st.r(service.get_revision, st.actor, rev)
        return grammar.interface_of(row["body"])
    for rev in (W["revision"], B["revision"], C["revision"]):
        assert face(rev) == face(res["revisions"][rev])
    # the leaf bindings: the imported Agent pins the imported model and Skill with the same content
    agent = a["agent"]["revision"]
    new_agent = res["revisions"][agent]
    assert pins(st, res["revisions"][W["revision"]]) == {"nodes.A.handler": new_agent}
    assert pins(st, new_agent) == {"model": res["revisions"][a["model"]["revision"]],
                                   "skill": res["revisions"][a["skill"]["revision"]]}
    old_skill = st.r(service.get_revision, st.actor, a["skill"]["revision"])["body"]
    assert st.r(service.get_revision, st.actor, res["revisions"][a["skill"]["revision"]])["body"] == old_skill
    old_auth = effective(st, st.r(service.get_revision, st.actor, C["revision"])["body"])
    st_project = st.project
    st.project = res["project"]
    new_auth = effective(st, newC["body"])
    assert remap(old_auth[0], ids) == new_auth[0] and remap(old_auth[1], ids) == new_auth[1]
    # and it runs the same
    again = st.launch(newC["revision"], pair_inputs(st))
    assert pair(st, again) == (7, 2)
    st.project = st_project
    assert pair(st, rid) == (7, 2)
    # an import is one request: its replay names the same project, a changed document under the key conflicts
    body = {"requestId": "imp-x", "document": doc, "name": "Twice"}
    first = st.w(compose.import_project, st.actor, body)
    assert st.w(compose.import_project, st.actor, body)["project"] == first["project"]


def source_project(st):
    """One project with a unit-carrying type, a flat counter, a Loop counter and a caller of W."""
    st.component("type", "Micros", {"type": {"kind": "scalar", "base": "integer", "unit": "µs"}})
    a, W = workflow_w_(st)
    st.component("workflow", "Flat", s1_graph(a["agent"]["revision"]))
    st.component("workflow", "Looped", loop_graph(lambda i, o, n: agent_node(a["agent"]["revision"], i, o, n)))
    st.component("workflow", "Caller", chain_graph(W))
    return st.r(compose.export_project, st.actor, st.project)


def import_refused(st, doc, name, change, text=None):
    """Import `doc` with `change(body)` applied to the only revision of `name`; it is refused and stores nothing."""
    doc = copy.deepcopy(doc)
    doc.pop("digest")
    body = next(d for d in doc["definitions"] if d["name"] == name)["revisions"][0]["body"]
    if change:
        change(body)
    before = (counts(st), model_calls(st), st.r(lambda db: db.execute("SELECT count(*) FROM run_meta").fetchone()[0]),
              st.r(lambda db: db.execute("SELECT count(*) FROM project").fetchone()[0]))
    e = refused(st.w, compose.import_project, st.actor,
                {"requestId": st.key("imp"), "document": text(doc) if text else doc, "name": "Copy"})
    after = (counts(st), model_calls(st), st.r(lambda db: db.execute("SELECT count(*) FROM run_meta").fetchone()[0]),
             st.r(lambda db: db.execute("SELECT count(*) FROM project").fetchone()[0]))
    assert e.status == 422 and after == before  # nothing stored, no run started, no model request
    assert all(d.get("repair") for d in e.details["diagnostics"])
    return e.details["diagnostics"]


def at(diags, code):
    return [d["path"] for d in diags if d["code"] == code]


def test_can09_each_invalid_import_names_its_path_and_a_repair_and_nothing_runs(st):
    doc = source_project(st)
    flat, looped = "definitions[Flat].revisions[1].body", "definitions[Looped].revisions[1].body"
    # a wrong unit: the width record is in microseconds, the Agent's port is a plain integer
    d = import_refused(st, doc, "Flat", lambda b: b["data"]["small"].__setitem__("type", "Micros"))
    assert at(d, "unit_mismatch") == [f"{flat}.nodes.A.in.width", f"{flat}.nodes.B.in.width"]
    # two producers: a run input that is also a literal
    d = import_refused(st, doc, "Flat", lambda b: b["data"]["small"].__setitem__("literal", 2))
    assert at(d, "two_producers") == [f"{flat}.data.small"]
    # a dangling data id
    d = import_refused(st, doc, "Flat", lambda b: b["nodes"]["A"]["in"].__setitem__("width", "nowhere"))
    assert at(d, "dangling_data") == [f"{flat}.nodes.A.in.width"]
    # duplicate cases: the Branch's true route written twice in the exported text
    dup = '"false": {"repeat": "A"}'

    def twice(x):
        text = json.dumps(x)
        assert text.count(dup) == 1
        return text.replace(dup, dup + ', "true": {"repeat": "A"}')
    d = import_refused(st, doc, "Looped", None, text=twice)
    assert at(d, "duplicate_key") == [f"{looped}.nodes.Loop.nodes.Empty.next.true"]
    # a missing repeat mapping: the slot is not fed back at the repeat target
    d = import_refused(st, doc, "Looped", lambda b: b["nodes"]["Loop"]["slots"]["remaining"].__setitem__("feedback", {}))
    assert at(d, "missing_feedback") == [f"{looped}.nodes.Loop.slots.remaining.feedback"]
    # a control cycle
    d = import_refused(st, doc, "Flat", lambda b: b["nodes"]["B"].__setitem__("next", {"done": {"node": "A"}}))
    assert at(d, "cycle")[:1] and at(d, "cycle")[0].startswith(f"{flat}.nodes.")
    # a data cycle: A reads what B produces from A's own output
    d = import_refused(st, doc, "Flat", lambda b: b["nodes"]["A"]["in"].__setitem__("width", "b_taken"))
    assert at(d, "data_cycle") and at(d, "data_cycle")[0].startswith(f"{flat}.nodes.")
    # the unchanged document imports
    assert import_doc(st, doc)["project"]


def test_cmp06_an_import_that_breaks_a_call_contract_fails_at_the_call_port_or_outcome(st):
    doc = source_project(st)
    site = "definitions[Caller].revisions[1].body.nodes.C"
    # a required input omitted
    d = import_refused(st, doc, "Caller", lambda b: b["nodes"]["C"]["in"].pop("width"))
    assert at(d, "missing_input") == [f"{site}.in"]
    assert "width" in next(x for x in d if x["code"] == "missing_input")["message"]
    # a changed unit on a call input
    d = import_refused(st, doc, "Caller", lambda b: b["data"]["width"].__setitem__("type", "Micros"))
    assert at(d, "unit_mismatch") == [f"{site}.in.width"]
    # a reference to a value internal to the child (not one of its public outputs)
    d = import_refused(st, doc, "Caller", lambda b: b["nodes"]["C"]["out"].__setitem__("p_left", "c_left"))
    assert [x["path"] for x in d][:1] == [f"{site}.out.p_left"]
    # a required return route omitted
    d = import_refused(st, doc, "Caller", lambda b: b["nodes"]["C"].__setitem__("next", {}))
    assert at(d, "missing_route") == [f"{site}.next"]
    assert "completed" in next(x for x in d if x["code"] == "missing_route")["message"]


# ====================================================================== the same services through the HTTP API
async def test_routes_convert_adopt_roll_back_search_export_and_import_through_the_api(api):
    from test_studio_routes import Http, init
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Blank", "requestId": "p1"}))["project"]
    a = await h.take_agent(p)
    d = await h.ok("post", "/drafts", {"project": p, "kind": "workflow", "name": "Caller",
                                       "body": s1_graph(a["revision"]), "requestId": "d1"})
    cv = await h.ok("post", f"/drafts/{d['draft']}/convert", {"generation": d["generation"], "site": "A",
                                                               "requestId": "c1"})
    assert cv["child"]["number"] == 1 and cv["outcomes"] == {"done": "completed"}
    P1 = await h.ok("post", f"/drafts/{d['draft']}/freeze", {"generation": cv["generation"], "requestId": "f1"})
    child = cv["child"]
    cd = await h.ok("post", "/drafts", {"project": p, "fromRevision": child["revision"], "requestId": "d2"})
    body = cd["body"]
    body["nodes"]["A"]["in"]["width"] = body["nodes"]["A"]["in"]["remaining"]
    await h.ok("put", f"/drafts/{cd['draft']}", {"generation": cd["generation"], "body": body, "layout": {}})
    C2 = await h.ok("post", f"/drafts/{cd['draft']}/freeze", {"generation": cd["generation"] + 1, "requestId": "f2"})
    site = "nodes.A.workflow"
    lib = await h.ok("get", f"/projects/{p}/library", kind="workflow", revision=P1["revision"], site=site)
    found = {(i["name"], r["number"]): r["compatible"] for i in lib["items"] for r in i["revisions"]}
    assert found[(child["name"], 2)] is True and found[("Caller", 1)] is False
    pv = await h.ok("post", f"/revisions/{P1['revision']}/binding/preview", {"site": site, "target": C2["revision"]})
    assert pv["runnable"] and pv["to"]["number"] == 2
    res = await h.ok("post", f"/revisions/{P1['revision']}/binding", {"site": site, "target": C2["revision"],
                                                                        "token": pv["token"], "requestId": "b1"})
    assert res["activated"] and res["number"] == 2
    # without other edits the rolled-back content is revision 1 itself: it is named, nothing new is stored
    rb = await h.ok("post", f"/revisions/{res['revision']}/binding/rollback", {"site": site, "requestId": "rb1"})
    assert (rb["number"], rb["created"], rb["activated"]) == (1, False, False)
    hist = (await h.ok("get", f"/revisions/{res['revision']}/binding/history", site=site))["history"]
    assert [x["binding"]["number"] for x in hist] == [1, 2]
    stale = await api.post(f"{h.base}/revisions/{P1['revision']}/binding",
                           json={"site": site, "target": C2["revision"], "token": pv["token"], "requestId": "b2"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_head"
    auth = (await h.ok("post", f"/projects/{p}/authority", {"body": body}))["authority"]
    assert [x["agent"] for x in auth] == [a["revision"]]
    doc = await h.ok("get", f"/projects/{p}/export")
    imp = await h.ok("post", "/imports", {"document": doc, "name": "Copy", "requestId": "i1"})
    assert imp["project"] != p and len(imp["revisions"]) == sum(len(x["revisions"]) for x in doc["definitions"])
    doc["definitions"][0]["revisions"][0]["body"] = {"bad": True}
    bad = await api.post(f"{h.base}/imports", json={"document": doc, "name": "Bad", "requestId": "i2"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "import_invalid"
