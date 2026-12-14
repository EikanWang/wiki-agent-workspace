"""Native workflows (schema 3 / 4) and the Data editor: the profile demonstration (requirements V7 fixtures/profile),
DAT-01…DAT-08, OBS-02, RUN-01 and the schema 3 / 4 grammar checks this host build supports. Synthetic data only."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfData, WfInvocation, WfRun, WfTrace, WfTransition
from backend.app.workflows.definition import validate
from backend.app.workflows.engine import DefinitionError, Engine
from backend.app.workflows.native import grammar, profile, service
from backend.app.workflows.native.packages import PackageError, PackageStore, identity
from backend.app.workflows.native.types import check
from backend.app.workflows.registry import default_releases

REQ = Path(__file__).resolve().parents[2] / "requirements" / "20261212" / "Agent_System_V7" / "fixtures" / "profile"


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def steps(db: Database, rid: str) -> list[str]:
    with db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
    return [f"{t.node}.{t.outcome}" if t.kind == "node" else t.node for t in trs if t.kind in ("node", "end")]


def invocations(db: Database, rid: str) -> list[WfInvocation]:
    with db.read() as s:
        return list(s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid)))


def output(db: Database, rid: str) -> dict:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        return json.loads(r.output_json or "{}")


def model_calls(db: Database, rid: str) -> int:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        return json.loads(r.world_json or "{}").get("modelCalls", 0)


# =========================================================================== fixtures, releases and the package
SHIPPED = {  # the byte identity of every fixture copy this repository ships (the requirement package's files)
    "profile/registry-1.json": "6d7a547bdd5eabb41b17a8f52443b72da9348f3d04d0390580b65d90579a6157",
    "profile/registry-2.json": "7c829d460995ae4d53a934c85f09af16594a3e5d78bd2e03ab0f4c2bcfec5188",
    "profile/workflow-A.json": "d0af33ae4c6c8f70a70527103f5b3f0ff8bc7c57024c0ec20aa8d48f83ee637f",
    "profile/workflow-B.json": "e20c09fac6659ca42ac57011e2d22d58ec2fbeb693d9d0e011743593819eff7b",
    "profile/input-initial.json": "ba939eb13e8fdfe9511826fae3fe6dba3589451ea160bde5413d0bb43cb4ab8e",
    "profile/input-expanded.json": "09620884bb15cb9eb6def75408fac360ee00dd825d22a09d14a862a5cfa75a08",
    "profile/input-reordered.json": "17bc235bec2ec3fc8fbab8aac571eb5751ef1a28289f3fe74db39e1a17052f8f",
    "profile/expected-A.json": "95ac6f0d06989d59f640037d6047d2e1a058f1c22cd49f40077389b2bf998dd7",
    "profile/expected-B.json": "5b6e6435d4697ca06452909d0e660a4416d2940e227915e607e5d6f23bee74e5",
    "profile/packages/profile-analyst/SKILL.md": "fe45303ccabbe7d1bcb37109462201046a197008a2e6261b50ddf59d2b882603",
    "canvas/latency-canvas.json": "4d63f1f2e440aae5b6d7ffdf002f8c4b74d4db9fef92f258ca9de918e060cc7b",
    "canvas/skill-editor-probe.json": "bc74b9c8cfde6d9d31af52b9d8644bf0a136d607b29b2b7da35574829caf3dda",
}


def test_shipped_fixture_copies_keep_their_bytes():
    native_dir = profile.DIR.parent
    got = {n: hashlib.sha256((native_dir / n).read_bytes()).hexdigest() for n in SHIPPED}
    assert got == SHIPPED


def test_shipped_fixture_copies_equal_the_requirement_package():
    names = ["registry-1.json", "registry-2.json", "workflow-A.json", "workflow-B.json", "input-initial.json",
             "input-expanded.json", "input-reordered.json", "expected-A.json", "expected-B.json"]
    if not REQ.is_dir():
        pytest.skip("the requirement package is not in this checkout")
    for n in names:
        assert (profile.DIR / n).read_bytes() == (REQ / n).read_bytes(), n
    graphs = REQ.parent / "graphs"
    for n in ("latency-canvas.json", "skill-editor-probe.json"):
        assert (profile.DIR.parent / "canvas" / n).read_bytes() == (graphs / n).read_bytes(), n
    assert (profile.PACKAGES / "profile-analyst" / "SKILL.md").read_bytes() == (REQ / "profile-analyst" / "SKILL.md").read_bytes()


def test_releases_differ_only_in_the_projection_selection():
    r1, r2 = json.loads((profile.DIR / "registry-1.json").read_text()), json.loads((profile.DIR / "registry-2.json").read_text())
    for k in ("release",):
        r1.pop(k), r2.pop(k)
    assert r1["projection"].pop("requiredIds") == ["bandwidth"]
    assert r2["projection"].pop("requiredIds") == ["bandwidth", "l2_hit"]
    assert r1 == r2
    rels = default_releases()
    a, b = rels["profile-demo@1"], rels["profile-demo@2"]
    assert a.digest != b.digest and a.digest.startswith("sha256:")
    ma, mb = a.manifest(), b.manifest()
    assert ma["release"] == "profile-demo@1" and mb["release"] == "profile-demo@2"
    assert ma["handlers"]["profile.project"]["config"]["requiredIds"] == ["bandwidth"]
    assert mb["handlers"]["profile.project"]["config"]["requiredIds"] == ["bandwidth", "l2_hit"]
    assert service._strip(ma, "profile.project") == service._strip(mb, "profile.project")
    # both bind the one reviewed package, by its host-computed identity
    pa = ma["handlers"]["profile.analyze"]["role"]["package"]
    assert pa == mb["handlers"]["profile.analyze"]["role"]["package"] and pa["root"] == "profile-analyst"
    ident = identity(profile.PACKAGES / "profile-analyst")
    raw = (profile.PACKAGES / "profile-analyst" / "SKILL.md").read_bytes()
    assert ident["entries"] == [{"path": "SKILL.md", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                                 "executable": False}]
    assert pa["digest"] == ident["digest"]
    # the metadata files are verified before translation
    assert a.metadata["sha256"] == profile.METADATA["profile-demo@1"][1]


def test_package_loader_refuses_changed_bytes(tmp_path):
    root = tmp_path / "profile-analyst"
    shutil.copytree(profile.PACKAGES / "profile-analyst", root)
    store = PackageStore()
    pkg = store.register("profile.analyst@1", root)
    text, receipt = store.load("profile.analyst@1", pkg.digest)
    assert text.startswith("---") or text and receipt["digest"] == pkg.digest and receipt["files"] == ["SKILL.md"]
    (root / "SKILL.md").write_bytes((root / "SKILL.md").read_bytes() + b"\nchanged\n")
    with pytest.raises(PackageError) as e:
        store.load("profile.analyst@1", pkg.digest)
    assert e.value.code == "skill_changed"
    with pytest.raises(PackageError):
        store.get("profile.analyst@9")


def test_the_trace_digest_is_computed_at_registration_and_read_only_by_the_reviewer():
    reg = default_releases()["profile-demo@1"]
    meta = reg.artifacts.known("fixture/trace-7", 1)
    assert meta["sha256"] == hashlib.sha256(b"test-trace-7").hexdigest()
    assert reg.artifacts.read("fixture/trace-7", 1, ("public", "reviewer")) == b"test-trace-7"
    from backend.app.workflows.isolation import Denied
    with pytest.raises(Denied):
        reg.artifacts.read("fixture/trace-7", 1, ("public",))
    with pytest.raises(Denied):
        reg.artifacts.metadata("fixture/trace-7", 1, ("public",))


# =========================================================================== the five profile rows (RUN-01)
@pytest.mark.parametrize("row", list(profile.ROWS))
async def test_profile_rows(db, row):
    eng = Engine(db)
    rid = await profile.run_row(eng, row)
    spec = profile.ROWS[row]
    run = eng.load(rid)
    if spec["expected"] is None:
        assert run.status == "failed"
        out = output(db, rid)
        assert out["exitReason"] == "invalid_input"
        assert [d["code"] for d in out["diagnostics"]] == ["missing_selected_id"]
        assert out["diagnostics"][0]["path"] == "source.counters[id=l2_hit]"
        assert model_calls(db, rid) == 0 and invocations(db, rid) == []
        assert steps(db, rid) == []  # nothing committed past the entry
        return
    exp = profile.expected(spec["expected"])
    assert run.status == exp["status"]
    assert steps(db, rid) == exp["steps"]
    assert output(db, rid)["outputs"] == exp["terminalOutput"]
    inv = invocations(db, rid)
    assert len(inv) == 1 and model_calls(db, rid) == 1
    captured = inv[0].input_json
    assert json.loads(captured) == exp["agentInput"]
    assert inv[0].input_sha256 == hashlib.sha256(captured.encode()).hexdigest()
    # the selection order is the binding's, never the source row order
    assert [c["id"] for c in json.loads(captured)["profile"]["counters"]] == exp["terminalOutput"]["analysis"]["usedIds"]
    receipt = json.loads(inv[0].loader_json)
    assert receipt["skill"] == "profile.analyst@1" and receipt["package"] == "profile-analyst"
    assert receipt["digest"] == identity(profile.PACKAGES / "profile-analyst")["digest"]
    # the data portion excludes the protected instructions, the extension map, the document and the trace
    for word in ("trace", "shape", "workload", "occupancy", "profile analyst of a local fixture"):
        assert word not in captured
    with db.read() as s:
        tr = s.get(WfTrace, inv[0].id)
        assert "test-trace-7" not in tr.request_json and "fixture/trace-7" not in tr.request_json
        assert "1024 x 4096" not in tr.request_json and "Check the workload" not in tr.request_json


async def test_pins_are_separate_identities(db):
    eng = Engine(db)
    rid = await profile.run_row(eng, "A+initial")
    res = eng.load(rid).resolved
    ident = res["_identity"]
    assert ident["product"].startswith("wiki-agent-workspace@")
    assert (ident["schemaVersion"], ident["workflow"], ident["revision"], ident["registry"]) == (4, "profile-analysis", 1, "profile-demo@1")
    assert res["_release"]["digest"] == default_releases()["profile-demo@1"].digest
    assert res["_nodes"]["analyze"]["packageDigest"] == res["_packages"]["profile.analyst@1"]["digest"]
    b = res["_bindings"]["analyze.profile"]
    assert b["producer"] == "project.view" and b["projection"]["requiredIds"] == ["bandwidth"]
    assert res["_bindings"]["project.source"]["producer"] == "input:profile"
    # the run id is the row's own; the op ids use the one scheduler's format
    with db.read() as s:
        ops = [t.op_id for t in s.scalars(select(WfTransition).where(WfTransition.run_id == rid, WfTransition.kind == "node"))]
    assert ops == [f"{rid}:-:0:project", f"{rid}:-:0:analyze"]


async def test_restart_resumes_a_native_run_from_its_checkpoint(db):
    eng = Engine(db)
    rid = profile.start_fixture(eng, "profile-expanded", profile.definition_for(revision="B"))
    await eng.drive(rid, until=lambda r: r.node == "analyze")  # "crash" after the projection committed
    assert eng.load(rid).node == "analyze"
    eng2 = Engine(db, adapters_factory=lambda row: profile.adapters_for(row.fixture, profile.make_world(row.fixture, json.loads(row.world_json))))
    out = await eng2.recover()
    assert rid in out["resumed"]
    assert eng2.load(rid).status == "completed"
    assert output(db, rid)["outputs"] == profile.expected("B")["terminalOutput"]
    assert len(invocations(db, rid)) == 1  # the projection ran once, the leaf once
    with db.read() as s:
        assert len(list(s.scalars(select(WfData).where(WfData.run_id == rid, WfData.node == "project")))) == 1


# =========================================================================== the grammar (schema 3 / 4)
def _regs():
    return default_releases()


def _errs(d) -> list[tuple[str, str]]:
    return [(e["path"], e.get("code", "")) for e in validate(d, _regs()).errors]


def test_both_profile_graphs_validate_and_schema2_is_unchanged():
    assert _errs(profile.definition_for(revision="A")) == []
    assert _errs(profile.definition_for(revision="B")) == []
    d2 = {"schemaVersion": 2, "id": "x", "revision": 1, "registry": "profile-demo@1", "entry": "a", "nodes": {"a": {"kind": "end", "handler": "h"}}}
    assert any("native release" in e["message"] for e in validate(d2, _regs()).errors)


def test_grammar_diagnostics_name_the_offending_path():
    base = profile.definition_for(revision="A")

    def edit(f):
        d = copy.deepcopy(base)
        f(d)
        return _errs(d)

    assert ("nodes.project.extra", "unknown_field") in edit(lambda d: d["nodes"]["project"].update(extra=1))
    assert ("returns", "missing_field") in edit(lambda d: d.pop("returns"))
    assert ("returns", "bad_returns") in edit(lambda d: d.update(returns=["completed", "completed"]))
    assert ("returns", "unproducible_return") in edit(lambda d: d.update(returns=["completed", "partial"]))
    assert ("nodes.analyze.in.profile", "dangling_data") in edit(lambda d: d["nodes"]["analyze"]["in"].update(profile="nope"))
    assert ("nodes.analyze.out.analysis", "two_producers") in edit(lambda d: d["nodes"]["analyze"]["out"].update(analysis="visible"))
    assert ("nodes.analyze.in.goalUs", "type_mismatch") in edit(lambda d: d["nodes"]["analyze"]["in"].update(goalUs="visible"))
    assert ("nodes.project.inputs", "mixed_maps") in edit(lambda d: d["nodes"]["project"].update(inputs={}))
    assert ("data.visible", "no_producer") in edit(lambda d: d["nodes"]["project"].update(out={}))
    assert ("nodes.analyze.skill", "bad_binding") in edit(lambda d: d["nodes"]["analyze"].update(skill="profile.analyst@2"))
    assert ("nodes.finish.next.done", "unknown_outcome") not in edit(lambda d: None)
    # a control cycle
    assert any(c == "cycle" for _, c in edit(lambda d: d["nodes"]["analyze"]["next"].update(done={"node": "project"})))
    # a consumer that runs before its producer
    def early(d):
        d["entry"] = "analyze"
        d["nodes"]["analyze"]["next"]["done"] = {"node": "project"}
        d["nodes"]["project"]["next"]["done"] = {"node": "finish"}
    assert ("nodes.analyze.in.profile", "unsatisfied_dependency") in edit(early)
    # a control node has its own closed shape (a Decision has no handler and needs an operator)
    got = edit(lambda d: d["nodes"]["project"].update(kind="decision"))
    assert ("nodes.project.handler", "unknown_field") in got and ("nodes.project.op", "missing_field") in got
    # a call has its own closed shape (no handler; it names the child revision); schema 3 is one top-level Loop
    # followed by End
    got = edit(lambda d: d["nodes"]["project"].update(kind="workflowAgent"))
    assert ("nodes.project.handler", "unknown_field") in got and ("nodes.project.workflow", "missing_field") in got
    assert ("nodes", "unsupported_nesting") in edit(lambda d: (d.update(schemaVersion=3), d.pop("returns")))


async def test_an_invalid_native_graph_never_starts(db):
    eng = Engine(db)
    d = profile.definition_for(revision="A")
    d["nodes"]["analyze"]["in"]["profile"] = "nope"
    with pytest.raises(DefinitionError):
        profile.start_fixture(eng, "profile-initial", d)
    with db.read() as s:
        assert s.scalar(select(WfRun.id)) is None


# =========================================================================== DAT-06 / DAT-08 type and access checks
def test_dat06_zero_false_null_absent_duplicate_are_distinct():
    reg = default_releases()["profile-demo@1"]
    T = reg.types
    good = profile.inputs_for("profile-initial")["profile"]
    zero = copy.deepcopy(good)
    zero["counters"][0]["value"] = 0
    assert check(zero, {"ref": "KernelProfile"}, T) == []
    view, diags = profile.project(reg, zero, reg.handlers["profile.project"].config)
    assert diags == [] and view["counters"][0]["value"] == 0  # zero is preserved, not dropped
    assert check(False, {"ref": "Boolean"}, T) == [] and check(0, {"ref": "Boolean"}, T)[0]["code"] == "type_mismatch"
    null = copy.deepcopy(good)
    null["latencyUs"] = None
    absent = copy.deepcopy(good)
    absent.pop("latencyUs")
    dup = copy.deepcopy(good)
    dup["counters"].append(dict(dup["counters"][0]))
    codes = [[d["code"] for d in check(v, {"ref": "KernelProfile"}, T)] for v in (null, absent, dup)]
    assert codes == [["null_not_allowed"], ["missing_required"], ["duplicate_key"]]


@pytest.mark.parametrize("change, code", [
    (lambda p: p["counters"].append(dict(p["counters"][0])), "duplicate_key"),
    (lambda p: p["counters"][0].update(unit="MB/s"), "not_allowed_value"),
    (lambda p: p["counters"][0].update(value=float("nan")), "nonfinite"),
    (lambda p: p["counters"][1].update(value=120), "out_of_range"),
    (lambda p: p["counters"][0].update(value=-1), "out_of_range"),
    (lambda p: p.update(surprise=1), "unknown_field"),
    (lambda p: p["counters"].pop(0), "missing_selected_id"),
])
async def test_the_projection_rejects_before_any_model_call(db, change, code):
    eng = Engine(db)
    inputs = profile.inputs_for("profile-initial")
    change(inputs["profile"])
    try:
        rid = profile.start_fixture(eng, "profile-initial", profile.definition_for(revision="A"), inputs=inputs)
    except DefinitionError as exc:  # a run input that is not of its type does not start
        assert code in [p.get("code") for p in exc.problems]
        return
    await eng.drive(rid)
    assert eng.load(rid).status == "failed"
    assert code in [d["code"] for d in output(db, rid)["diagnostics"]]
    assert model_calls(db, rid) == 0 and invocations(db, rid) == []


def test_extra_counter_rows_are_valid():
    reg = default_releases()["profile-demo@1"]
    p = profile.inputs_for("profile-expanded")["profile"]
    view, diags = profile.project(reg, p, reg.handlers["profile.project"].config)
    assert diags == [] and [c["id"] for c in view["counters"]] == ["bandwidth"]


def test_dat08_restricted_fields_cannot_be_selected():
    reg = default_releases()["profile-demo@1"]
    regs = _regs()
    # a raw map: the full record (with the reviewer-only trace) wired straight to the Analyst
    d = profile.definition_for(revision="A")
    d["nodes"]["analyze"]["in"]["profile"] = "source"
    assert ("nodes.analyze.in.profile", "restricted_transfer") in [(e["path"], e.get("code")) for e in validate(d, regs).errors]
    # an alias: a selection that names the restricted field
    p = profile.inputs_for("profile-initial")["profile"]
    cfg = dict(reg.handlers["profile.project"].config, include=["latencyUs", "counters", "trace"])
    view, diags = profile.project(reg, p, cfg)
    assert view is None and diags[0]["code"] == "not_projectable" and diags[0]["path"] == "trace"
    # a child return: a call must name an exact child revision (the restricted child return itself is refused at its
    # consumer: test_workflows_composition.py, DAT-08)
    d = profile.definition_for(revision="A")
    d["nodes"]["child"] = {"kind": "workflowAgent", "workflow": "x", "in": {"profile": "source"}, "out": {}, "next": {}}
    assert ("nodes.child.workflow", "bad_reference") in [(e["path"], e.get("code")) for e in validate(d, regs).errors]
    assert grammar.is_native(d)


def test_dat07_a_folded_collection_stays_one_value_and_one_port():
    reg = default_releases()["profile-demo@1"]
    p = profile.inputs_for("profile-initial")["profile"]
    p["counters"] = [{"id": f"c{i:03}", "value": i, "unit": "GB/s"} for i in range(100)]
    assert check(p, {"ref": "KernelProfile"}, reg.types) == []
    view, diags = profile.project(reg, p, dict(reg.handlers["profile.project"].config, requiredIds=["c042"]))
    assert diags == [] and view["counters"] == [{"id": "c042", "value": 42, "unit": "GB/s"}]
    d = profile.definition_for(revision="A")
    assert list(d["nodes"]["project"]["in"]) == ["source"]  # no port per row


# =========================================================================== the Data editor through the API
async def test_profile_demo_through_the_api(running_app, settings):
    """Install A, run it, change the mapping in the editor (preview, Commit binding → revision 2 = workflow B), run B,
    repeat A and compare (DAT-01, DAT-02, DAT-04, DAT-05, DAT-07, OBS-02, RUN-01); revisions survive a restart."""
    h = await running_app()
    api = h.api
    r = await api.post(f"/api/v1/workflows/templates/{profile.WORKFLOW}")
    assert r.status_code == 201, r.text
    assert r.json()["definition"] == profile.definition_for(revision="A")
    wf = f"/api/v1/workflows/{profile.WORKFLOW}"

    # A + initial
    run_a = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    assert run_a["status"] == "completed", run_a
    got = (await api.get(f"/api/v1/workflows/runs/{run_a['id']}")).json()
    assert got["inputs"]["profile"]["trace"] == {"restricted": "reviewer"}  # the author does not see the trace
    assert json.loads(json.dumps(got["invocations"][0]["input"])) == profile.expected("A")["agentInput"]
    rev = (await api.get(f"/api/v1/workflows/runs/{run_a['id']}?as=reviewer")).json()
    assert rev["inputs"]["profile"]["trace"]["sha256"] == hashlib.sha256(b"test-trace-7").hexdigest()
    art = f"/api/v1/workflows/runs/{run_a['id']}/artifact?ref=fixture/trace-7&version=1"
    assert (await api.get(art)).status_code == 403
    a = (await api.get(art + "&as=reviewer")).json()
    assert a["text"] == "test-trace-7" and a["sha256"] == hashlib.sha256(b"test-trace-7").hexdigest()
    assert (await api.get(f"/api/v1/workflows/runs/{run_a['id']}/artifact?ref=fixture/trace-8&version=1&as=reviewer")).status_code == 404

    # DAT-01: the example grows by a row (a value change: a new version; no type or graph revision)
    v1 = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
    assert v1["version"] == 1 and v1["value"]["trace"] == {"restricted": "reviewer"}
    grown = copy.deepcopy(v1["value"])
    grown["counters"].append({"id": "l2_hit", "value": 87, "unit": "%"})
    v2 = (await api.post(f"{wf}/values", json={"name": "profile", "value": grown, "base": v1["id"]})).json()
    assert v2["version"] == 2 and v2["sha256"] != v1["sha256"]
    full = (await api.get(f"{wf}/values?as=reviewer")).json()["values"]
    assert full[1]["value"]["trace"]["ref"] == "fixture/trace-7"  # the author's edit kept the trace it cannot see
    assert len((await api.get(wf)).json()["revisions"]) == 1
    run_a2 = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial", "values": {"profile": v2["id"]}})).json()
    data_a2 = (await api.get(f"/api/v1/workflows/runs/{run_a2['id']}/data")).json()
    src = next(v for v in data_a2["versions"] if v["data"] == "source")
    assert src["valueRef"] == v2["id"] and src["origin"] == "example"
    assert data_a2["invocations"][0]["input"] == profile.expected("A")["agentInput"]

    # Mapping: the editor's preview is the dispatch projection
    m = (await api.get(f"{wf}/mapping")).json()
    by = {c["consumer"]: c for c in m["consumers"]}
    assert set(by) == {"project.source", "analyze.profile", "analyze.goalUs", "finish.analysis"}
    assert by["project.source"]["projection"] is None  # bound directly: nothing to select
    c = by["analyze.profile"]
    assert c["projection"] == "project" and c["requiredIds"] == ["bandwidth"]
    assert (c["collection"], c["key"]) == ("counters", "id")
    assert c["candidates"] == ["bandwidth", "occupancy", "l2_hit"]  # the committed selection, then every row id seen
    assert {f["id"]: f["visibility"] for f in c["fields"]}["trace"] == "reviewer"
    pv = (await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"],
                                                 "valueId": v2["id"]})).json()
    assert pv["ok"] and pv["value"] == profile.expected("B")["agentInput"]["profile"] and pv["itemCount"] == 2
    bad = (await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"],
                                                  "valueId": v1["id"]})).json()
    assert not bad["ok"] and bad["diagnostics"][0]["code"] == "missing_selected_id"
    leak = (await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "include": ["latencyUs", "trace"],
                                                   "valueId": v2["id"]})).json()
    assert not leak["ok"] and leak["value"] is None and "test-trace" not in json.dumps(leak)
    nope = await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["l2_hit"]})
    assert nope.status_code == 400 and nope.json()["error"]["code"] == "NO_RELEASE"

    # Commit binding → revision 2, which is the supplied workflow B
    cb = await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"]})
    assert cb.status_code == 201 and cb.json()["created"], cb.text
    assert cb.json()["definition"] == profile.definition_for(revision="B")
    assert cb.json()["binding"]["to"]["release"] == "profile-demo@2"
    # the same selection again changes nothing; a selection edited on the old revision is stale
    same = await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"], "revision": 2})
    assert same.status_code == 200 and not same.json()["created"] and same.json()["definition"]["revision"] == 2
    stale = await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth"], "revision": 1})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_REVISION"
    assert [x["revision"] for x in (await api.get(wf)).json()["revisions"]] == [1, 2]

    run_b = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-reordered"})).json()
    assert run_b["status"] == "completed" and run_b["revision"] == 2
    d_b = (await api.get(f"/api/v1/workflows/runs/{run_b['id']}/data")).json()
    assert d_b["invocations"][0]["input"] == profile.expected("B")["agentInput"]  # DAT-02: row order does not matter
    run_b_bad = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    assert run_b_bad["status"] == "failed" and run_b_bad["errorCode"] == "invalid_input"
    # repeat A after saving B: revision 1 keeps its pin and projection
    run_a3 = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded", "revision": 1})).json()
    d3 = (await api.get(f"/api/v1/workflows/runs/{run_a3['id']}/data")).json()
    assert d3["identity"]["registry"] == "profile-demo@1" and d3["bindings"]["analyze.profile"]["projection"]["requiredIds"] == ["bandwidth"]
    assert d3["invocations"][0]["input"] == profile.expected("A")["agentInput"]

    # OBS-02: the inspector names the changed projection and the first differing value
    cmp = (await api.get(f"/api/v1/workflows/runs/{run_a3['id']}/compare/{run_b['id']}")).json()
    assert {p["pin"] for p in cmp["pins"]} == {"revision", "registry", "registryDigest"}
    bnd = next(b for b in cmp["bindings"] if b["consumer"] == "analyze.profile")
    assert bnd["changes"] == [{"path": "projection.requiredIds", "change": "changed", "a": ["bandwidth"], "b": ["bandwidth", "l2_hit"]}]
    assert cmp["firstDifference"]["data"] == "visible"
    assert cmp["firstDifference"]["path"] == "counters[id=l2_hit]" and cmp["firstDifference"]["change"] == "added"
    assert next(x for x in cmp["data"] if x["data"] == "source")["changes"][0]["change"] == "order"
    hist = (await api.get(f"/api/v1/workflows/runs/{run_a['id']}/data")).json()
    vis = next(v for v in hist["versions"] if v["data"] == "visible")
    assert [c["id"] for c in vis["value"]["counters"]] == ["bandwidth"]  # historical A still omits L2
    assert vis["consumers"][0]["node"] == "analyze" and vis["producer"]["node"] == "project"

    # DAT-04: a map, a Markdown document and a trace reference edited in the example survive; the Analyst gets none
    ex = copy.deepcopy(full[1]["value"])
    ex["extra"] = {"shape": "2048 x 4096", "note": "rerun"}
    ex["analysis"] = {"mediaType": "text/markdown", "text": "# Look\n\n<script>alert(1)</script> `rm -rf /`"}
    ex["trace"] = {"ref": "fixture/trace-8", "version": 1}
    v3 = (await api.post(f"{wf}/values?as=reviewer", json={"name": "profile", "value": ex, "base": v2["id"]})).json()
    assert v3["value"]["trace"]["sha256"] == hashlib.sha256(b"test-trace-8").hexdigest()
    # an author cannot set the reviewer-only trace: not to another reference, and not to the very one it has (the
    # answer does not depend on the hidden value)
    for ref in ("fixture/trace-7", "fixture/trace-8"):
        denied = await api.post(f"{wf}/values", json={"name": "profile", "base": v3["id"],
                                                       "value": dict(ex, trace={"ref": ref, "version": 1})})
        assert denied.status_code == 403 and denied.json()["error"]["code"] == "ACCESS_DENIED", ref
    # …and an edit that leaves the field out keeps it
    kept = {k: v for k, v in ex.items() if k != "trace"}
    v4 = (await api.post(f"{wf}/values", json={"name": "profile", "base": v3["id"], "value": kept})).json()
    assert v4["value"]["trace"] == {"restricted": "reviewer"}
    assert (await api.get(f"{wf}/values?as=reviewer")).json()["values"][3]["value"]["trace"]["ref"] == "fixture/trace-8"
    bad_ref = await api.post(f"{wf}/values?as=reviewer", json={"name": "profile", "value": dict(ex, trace={"ref": "x", "version": 1})})
    assert bad_ref.status_code == 400 and bad_ref.json()["error"]["code"] == "INVALID_VALUE"

    h2 = await running_app(settings)  # restart: revisions, values and runs persist
    api2 = h2.api
    revs = (await api2.get(wf)).json()["revisions"]
    assert [x["revision"] for x in revs] == [1, 2]
    reopened = (await api2.get(f"{wf}/values?as=reviewer")).json()["values"][2]["value"]
    assert reopened["extra"] == ex["extra"] and reopened["analysis"] == ex["analysis"] and reopened["trace"]["ref"] == "fixture/trace-8"
    pv3 = (await api2.post(f"{wf}/preview", json={"consumer": "analyze.profile", "valueId": v3["id"]})).json()
    assert set(pv3["value"]) == {"latencyUs", "counters"} and "<script>" not in json.dumps(pv3)
    run_c = (await api2.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded", "values": {"profile": v3["id"]}})).json()
    dc = (await api2.get(f"/api/v1/workflows/runs/{run_c['id']}/data")).json()
    inp = json.dumps(dc["invocations"][0]["input"])
    assert "2048" not in inp and "<script>" not in inp and "trace" not in inp and "rerun" not in inp
    tr = (await api2.get(f"/api/v1/workflows/runs/{run_c['id']}/traces")).json()["traces"][0]
    assert "<script>" not in json.dumps(tr["requests"]) and "2048 x 4096" not in json.dumps(tr["requests"]) and "fixture/trace-8" not in json.dumps(tr["requests"])

    # DAT-05: a simulation copy of an observed value: its own origin and identity, the original untouched
    src_c = next(v for v in dc["versions"] if v["data"] == "source")
    sim_val = copy.deepcopy(src_c["value"])
    sim_val["latencyUs"] = 80
    sim = (await api2.post(f"{wf}/values", json={"name": "profile", "origin": "simulation", "value": sim_val,
                                                  "sourceRun": run_c["id"], "sourceData": src_c["id"]})).json()
    assert sim["origin"] == "simulation" and not sim["liveEligible"] and sim["sourceData"] == src_c["id"]
    assert sim["id"] != v3["id"] and sim["sha256"] != src_c["sha256"]
    run_s = (await api2.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded", "values": {"profile": sim["id"]}})).json()
    ds = (await api2.get(f"/api/v1/workflows/runs/{run_s['id']}/data?as=reviewer")).json()
    s_src = next(v for v in ds["versions"] if v["data"] == "source")
    assert s_src["origin"] == "simulation" and s_src["valueRef"] == sim["id"] and s_src["value"]["trace"]["ref"] == "fixture/trace-8"
    assert ds["invocations"][0]["input"]["profile"]["latencyUs"] == 80
    again = (await api2.get(f"/api/v1/workflows/runs/{run_c['id']}/data")).json()
    assert next(v for v in again["versions"] if v["data"] == "source")["sha256"] == src_c["sha256"]
    live = await api2.post(f"{wf}/runs", json={"mode": "live", "values": {"profile": sim["id"]}})
    assert live.status_code == 400 and live.json()["error"]["code"] == "SIMULATION_NOT_LIVE"
    corr = await api2.post(f"{wf}/values", json={"name": "profile", "origin": "correction", "value": sim_val,
                                                  "sourceRun": run_c["id"], "sourceData": src_c["id"]})
    assert corr.status_code == 400 and corr.json()["error"]["code"] == "NO_REASON"

    # DAT-07: pinning a row of the folded collection changes the layout only
    lay = await api2.put(f"{wf}/layout", json={"layout": {"nodes": {}, "data": {"source": {"folded": True, "pinned": ["l2_hit"]}}}})
    assert lay.status_code == 200
    got = (await api2.get(wf)).json()
    assert got["layout"]["data"]["source"]["pinned"] == ["l2_hit"] and [x["revision"] for x in got["revisions"]] == [1, 2]
    exp = (await api2.get(f"{wf}/export")).json()
    assert exp["project"]["layout.json"]["data"]["source"]["pinned"] == ["l2_hit"]


async def test_dat03_schema_draft_compatibility(running_app):
    h = await running_app()
    api = h.api
    await api.post(f"/api/v1/workflows/templates/{profile.WORKFLOW}")
    wf = f"/api/v1/workflows/{profile.WORKFLOW}"
    reg = default_releases()["profile-demo@1"]
    kp = copy.deepcopy(reg.types["KernelProfile"])
    added = copy.deepcopy(kp)
    added["fields"].append({"id": "notes", "type": {"kind": "scalar", "base": "string"}, "required": False,
                            "nullable": False, "visibility": "public"})
    r = (await api.post(f"{wf}/types/preview", json={"type": "KernelProfile", "draft": added})).json()
    assert r["compatible"] and r["affected"] == [] and "pinned to profile-demo@1" in r["adoption"]
    unit = copy.deepcopy(added)
    unit["fields"][0]["type"]["unit"] = "ms"
    r = (await api.post(f"{wf}/types/preview", json={"type": "KernelProfile", "draft": unit})).json()
    assert not r["compatible"] and r["adoption"].startswith("blocked")
    assert [c["change"] for c in r["changes"] if not c["compatible"]] == ["unit"]
    assert {"nodes.project.in.source", "nodes.analyze.in.profile", "nodes.project.out.view"} <= {a["path"] for a in r["affected"]}
    # the saved definition and its release are unchanged
    assert (await api.get(wf)).json()["definition"]["registry"] == "profile-demo@1"


def test_service_diff_matches_rows_by_key():
    reg = default_releases()["profile-demo@1"]
    a = profile.inputs_for("profile-expanded")["profile"]
    b = profile.inputs_for("profile-reordered")["profile"]
    assert service.diff(a, b, {"ref": "KernelProfile"}, reg.types) == [
        {"path": "counters", "change": "order", "a": ["bandwidth", "occupancy", "l2_hit"], "b": ["l2_hit", "occupancy", "bandwidth"]}]


async def test_native_requests_are_refused_with_their_own_codes(running_app):
    """Every refusal of the Data editor's API names its reason, and none of them stores anything."""
    h = await running_app()
    api = h.api
    W = "/api/v1/workflows"
    await api.post(f"{W}/templates/{profile.WORKFLOW}")
    await api.post(f"{W}/templates/latency-canvas")
    await api.post(f"{W}/templates/wiki-evidence-review")  # a schema-2 workflow
    wf = f"{W}/{profile.WORKFLOW}"

    async def code(r) -> tuple[int, str]:
        return r.status_code, r.json()["error"]["code"]

    run = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    other = (await api.post(f"{W}/latency-canvas/runs?wait=true", json={})).json()
    legacy = (await api.post(f"{W}/wiki-evidence-review/runs?wait=true", json={"mode": "fixture", "fixture": "wiki4"})).json()
    rid, base = run["id"], f"{W}/runs/{run['id']}"
    # the observer principal
    for url in (base, f"{base}/data", f"{base}/replay", f"{base}/traces", f"{base}/artifact?ref=fixture/trace-7&version=1",
                f"{base}/compare/{rid}", f"{wf}/values"):
        r = await api.get(url + ("&" if "?" in url else "?") + "as=root")
        assert await code(r) == (400, "BAD_VIEWER"), url
    assert await code(await api.post(f"{wf}/preview?as=root", json={"consumer": "analyze.profile"})) == (400, "BAD_VIEWER")
    # schema 2 has only the author's reduced run and trace views: no data versions, mapping or stored values
    lbase = f"{W}/runs/{legacy['id']}"
    assert (await api.get(f"{lbase}/traces?as=author")).json()["viewer"] == "author"
    assert await code(await api.get(f"{lbase}/traces?as=root")) == (400, "BAD_VIEWER")
    assert (await api.get(f"{lbase}/traces")).status_code == 200
    for url in (f"{lbase}/data", f"{lbase}/replay", f"{base}/compare/{legacy['id']}", f"{W}/wiki-evidence-review/mapping",
                f"{W}/wiki-evidence-review/values"):
        assert await code(await api.get(url)) == (400, "NOT_NATIVE"), url
    assert await code(await api.post(f"{W}/wiki-evidence-review/runs", json={"values": {"x": "y"}})) == (400, "NOT_NATIVE")
    for url in (f"{W}/runs/nope/data", f"{base}/compare/nope", f"{W}/runs/nope/compare/{rid}", f"{W}/runs/nope/traces"):
        assert await code(await api.get(url)) == (404, "NO_RUN"), url
    # mapping and preview
    assert await code(await api.post(f"{wf}/preview", json={"consumer": "finish.analysis"})) == (400, "NO_PROJECTION")
    assert await code(await api.post(f"{wf}/bindings", json={"consumer": "finish.analysis", "requiredIds": ["x"]})) == (400, "NO_PROJECTION")
    assert await code(await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "valueId": "nope"})) == (404, "NO_VALUE")
    # stored values
    v = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
    goal = (await api.post(f"{W}/latency-canvas/values", json={"name": "goalUs", "value": 70})).json()
    assert goal["version"] == 1 and goal["value"] == 70
    assert await code(await api.post(f"{wf}/preview", json={"consumer": "analyze.profile", "valueId": goal["id"]})) == (400, "BAD_VALUE")
    data = (await api.get(f"{base}/data")).json()["versions"]
    src = next(x for x in data if x["data"] == "source")
    foreign = next(x for x in (await api.get(f"{W}/runs/{other['id']}/data")).json()["versions"] if x["data"] == "goal")
    val = v["value"]
    for body, want in (
            ({"name": "nope", "value": val}, (400, "UNKNOWN_INPUT")),
            ({"name": "nope", "fixture": "profile-initial"}, (400, "UNKNOWN_INPUT")),
            ({"name": "profile", "fixture": "latency-default"}, (400, "NO_FIXTURE")),
            ({"name": "profile", "value": val, "base": goal["id"]}, (400, "BAD_BASE")),
            ({"name": "profile", "value": val, "base": "nope"}, (404, "NO_VALUE")),
            ({"name": "profile", "value": val, "origin": "simulation"}, (400, "NO_SOURCE")),
            ({"name": "profile", "value": val, "origin": "correction", "reason": "typo"}, (400, "NO_SOURCE")),
            ({"name": "profile", "value": val, "origin": "simulation", "sourceData": foreign["id"]}, (400, "BAD_SOURCE")),
            ({"name": "profile", "value": val, "origin": "simulation", "sourceData": "nope"}, (400, "BAD_SOURCE")),
            ({"name": "profile", "value": val, "origin": "simulation", "sourceRun": other["id"], "sourceData": src["id"]}, (400, "BAD_SOURCE")),
            ({"name": "profile", "value": dict(val, latencyUs=None), "base": v["id"]}, (400, "INVALID_VALUE"))):
        assert await code(await api.post(f"{wf}/values", json=body)) == want, body
    assert (await api.post(f"{wf}/values", json={"name": "profile", "value": val, "origin": "bogus"})).status_code == 400
    # a simulation copy stays a simulation: it is never promoted to an input, an example or a correction
    sim = (await api.post(f"{wf}/values", json={"name": "profile", "origin": "simulation", "value": dict(val, latencyUs=80),
                                                "sourceData": src["id"]})).json()
    assert sim["origin"] == "simulation" and sim["sourceRun"] == rid
    for origin in ("input", "example", "correction"):
        r = await api.post(f"{wf}/values", json={"name": "profile", "origin": origin, "value": val, "base": sim["id"], "reason": "x"})
        assert await code(r) == (400, "SIMULATION_SOURCE"), origin
    # DAT-05, the positive correction: a reason, its own identity, the observed version untouched
    fixed = (await api.post(f"{wf}/values", json={"name": "profile", "origin": "correction", "reason": "the probe was miscalibrated",
                                                  "value": dict(val, latencyUs=81), "sourceData": src["id"]}))
    assert fixed.status_code == 201, fixed.text
    fx_ = fixed.json()
    assert (fx_["origin"], fx_["reason"], fx_["sourceData"], fx_["sourceRun"]) == ("correction", "the probe was miscalibrated", src["id"], rid)
    assert fx_["id"] not in (v["id"], sim["id"]) and fx_["sha256"] != src["sha256"] and fx_["liveEligible"]
    assert next(x for x in (await api.get(f"{base}/data")).json()["versions"] if x["data"] == "source")["sha256"] == src["sha256"]
    listed = (await api.get(f"{wf}/values")).json()["values"]
    assert [(x["version"], x["origin"]) for x in listed] == [(1, "example"), (2, "simulation"), (3, "correction")]
    # runs
    for body, want in (({"mode": "live"}, (400, "FIXTURE_ONLY")), ({"fixture": "nope"}, (400, "NO_FIXTURE")),
                       ({"fixture": "latency-default"}, (400, "WRONG_FIXTURE")),
                       ({"fixture": "release:canvas-fixture@1"}, (400, "WRONG_FIXTURE")),
                       ({"values": {"profile": "nope"}}, (404, "NO_VALUE")), ({"values": {"profile": goal["id"]}}, (400, "BAD_VALUE")),
                       ({"mode": "live", "values": {"profile": sim["id"]}}, (400, "SIMULATION_NOT_LIVE"))):
        assert await code(await api.post(f"{wf}/runs?wait=true", json=body)) == want, body
    assert len((await api.get(f"{W}/runs/list?workflow={profile.WORKFLOW}")).json()["runs"]) == 1
    # schema drafts
    assert await code(await api.post(f"{wf}/types/preview", json={"type": "Nope", "draft": {"kind": "record", "fields": []}})) == (400, "UNKNOWN_TYPE")
    assert await code(await api.post(f"{wf}/types/preview", json={"type": "KernelProfile", "draft": {"kind": "scalar"}})) == (400, "NOT_RECORD")
    assert await code(await api.post(f"{wf}/types/preview", json={"type": "KernelProfile", "draft": {"kind": "record", "fields": 1}})) == (400, "INVALID_DRAFT")


async def test_restricted_values_are_reduced_for_the_author_in_every_view(running_app):
    """The reviewer-only trace reference: absent from the author's run, data, replay, traces, compare, stored values and
    the fixture catalogue; present for the reviewer."""
    h = await running_app()
    api = h.api
    W = "/api/v1/workflows"
    await api.post(f"{W}/templates/{profile.WORKFLOW}")
    wf = f"{W}/{profile.WORKFLOW}"
    a = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    b = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-expanded"})).json()
    await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})
    secret = (hashlib.sha256(b"test-trace-7").hexdigest(), "fixture/trace-7")
    base = f"{W}/runs/{a['id']}"
    urls = [W, base, f"{base}/data", f"{base}/replay", f"{base}/traces", f"{base}/compare/{b['id']}", f"{wf}/values",
            f"{W}/registry?release=profile-demo@1", f"{W}/registry", wf, f"{wf}/export", f"{wf}/mapping"]
    for url in urls:
        r = await api.get(url)
        assert r.status_code == 200, url
        assert not [x for x in secret if x in r.text], url
    for url in (f"{base}/data", f"{base}/replay", f"{wf}/values", base):
        r = await api.get(url + "?as=reviewer")
        assert r.status_code == 200 and all(x in r.text for x in secret), url
    # the stored row keeps the whole value: reduction happens on the way out, per viewer
    data = (await api.get(f"{base}/data")).json()
    src = next(v for v in data["versions"] if v["data"] == "source")
    assert src["value"]["trace"] == {"restricted": "reviewer"} and src["value"]["latencyUs"] == 76
    with h.ctx.db.read() as s:
        from backend.app.models import WfData
        stored = s.get(WfData, src["id"])
        assert json.loads(stored.value_json)["trace"]["ref"] == "fixture/trace-7" and stored.sha256 != src["sha256"]
    assert next(v for v in (await api.get(f"{base}/data?as=reviewer")).json()["versions"] if v["data"] == "source")["sha256"] == stored.sha256


def test_commit_binding_binds_only_a_release_that_differs_in_that_selection(db):
    """The reviewed release a selection is bound to equals the current one in everything but that projection's
    requiredIds: one that also changed something else is not the same reviewed mapping."""
    eng = Engine(db)
    d = profile.definition_for(revision="A")
    nd, change = service.commit_binding(eng, d, "analyze.profile", ["bandwidth", "l2_hit"])
    assert nd["registry"] == "profile-demo@2" and change["to"]["requiredIds"] == ["bandwidth", "l2_hit"]
    assert service.commit_binding(eng, d, "analyze.profile", ["bandwidth"])[1]["unchanged"]
    other = profile.build_release("profile-demo@2")
    other.handlers["profile.project"].config["itemFields"] = ["id", "value"]  # the same selection, another projection
    eng.releases = dict(eng.releases, **{"profile-demo@2": other})
    with pytest.raises(service.ServiceError) as e:
        service.commit_binding(eng, d, "analyze.profile", ["bandwidth", "l2_hit"])
    assert e.value.code == "NO_RELEASE" and e.value.problems[0]["path"] == "bindings.analyze.profile"
