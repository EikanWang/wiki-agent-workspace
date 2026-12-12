"""The editor-facing contracts of revision 4 through the HTTP API: ENG-01 (one executor runs both shipped templates;
export and re-import keep routes, role bindings and outcomes), ENG-02 (invalid definitions are rejected before a run,
naming the field or edge), CFG-01 (an explicit input map without the optional Writer style guide; layout, binding and
pinned release survive export, re-import and a restart; missing inputs and unauthorized roles are refused before
dispatch), the portable project format and the shipped JSON Schemas
(Agent_Workflow_Implementation_Requirements_v4.md §§2.1-2.3, 8.3, 8.4)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfRun
from backend.app.workflows import fixtures4 as fx4
from backend.app.workflows import schema
from backend.app.workflows.definition import iter_nodes, validate
from backend.app.workflows.engine import DefinitionError, Engine
from backend.app.workflows.fixtures import TEMPLATES_DIR, template
from backend.app.workflows.registry import CURRENT_RELEASE, default_releases

TEMPLATES = ("wiki-evidence-review", "kernel-performance-optimization")


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def bindings(d: dict) -> dict:
    """What a round trip must preserve: every node's handler, role and Skill binding, outcomes and routes."""
    out = {}
    for key, _, n in iter_nodes(d):
        out[key] = {k: n.get(k) for k in ("kind", "handler", "role", "skill", "next", "inputs", "outputs", "config",
                                          "entry", "maxIterations", "carry")}
    return out


def first_fixture(wf: str) -> str:
    return next(k for k, v in fx4.FIXTURES.items() if v["workflow"] == wf)


# =========================================================================== ENG-01
async def test_eng01_import_run_export_reimport_both_templates(running_app):
    h = await running_app()
    api = h.api
    eng = h.ctx.extra["workflows"]
    for t in TEMPLATES:
        text = (TEMPLATES_DIR / f"{t}.json").read_text("utf-8")
        r = await api.post("/api/v1/workflows/import", json={"text": text})
        assert r.status_code == 201, r.text
        tpl = json.loads(text)
        assert r.json()["definition"] == tpl  # schema 2 stored as imported
        run = (await api.post(f"/api/v1/workflows/{t}/runs?wait=true", json={"mode": "fixture"})).json()
        assert run["synthetic"] and "synthetic" in run["label"] and run["release"] == CURRENT_RELEASE
        assert run["fixture"] == first_fixture(t)
        assert [run["status"], run["exitReason"]] == fx4.FIXTURES[run["fixture"]]["expected"]
        exp = (await api.get(f"/api/v1/workflows/{t}/export")).json()
        proj = exp["project"]
        assert set(proj) == {"workflow.json", "layout.json"} and proj["workflow.json"] == tpl
        assert proj["layout.json"]["workflow"] == t and proj["layout.json"]["revision"] == tpl["revision"]
        again = (await api.post("/api/v1/workflows/import", json={"bundle": proj})).json()
        assert again["created"] is False and again["definition"] == tpl
        copy = json.loads(json.dumps(proj))
        copy["workflow.json"]["id"] = t + "-copy"
        c = (await api.post("/api/v1/workflows/import", json={"bundle": copy})).json()
        assert c["created"] and bindings(c["definition"]) == bindings(tpl)
        run2 = (await api.post(f"/api/v1/workflows/{t}-copy/runs?wait=true",
                               json={"mode": "fixture", "fixture": first_fixture(t)})).status_code
        assert run2 == 400  # a fixture is bound to its workflow id
    assert h.ctx.extra["workflows"] is eng  # one executor ran both
    runs = (await api.get("/api/v1/workflows/runs/list")).json()["runs"]
    assert {r["workflow"] for r in runs} == set(TEMPLATES)
    for r in runs:
        detail = (await api.get(f"/api/v1/workflows/runs/{r['id']}")).json()
        pin = detail["resolved"]
        assert pin["_release"]["release"] == CURRENT_RELEASE
        assert pin["_release"]["digest"] == default_releases()[CURRENT_RELEASE].digest
        for path, n in pin["_nodes"].items():
            if n.get("role"):
                assert n["skill"] and n["skill_sha256"]
        assert "requests" not in json.dumps(detail["invocations"])  # raw traces are not in the routine view


# =========================================================================== ENG-02
def _broken(kind: str) -> dict:
    d = template("wiki-evidence-review")
    loop = d["nodes"]["review_loop"]["nodes"]
    if kind == "rename_outcome":
        loop["source_gate"]["next"]["usable_now"] = loop["source_gate"]["next"].pop("usable")
    elif kind == "remove_exit":
        del d["nodes"]["review_loop"]["next"]["unresolved_evidence"]
    elif kind == "unknown_node":
        loop["write"]["next"]["done"] = {"node": "proofread"}
    elif kind == "cycle":
        loop["final_review"]["next"]["done"] = {"node": "write"}
    return d


@pytest.mark.parametrize("kind,path,edge", [
    ("rename_outcome", "nodes.review_loop.nodes.source_gate.next.usable_now",
     {"from": "review_loop.source_gate", "outcome": "usable_now"}),
    ("rename_outcome", "nodes.review_loop.nodes.source_gate.next.usable",
     {"from": "review_loop.source_gate", "outcome": "usable"}),
    ("remove_exit", None, {"exit": "unresolved_evidence"}),
    ("unknown_node", "nodes.review_loop.nodes.write.next.done",
     {"from": "review_loop.write", "outcome": "done", "to": "proofread"}),
    ("cycle", "nodes.review_loop.nodes.write", {"from": "review_loop.write", "to": "final_review"}),
])
async def test_eng02_invalid_definitions_are_rejected_before_a_run(db, running_app, kind, path, edge):
    d = _broken(kind)
    eng = Engine(db)
    name = first_fixture("wiki-evidence-review")
    with pytest.raises(DefinitionError) as exc:
        eng.start(d, fx4.inputs_for(name), mode="fixture", adapters=fx4.adapters_for(name, fx4.make_world(name)))
    probs = exc.value.problems

    def hit(p: dict) -> bool:
        return (path is None or p["path"] == path) and all(p.get("edge", {}).get(k) == v for k, v in edge.items())
    assert any(hit(p) for p in probs), probs
    with db.read() as s:
        assert s.scalar(select(WfRun)) is None
    api = (await running_app()).api
    v = (await api.post("/api/v1/workflows/validate", json={"definition": d})).json()
    assert not v["valid"] and any(hit(p) for p in v["errors"])
    r = await api.post("/api/v1/workflows/import", json={"bundle": d})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_DEFINITION"


# =========================================================================== CFG-01
def _writer_ports() -> tuple[str, dict, list[str]]:
    reg = default_releases()[CURRENT_RELEASE]
    d = template("wiki-evidence-review")
    node = d["nodes"]["review_loop"]["nodes"]["write"]
    h = reg.handlers[node["handler"]]
    ports = {p: s for p, s in h.inputs.items() if not s.startswith("view.")}
    return node["handler"], ports, list(h.optional)


async def test_cfg01_bindings_layout_and_release_survive_export_reimport_and_restart(running_app):
    handler, ports, optional = _writer_ports()
    style = [p for p, s in ports.items() if s == "input.styleGuide"]
    assert style and style[0] in optional, (ports, optional)  # the style guide is an optional Writer port
    d = template("wiki-evidence-review")
    write = d["nodes"]["review_loop"]["nodes"]["write"]
    write["inputs"] = {p: s for p, s in ports.items() if p != style[0]}  # explicit map, style guide omitted
    assert validate(d, default_releases()).errors == []
    h = await running_app()
    api = h.api
    r = await api.post("/api/v1/workflows/import", json={"bundle": {"definition": d}})
    assert r.status_code == 201, r.text
    rev = r.json()["definition"]["revision"]
    moved = {"nodes": {"review_loop.write": {"x": 512, "y": 300}, "review_loop": {"x": 10, "y": 20}}}
    assert (await api.put("/api/v1/workflows/wiki-evidence-review/layout", json={"layout": moved})).status_code == 200
    got = (await api.get("/api/v1/workflows/wiki-evidence-review")).json()
    assert got["definition"]["revision"] == rev and got["revisions"][-1]["revision"] == rev  # layout alone: same revision
    proj = (await api.get("/api/v1/workflows/wiki-evidence-review/export")).json()["project"]
    assert proj["layout.json"] == {"workflow": "wiki-evidence-review", "revision": rev, "nodes": {
        "review_loop.write": {"x": 512.0, "y": 300.0}, "review_loop": {"x": 10.0, "y": 20.0}}}
    assert schema.check(proj["layout.json"], "layout") == [] and schema.check(proj["workflow.json"], "workflow-schema-2") == []
    await api.delete("/api/v1/workflows/wiki-evidence-review")
    r = await api.post("/api/v1/workflows/import", json={"text": json.dumps(proj)})
    assert r.status_code == 201, r.text
    await h.stop()
    h2 = await running_app()  # restart: the stored definition, layout and release are what the editor shows
    api2 = h2.api
    got = (await api2.get("/api/v1/workflows/wiki-evidence-review")).json()
    w = got["definition"]["nodes"]["review_loop"]["nodes"]["write"]
    assert w["inputs"] == write["inputs"] and (w["role"], w["skill"]) == (write["role"], write["skill"])
    assert got["definition"]["registry"] == CURRENT_RELEASE and got["layout"]["nodes"]["review_loop.write"] == {"x": 512.0, "y": 300.0}
    run = (await api2.post("/api/v1/workflows/wiki-evidence-review/runs?wait=true", json={"mode": "fixture"})).json()
    detail = (await api2.get(f"/api/v1/workflows/runs/{run['id']}")).json()
    assert detail["resolved"]["_release"]["release"] == CURRENT_RELEASE
    assert detail["resolved"]["_nodes"]["review_loop.write"]["skill"] == write["skill"]
    assert run["status"] not in ("failed",), run

    # a missing required input, or an unauthorized role, is refused before dispatch
    req = next(p for p in ports if p not in optional)
    bad = template("wiki-evidence-review")
    bad["nodes"]["review_loop"]["nodes"]["write"]["inputs"] = {p: s for p, s in ports.items() if p != req}
    r = await api2.post("/api/v1/workflows/validate", json={"definition": bad})
    assert any(e["path"] == f"nodes.review_loop.nodes.write.inputs.{req}" for e in r.json()["errors"]), r.json()
    bad = template("wiki-evidence-review")
    bad["nodes"]["review_loop"]["nodes"]["write"]["role"] = bad["nodes"]["review_loop"]["nodes"]["final_review"]["role"]
    r = await api2.post("/api/v1/workflows/import", json={"bundle": bad})
    assert r.status_code == 400
    assert any(e["path"] == "nodes.review_loop.nodes.write.role" for e in r.json()["error"]["details"]["problems"])
    n_runs = len((await api2.get("/api/v1/workflows/runs/list")).json()["runs"])
    eng = h2.ctx.extra["workflows"]
    name = first_fixture("wiki-evidence-review")
    with pytest.raises(DefinitionError):
        eng.start(bad, fx4.inputs_for(name), mode="fixture", adapters=fx4.adapters_for(name, fx4.make_world(name)))
    assert len((await api2.get("/api/v1/workflows/runs/list")).json()["runs"]) == n_runs


# =========================================================================== formats
def test_shipped_templates_match_the_closed_json_schemas():
    from backend.app.workflows.fixtures import template as tpl
    for t in TEMPLATES:
        assert schema.check(tpl(t), "workflow-schema-2") == []
        assert schema.check(tpl(t, legacy=True), "workflow-schema-1") == []
        assert validate(tpl(t), default_releases()).errors == []
    d = tpl("kernel-performance-optimization")
    d["nodes"]["optimization_loop"]["nodes"]["select"]["colour"] = "red"
    d["nodes"]["optimization_loop"]["maxIterations"] = 0
    paths = {e["path"] for e in schema.check(d, "workflow-schema-2")}
    assert paths == {"nodes.optimization_loop.nodes.select.colour", "nodes.optimization_loop.maxIterations"}


async def test_duplicate_keys_standalone_imports_and_schema_downloads(running_app):
    api = (await running_app()).api
    text = (TEMPLATES_DIR / "kernel-performance-optimization.json").read_text("utf-8")
    dup = text.replace('"maxIterations": 4', '"maxIterations": 4, "maxIterations": 9', 1)
    assert dup != text
    r = await api.post("/api/v1/workflows/import", json={"text": dup})
    assert r.status_code == 400
    assert r.json()["error"]["details"]["problems"][0]["path"] == "nodes.optimization_loop.maxIterations"
    v = (await api.post("/api/v1/workflows/validate", json={"text": dup})).json()
    assert not v["valid"] and "duplicate" in v["errors"][0]["message"]
    r = await api.post("/api/v1/workflows/import", json={"text": text})  # standalone: automatic layout
    assert r.status_code == 201
    got = (await api.get("/api/v1/workflows/kernel-performance-optimization")).json()
    assert got["layout"]["nodes"] == {}
    for name in schema.NAMES:
        s = (await api.get(f"/api/v1/workflows/schemas/{name}")).json()
        assert s["$schema"].endswith("2020-12/schema") and s == schema.load(name)
    reg = (await api.get("/api/v1/workflows/registry")).json()
    assert reg["release"] == CURRENT_RELEASE and {r["release"] for r in reg["releases"]} >= {"reference@1", CURRENT_RELEASE}
    man = (await api.get("/api/v1/workflows/registry/manifest")).json()
    assert man["digest"] == default_releases()[CURRENT_RELEASE].digest and man["manifest"]["release"] == CURRENT_RELEASE
    lst = (await api.get("/api/v1/workflows")).json()
    assert {t["id"] for t in lst["templates"] if not t.get("native")} == set(TEMPLATES)
    assert all(t["registry"] == CURRENT_RELEASE for t in lst["templates"] if not t.get("native"))
    assert {f["release"] for f in lst["fixtures"] if not f.get("native")} == {"reference@1", CURRENT_RELEASE}


async def test_a_legacy_schema1_import_keeps_its_release_and_fixtures(running_app):
    api = (await running_app()).api
    legacy = template("wiki-evidence-review", legacy=True)
    r = (await api.post("/api/v1/workflows/import", json={"bundle": legacy})).json()
    assert r["definition"]["schemaVersion"] == 2 and r["definition"]["registry"] == "reference@1"
    bad = await api.post("/api/v1/workflows/wiki-evidence-review/runs?wait=true",
                         json={"mode": "fixture", "fixture": first_fixture("wiki-evidence-review")})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "WRONG_FIXTURE"
    run = (await api.post("/api/v1/workflows/wiki-evidence-review/runs?wait=true", json={"mode": "fixture"})).json()
    assert run["release"] == "reference@1" and run["fixture"] == "wiki" and run["status"] == "completed"


async def test_poll_delivers_one_state_change_notification_per_provider_state(running_app):
    """The merge poll of a reference@4 run reads the active pair's PR and delivers `pull_request.state_changed` once
    per provider state (a repeated poll of the same state is a duplicate delivery; the wait verifies the PR itself)."""
    h = await running_app()
    api = h.api
    t = "kernel-performance-optimization"
    assert (await api.post("/api/v1/workflows/import", json={"text": (TEMPLATES_DIR / f"{t}.json").read_text("utf-8")})).status_code == 201
    run = (await api.post(f"/api/v1/workflows/{t}/runs?wait=true",
                          json={"mode": "fixture", "fixture": "perf4", "autopilot": False})).json()
    rid = run["id"]
    assert run["status"] == "waiting"
    first = (await api.post(f"/api/v1/workflows/runs/{rid}/poll")).json()
    assert first["merged"] is False and first["pr"]["id"] == "opt-1" and first["duplicate"] is False
    again = (await api.post(f"/api/v1/workflows/runs/{rid}/poll")).json()
    assert again["duplicate"] is True and again["event"] == first["event"] and again["resumed"] == []
    assert (await api.get(f"/api/v1/workflows/runs/{rid}")).json()["status"] == "waiting"
    r = await api.post(f"/api/v1/workflows/runs/{rid}/fixture", json={"action": "merge"})
    assert r.status_code == 200, r.text
    detail = (await api.get(f"/api/v1/workflows/runs/{rid}")).json()
    assert detail["state"]["prHistory"][0]["state"] == "promoted"


async def test_a_layout_for_another_workflow_or_revision_is_not_applied(running_app):
    api = (await running_app()).api
    d = json.loads((TEMPLATES_DIR / "kernel-performance-optimization.json").read_text("utf-8"))
    pos = {"optimization_loop": {"x": 11, "y": 22}}
    cases = {"lay-own": ({"workflow": "lay-own", "revision": 4, "nodes": pos}, pos),
             "lay-untagged": ({"nodes": pos}, pos),
             "lay-other-rev": ({"workflow": "lay-other-rev", "revision": 3, "nodes": pos}, {}),
             "lay-other-wf": ({"workflow": "someone-else", "revision": 4, "nodes": pos}, {})}
    for wf, (layout, want) in cases.items():
        r = await api.post("/api/v1/workflows/import", json={"bundle": {"workflow.json": d | {"id": wf}, "layout.json": layout}})
        assert r.status_code == 201, r.text
        got = (await api.get(f"/api/v1/workflows/{wf}")).json()["layout"]
        assert got["nodes"] == want, wf
        assert got.get("revision") == 4 and got.get("workflow") == wf
