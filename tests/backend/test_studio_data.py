"""Agent Studio data (MS1 A02; V13 DAT-01..04, DAT-07, UIX-02 and NATIVE/DATA at the service): value versions of a
typed run input, the trusted projection of the profile pack, the preview of a projection site, the impact of a type
revision on its callers and its adoption by one workflow, author attachments and exposing one keyed row. Every graph
and type is built from a blank project; the fixture values come from the V13 profile sample."""
import copy
import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from backend.app.studio import access, data, service
from backend.app.errors import ApiError
from backend.app.models import WfRun
from studio_support import Studio

FIX = Path(__file__).resolve().parents[2] / "requirements/20261215/Agent_Studio_V15_4/reference/baseline/V13/fixtures/profile"
F = lambda i, t, req=True, vis="public": {"id": i, "type": t, "required": req, "nullable": False, "visibility": vis}  # noqa: E731
S = lambda base, unit=None: {"kind": "scalar", "base": base, **({"unit": unit} if unit else {})}  # noqa: E731
MAP_A = {"include": ["latencyUs", "counters"], "requiredIds": ["bandwidth"], "itemFields": ["id", "value", "unit"]}
MAP_B = dict(MAP_A, requiredIds=["bandwidth", "l2_hit"])
ANALYST = """---
name: analyst
description: Compare the measured latency with the goal.
---
# Analyst

Return the latency minus the goal and the ids of the rows received, in order.
"""


def fixture(name):
    return json.loads((FIX / name).read_text())


def profile_type(latency_unit="µs", extra_fields=()):
    return {"type": {"kind": "record", "fields": [
        F("latencyUs", S("positiveInteger", latency_unit)),
        F("counters", {"kind": "collection", "item": {"ref": "Counter"}, "key": "id"}),
        F("extra", {"kind": "map", "value": S("string")}, False),
        F("analysis", {"kind": "document", "mediaType": "text/markdown"}, False),
        F("trace", {"kind": "artifact"}, False, "reviewer"), *extra_fields]}}


def graph(agent_rev, mapping=MAP_A):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "project", "returns": ["completed"],
            "data": {"source": {"type": "KernelProfile", "input": "profile"}, "goal": {"type": "LatencyUs", "input": "goalUs"},
                     "map": {"type": "ProjectionMap", "literal": mapping}, "visible": {"type": "AnalystView"},
                     "comment": {"type": "Analysis"}, "result": {"type": "Analysis"}},
            "nodes": {"project": {"kind": "task", "handler": "profile.project@1", "in": {"source": "source", "map": "map"},
                                  "out": {"view": "visible"}, "next": {"done": {"node": "analyze"}}},
                      "analyze": {"kind": "agent", "handler": f"agent.{agent_rev}", "in": {"profile": "visible", "goalUs": "goal"},
                                  "out": {"analysis": "comment"}, "next": {"done": {"node": "finish"}}},
                      "finish": {"kind": "end", "handler": "core.project@1", "in": {"analysis": "comment"},
                                 "out": {"analysis": "result"}}}}


class Profile:
    """The profile project, hand-built: five types, the Analyst (a scripted provider), workflow A."""

    def __init__(self, st: Studio):
        self.st = st
        st.new_project("Blank")
        st.w(service.install_packs, st.actor, ["profile"])
        st.component("type", "Counter", {"type": {"kind": "record", "fields": [
            F("id", S("string")), F("value", S("finiteNumber")), F("unit", {"kind": "enum", "values": ["GB/s", "%"]})]}})
        st.component("type", "LatencyUs", {"type": S("positiveInteger", "µs")})
        self.kp1 = st.component("type", "KernelProfile", profile_type())
        st.component("type", "AnalystView", {"type": {"kind": "record", "fields": [
            F("latencyUs", S("positiveInteger", "µs")),
            F("counters", {"kind": "collection", "item": {"ref": "Counter"}, "key": "id"})]}})
        st.component("type", "Analysis", {"type": {"kind": "record", "fields": [
            F("gapUs", S("integer", "µs")), F("usedIds", {"kind": "list", "item": S("string")})]}})
        sk = st.skill("Analyst skill", ANALYST)
        mo = st.model("Analyst model", provider="provider.profile-scripted@1")
        self.agent = st.component("agent", "Analyst", {
            "interface": {"inputs": {"profile": "AnalystView", "goalUs": "LatencyUs"}, "outputs": {"analysis": "Analysis"},
                          "outcomes": {"done": ["analysis"]}},
            "instructions": "Compare.", "model": mo["revision"], "skill": sk["revision"], "tools": [], "policy": None})
        self.trace = st.w(data.attach, st.actor, st.project, {"mediaType": "text/plain", "text": "test-trace-7"})
        self.wf_a = st.component("workflow", "Analysis", graph(self.agent["revision"]))

    def value(self, name):
        v = fixture(name)["profile"]
        if "trace" in v:
            v["trace"] = {"ref": self.trace["ref"], "version": 1}
        return v

    def freeze(self, value, base=None, port="profile", type_="KernelProfile"):
        body = {"project": self.st.project, "port": port, "type": type_, "value": value, "requestId": self.st.key("i")}
        if base:
            body["baseVersion"] = base
        return self.st.w(service.freeze_input, self.st.actor, body)["inputVersion"]

    def run(self, rev, profile_iv, goal_iv):
        rid = self.st.launch(rev, {"profile": profile_iv, "goalUs": goal_iv})
        payload = [a.get("data") for a in access.assembled(self.st.host, rid, content=True)]
        return rid, payload

    def revisions(self):
        with service.connection(self.st.path) as db:
            return db.execute("SELECT count(*) FROM revision").fetchone()[0]


@pytest.fixture
def pf():
    st = Studio()
    try:
        yield Profile(st)
    finally:
        st.close()


def test_dat01_appending_a_row_makes_a_new_value_version_and_the_analyst_payload_stays_expected_a(pf):
    st, exp_a = pf.st, fixture("expected-A.json")
    goal = pf.freeze(70, port="goalUs", type_="LatencyUs")
    initial = pf.freeze(pf.value("input-initial.json"))
    rid, payload = pf.run(pf.wf_a["revision"], initial, goal)
    assert st.run(rid)["status"] == "completed" and payload == [exp_a["agentInput"]]
    assert st.outputs(rid) == exp_a["terminalOutput"]
    revs = pf.revisions()
    # append L2 to the declared collection, keep the initial mapping
    grown = copy.deepcopy(pf.value("input-initial.json"))
    grown["counters"].append({"id": "l2_hit", "value": 87, "unit": "%"})
    v2 = pf.freeze(grown, base=initial)
    listed = st.r(data.values, st.actor, st.project, "profile")["values"]
    assert [(v["inputVersion"], v["number"], v["baseVersion"]) for v in listed] == [(initial, 1, None), (v2, 2, initial)]
    assert listed[1]["value"]["counters"][-1]["id"] == "l2_hit"
    assert pf.revisions() == revs  # no type or graph revision
    rid2, payload2 = pf.run(pf.wf_a["revision"], v2, goal)
    assert payload2 == [exp_a["agentInput"]] and st.outputs(rid2) == exp_a["terminalOutput"]
    # the expanded sample (occupancy, a map, a document and the trace too) gives the same Agent input
    rid3, payload3 = pf.run(pf.wf_a["revision"], pf.freeze(pf.value("input-expanded.json"), base=v2), goal)
    assert payload3 == [exp_a["agentInput"]]


def test_dat02_a_reviewed_map_change_gives_only_that_binding_l2_in_selection_order(pf):
    st, exp_a, exp_b = pf.st, fixture("expected-A.json"), fixture("expected-B.json")
    wf_b = st.edit(pf.wf_a["revision"], lambda b: b["data"]["map"].update(literal=MAP_B))
    assert wf_b["number"] == 2 and wf_b["definition"] == pf.wf_a["definition"]
    goal = pf.freeze(70, port="goalUs", type_="LatencyUs")
    expanded, reordered = pf.freeze(pf.value("input-expanded.json")), pf.freeze(pf.value("input-reordered.json"))
    _, pb = pf.run(wf_b["revision"], expanded, goal)
    _, pr = pf.run(wf_b["revision"], reordered, goal)
    _, pa = pf.run(pf.wf_a["revision"], expanded, goal)
    assert pb == [exp_b["agentInput"]] and pr == [exp_b["agentInput"]]  # by id and mapping order, never by position
    assert pa == [exp_a["agentInput"]]  # revision 1 keeps its own binding
    # B on the initial sample: the missing selected key is named and the Analyst is never called
    rid = st.launch(wf_b["revision"], {"profile": pf.freeze(pf.value("input-initial.json")), "goalUs": goal})
    assert st.run(rid)["status"] == "failed"
    assert access.assembled(st.host, rid, content=True) == []
    assert "l2_hit" in json.dumps(st.events(rid))
    # the preview of the projection site gives the same view and runs nothing
    before = pf.revisions()
    pv = st.r(data.preview, st.actor, st.project, {"revision": wf_b["revision"], "node": "project",
                                                   "inputs": {"profile": reordered}})
    assert pv["ok"] and pv["output"] == {"view": exp_b["agentInput"]["profile"]}
    miss = st.r(data.preview, st.actor, st.project, {"revision": wf_b["revision"], "node": "project",
                                                     "values": {"source": pf.value("input-initial.json")}})
    assert not miss["ok"] and miss["diagnostics"][0]["code"] == "missing_selected_id"
    assert pf.revisions() == before


def test_dat03_an_optional_field_is_compatible_and_a_unit_change_blocks_adoption_at_the_port(pf):
    st = pf.st
    other = st.component("workflow", "Other analysis", graph(pf.agent["revision"]))
    kp = pf.kp1
    # an optional record field: compatible, nothing re-pinned until a caller adopts it
    kp2 = st.edit(kp["revision"], lambda b: b["type"]["fields"].append(F("host", S("string"), False)))
    imp = st.r(data.impact, st.actor, st.project, "KernelProfile", None)
    assert imp["latest"]["number"] == 2 and {s["name"] for s in imp["sites"]} == {"Analysis", "Other analysis"}
    site = next(s for s in imp["sites"] if s["name"] == "Analysis")
    assert site["pinned"]["number"] == 1 and site["compatible"]
    assert site["changes"] == [{"path": "host", "change": "field_added", "compatible": True, "message": "host added (optional)"}]
    assert {"node": "project", "port": "source", "data": "source"} in site["ports"] and site["inputs"] == ["profile"]
    got = st.w(data.adopt, st.actor, st.project, "KernelProfile",
               {"revision": pf.wf_a["revision"], "requestId": st.key("a")})
    assert got["number"] == 2 and got["to"]["number"] == 2 and got["previous"]["number"] == 1
    # the unit of the required latency changes: incompatible, refused at the port reading the type
    st.edit(kp2["revision"], lambda b: b["type"]["fields"][0]["type"].update(unit="ms"))
    imp = st.r(data.impact, st.actor, st.project, "KernelProfile", None)
    site = next(s for s in imp["sites"] if s["name"] == "Analysis")
    assert site["pinned"]["number"] == 2 and not site["compatible"]
    assert [c["change"] for c in site["changes"]] == ["unit"] and site["changes"][0]["path"] == "latencyUs"
    with pytest.raises(ApiError) as e:
        st.w(data.adopt, st.actor, st.project, "KernelProfile", {"revision": got["revision"], "requestId": st.key("a")})
    diags = e.value.details["diagnostics"]
    assert e.value.code == "incompatible_type" and diags[0]["path"] == "nodes.project.in.source"
    assert (diags[0]["node"], diags[0]["port"]) == ("project", "source") and "µs" in diags[0]["message"]
    # prior callers keep their pins; the other site is untouched
    pins = lambda rid: dict(st.r(lambda db, a, r: service.release._pins(db, r), st.actor, rid))  # noqa: E731
    assert pins(pf.wf_a["revision"])["type:KernelProfile"] == kp["revision"]
    assert pins(got["revision"])["type:KernelProfile"] == kp2["revision"]
    assert pins(other["revision"])["type:KernelProfile"] == kp["revision"]
    # freezing a new revision now (it would pin the latest type) is refused at the same port
    d = st.draft_from(got["revision"])
    v = st.validate(d)
    assert not v["valid"] and any(x["path"] == "nodes.project.in.source" and x["code"] == "incompatible_projection"
                                  for x in v["diagnostics"])


def _launches(st):
    with service.connection(st.path) as db:
        meta = db.execute("SELECT count(*) FROM run_meta").fetchone()[0]
    with st.host.db.read() as s:
        return meta, s.scalar(select(func.count()).select_from(WfRun))


def _refused_launch(pf, inputs):
    """A launch refused before its reservation: no run_meta row (nothing pending) and no engine run (no dispatch)."""
    before = _launches(pf.st)
    with pytest.raises(ApiError) as e:
        pf.st.launch(pf.wf_a["revision"], inputs)
    assert _launches(pf.st) == before
    return e.value


def test_dat03b_a_same_name_unit_change_is_refused_at_launch_on_a_scalar_input(pf):
    st = pf.st
    goal_us = pf.freeze(70, port="goalUs", type_="LatencyUs")
    lat = st.r(lambda db, a: service.latest_type(db, st.project, "LatencyUs"), st.actor)
    st.edit(lat, lambda b: b["type"].update(unit="ms"))
    goal_ms = pf.freeze(70, port="goalUs", type_="LatencyUs")
    listed = {v["inputVersion"]: v for v in st.r(data.values, st.actor, st.project, "goalUs")["values"]}
    assert listed[goal_us]["typeRevision"]["number"] == 1 and listed[goal_ms]["typeRevision"]["number"] == 2
    assert listed[goal_us]["digest"] != listed[goal_ms]["digest"]  # the same number under another definition
    profile = pf.freeze(pf.value("input-initial.json"))
    err = _refused_launch(pf, {"profile": profile, "goalUs": goal_ms})
    d = err.details["diagnostics"][0]
    assert err.code == "incompatible_unit" and d["path"] == "inputs.goalUs" and d["port"] == "goalUs"
    assert (d["inputUnit"], d["workflowUnit"]) == ("ms", "µs") and "ms" in d["message"] and "µs" in d["message"]
    assert "goalUs" in d["message"]
    # the original input still runs with the original workflow
    rid, payload = pf.run(pf.wf_a["revision"], profile, goal_us)
    assert st.run(rid)["status"] == "completed" and payload == [fixture("expected-A.json")["agentInput"]]


def test_dat03c_a_unit_change_of_a_nested_record_field_is_refused_and_a_compatible_change_launches(pf):
    st, exp_a = pf.st, fixture("expected-A.json")
    goal = pf.freeze(70, port="goalUs", type_="LatencyUs")
    original = pf.freeze(pf.value("input-initial.json"))
    # an optional field added: compatible, and a value that satisfies revision 1 launches the workflow pinning it
    kp2 = st.edit(pf.kp1["revision"], lambda b: b["type"]["fields"].append(F("host", S("string"), False)))
    fits = pf.freeze(pf.value("input-initial.json"))
    rid, payload = pf.run(pf.wf_a["revision"], fits, goal)
    assert st.run(rid)["status"] == "completed" and payload == [exp_a["agentInput"]]
    # a value using the new field does not satisfy revision 1: refused before anything is reserved
    extra = pf.freeze(dict(pf.value("input-initial.json"), host="gpu-7"))
    err = _refused_launch(pf, {"profile": extra, "goalUs": goal})
    assert err.details["diagnostics"][0]["path"].startswith("inputs.profile")
    # the unit of the nested latency field changes, the type name stays KernelProfile
    st.edit(kp2["revision"], lambda b: b["type"]["fields"][0]["type"].update(unit="ms"))
    in_ms = pf.freeze(pf.value("input-initial.json"))
    err = _refused_launch(pf, {"profile": in_ms, "goalUs": goal})
    d = err.details["diagnostics"][0]
    assert err.code == "incompatible_unit" and (d["port"], d["field"]) == ("profile", "latencyUs")
    assert (d["inputUnit"], d["workflowUnit"]) == ("ms", "µs")
    # the original input still runs with its original workflow
    rid, payload = pf.run(pf.wf_a["revision"], original, goal)
    assert st.run(rid)["status"] == "completed" and payload == [exp_a["agentInput"]]


def test_dat03d_an_input_stored_before_type_pins_were_recorded_is_still_checked_by_its_type_revision(pf):
    st = pf.st
    lat = st.r(lambda db, a: service.latest_type(db, st.project, "LatencyUs"), st.actor)
    st.edit(lat, lambda b: b["type"].update(unit="ms"))
    goal_ms = pf.freeze(70, port="goalUs", type_="LatencyUs")
    with service.connection(st.path) as db:
        row = db.execute("SELECT * FROM input_version WHERE ver_id=?", (goal_ms,)).fetchone()
        prov = json.loads(row["provenance"])
        assert set(prov["typePins"]) == {"LatencyUs"}
        legacy = dict(row, provenance=json.dumps({"typeRevision": prov["typeRevision"]}))
        probs = data.input_problems(db, pf.wf_a["revision"], "goalUs", legacy)
    assert [p["code"] for p in probs] == ["incompatible_unit"]


def test_dat04_a_map_a_document_and_a_trace_survive_reopen_reach_no_analyst_and_preview_executes_nothing(pf):
    st, exp_a = pf.st, fixture("expected-A.json")
    goal = pf.freeze(70, port="goalUs", type_="LatencyUs")
    first = pf.freeze(pf.value("input-expanded.json"))
    edited = pf.value("input-expanded.json")
    edited["extra"] = {"shape": "2048 x 4096", "dtype": "fp16"}
    edited["analysis"] = {"mediaType": "text/markdown", "text": "# Note\n\n<script>alert(1)</script> `rm -rf /`"}
    other = st.w(data.attach, st.actor, st.project, {"mediaType": "text/plain", "text": "test-trace-8"})
    edited["trace"] = {"ref": other["ref"], "version": 1}
    v2 = pf.freeze(edited, base=first)
    st.restart()  # reopen: a new process on the same store
    listed = {v["inputVersion"]: v for v in st.r(data.values, st.actor, st.project, "profile")["values"]}
    assert listed[v2]["value"]["extra"] == edited["extra"] and listed[v2]["value"]["analysis"] == edited["analysis"]
    assert listed[v2]["value"]["trace"] == edited["trace"] and listed[first]["value"]["extra"] == {"shape": "1024 x 4096"}
    meta = st.r(data.attachment, st.actor, st.project, other["ref"])
    assert meta["sha256"] == other["sha256"] and "text" not in meta
    rid, payload = pf.run(pf.wf_a["revision"], v2, goal)
    assert payload == [exp_a["agentInput"]]
    seen = json.dumps(payload)
    assert "shape" not in seen and "script" not in seen and other["ref"] not in seen and "trace" not in seen
    with service.connection(st.path) as db:
        runs_before = db.execute("SELECT count(*) FROM run_meta").fetchone()[0]
    pv = st.r(data.preview, st.actor, st.project, {"revision": pf.wf_a["revision"], "node": "project", "values": {"source": edited}})
    assert pv["ok"] and pv["output"] == {"view": exp_a["agentInput"]["profile"]}
    with service.connection(st.path) as db:
        assert db.execute("SELECT count(*) FROM run_meta").fetchone()[0] == runs_before
    # a reference to an artifact nobody registered never reaches a run
    with pytest.raises(ApiError) as e:
        st.launch(pf.wf_a["revision"], {"profile": pf.freeze(dict(edited, trace={"ref": "nowhere", "version": 1})),
                                        "goalUs": goal})
    assert "unknown_artifact" in json.dumps(e.value.details)


def test_dat07_one_collection_of_100_rows_pinning_is_layout_and_expose_adds_one_typed_projection(pf):
    st = pf.st
    checker = st.agent("Checker", {"inputs": {"counter": {"type": "Counter", "required": False}, "goalUs": "LatencyUs"},
                                   "outputs": {"seen": "Text"}, "outcomes": {"done": ["seen"]}},
                       "---\nname: checker\ndescription: Name the counter.\nparameters: [counter, goalUs]\noutputs:\n"
                       "  seen: \"counter.id\"\n---\n# Checker\n")
    g = graph(pf.agent["revision"])
    g["data"]["seen"] = {"type": "Text"}
    g["nodes"]["analyze"]["next"] = {"done": {"node": "check"}}
    g["nodes"]["check"] = {"kind": "agent", "handler": f"agent.{checker['agent']['revision']}", "in": {"goalUs": "goal"},
                           "out": {"seen": "seen"}, "next": {"done": {"node": "finish"}}}
    wf = st.component("workflow", "Fold", g)
    assert wf["diagnostics"] == [] or all(d["severity"] != "error" for d in wf["diagnostics"])
    rows = [{"id": f"c{i:03d}", "value": i, "unit": "%"} for i in range(100)]
    rows[0] = {"id": "bandwidth", "value": 315, "unit": "GB/s"}
    value = {"latencyUs": 76, "counters": rows}
    iv = pf.freeze(value)
    assert len(st.r(data.values, st.actor, st.project, "profile")["values"]) == 1  # one collection value
    # pinning a row is layout: the draft's layout changes, no revision
    d = st.draft_from(wf["revision"])
    revs = pf.revisions()
    st.save(d, d["body"], {**(d.get("layout") or {}), "data": {"source": {"folded": True, "pinned": ["c042"]}}})
    assert pf.revisions() == revs
    body = {"revision": wf["revision"], "source": "source", "field": "counters", "row": "c042", "consumer": "check.counter"}
    pre = st.r(data.expose, st.actor, st.project, dict(body, dryRun=True))
    assert pf.revisions() == revs
    got = st.w(data.expose, st.actor, st.project, dict(body, requestId=st.key("x")))
    assert got["number"] == 2 and got["added"] == pre["added"] and got["body"] == pre["body"]
    d2 = got["body"]
    assert set(d2["nodes"]) - set(g["nodes"]) == {got["added"]["node"]} and len(set(d2["data"]) - set(g["data"])) == 2
    pick = d2["nodes"][got["added"]["node"]]
    assert pick["handler"] == "profile.row@1" and pick["in"]["source"] == "source"
    assert d2["data"][pick["in"]["pick"]] == {"type": "RowPick", "literal": {"field": "counters", "key": "id", "id": "c042"}}
    assert d2["data"][pick["out"]["row"]] == {"type": "Counter"} and d2["nodes"]["check"]["in"]["counter"] == pick["out"]["row"]
    assert d2["data"]["source"] == g["data"]["source"]  # still one data node on one port
    assert sum(len(n.get("in") or {}) for n in d2["nodes"].values()) == sum(len(n.get("in") or {}) for n in g["nodes"].values()) + 3
    goal = pf.freeze(70, port="goalUs", type_="LatencyUs")
    rid = st.launch(got["revision"], {"profile": iv, "goalUs": goal})
    assert st.run(rid)["status"] == "completed"
    sent = [a.get("data") for a in access.assembled(st.host, rid, content=True)]
    assert {"counter": {"id": "c042", "value": 42, "unit": "%"}, "goalUs": 70} in sent
    # access and types are checked before anything is written
    for change, code in (({"field": "trace"}, "restricted_transfer"), ({"field": "nope"}, "no_field"),
                         ({"field": "extra"}, "not_exposable"), ({"source": "nope"}, "no_data"),
                         ({"consumer": "check.nope"}, "no_consumer"), ({"consumer": "check.goalUs"}, "bound_port")):
        with pytest.raises(ApiError) as e:
            st.r(data.expose, st.actor, st.project, dict(body, dryRun=True, revision=got["revision"], **change))
        assert e.value.code == code, change
    with pytest.raises(ApiError) as e:  # made on revision 1: stale
        st.w(data.expose, st.actor, st.project, dict(body, requestId=st.key("x")))
    assert e.value.code == "stale_head"


def test_dat07_a_restricted_row_field_is_never_exposed(pf):
    st = pf.st
    st.component("type", "Secret", {"type": {"kind": "record", "fields": [F("id", S("string")),
                                                                          F("token", S("string"), True, "reviewer")]}})
    st.edit(pf.kp1["revision"], lambda b: b["type"]["fields"].append(
        F("secrets", {"kind": "collection", "item": {"ref": "Secret"}, "key": "id"}, False)))
    wf = st.component("workflow", "Analysis 2", graph(pf.agent["revision"]))
    with pytest.raises(ApiError) as e:
        st.r(data.expose, st.actor, st.project, {"revision": wf["revision"], "source": "source", "field": "secrets",
                                                  "row": "x", "consumer": "analyze.profile", "dryRun": True})
    assert e.value.code == "restricted_transfer"
