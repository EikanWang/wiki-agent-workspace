"""Open bound Skill (requirements V7, modules/03-Skills.md §4–5): the six legacy bindings, the native positive
(`skill-editor-probe`) and negative (`latency-canvas`) cases, and the fork into a separate draft."""

from __future__ import annotations

import hashlib


from backend.app.workflows.native import canvas

BOUND = "/api/v1/skill-packages/bound"
# modules/03-Skills.md §4.2: node path → handler, role, Skill revision, outcome, next node
LEGACY = {
    ("wiki-evidence-review", "review_loop/research"): ("wiki.research", "wiki.research", "wiki.research@1", "done", "source_review"),
    ("wiki-evidence-review", "review_loop/source_review"): ("wiki.source_review", "wiki.source_review", "wiki.source_review@2", "done", "source_gate"),
    ("wiki-evidence-review", "review_loop/write"): ("wiki.write", "wiki.write", "wiki.write@2", "done", "final_review"),
    ("wiki-evidence-review", "review_loop/final_review"): ("wiki.final_review", "wiki.final_review", "wiki.final_review@2", "done", "review_gate"),
    ("kernel-performance-optimization", "optimization_loop/propose"): ("perf.propose", "perf.propose", "perf.propose@1", "done", "select"),
    ("kernel-performance-optimization", "optimization_loop/experiment"): ("perf.implement_plan", "perf.implement", "perf.implement@1", "candidate", "validate"),
}


def q(wf: str, rev: int, path: str, host: str = "local") -> str:
    return f"{BOUND}?host={host}&workflow={wf}&revision={rev}&path={path}"


async def install(api, tid: str) -> dict:
    r = await api.post(f"/api/v1/workflows/templates/{tid}")
    assert r.status_code == 201, r.text
    return r.json()["definition"]


def agents(d: dict) -> list[str]:
    """Every `kind: agent` node path of a definition (both schemas nest one level: a Loop's body)."""
    out = []
    for k, n in d["nodes"].items():
        if n.get("kind") == "agent":
            out.append(k)
        out += [f"{k}/{c}" for c, m in (n.get("nodes") or {}).items() if m.get("kind") == "agent"]
    return out


async def test_the_six_legacy_bindings_resolve_exactly(running_app):
    api = (await running_app()).api
    defs = {wf: await install(api, wf) for wf in ("wiki-evidence-review", "kernel-performance-optimization")}
    assert {(wf, p) for wf, d in defs.items() for p in agents(d)} == set(LEGACY)  # exactly these six Agent nodes
    for (wf, path), (handler, role, skill, outcome, nxt) in LEGACY.items():
        d = defs[wf]
        assert (d["schemaVersion"], d["revision"], d["registry"]) == (2, 4, "reference@4")
        got = (await api.get(q(wf, 4, path))).json()
        b = got["binding"]
        assert (b["handler"], b["role"], b["skillRef"]) == (handler, role, skill), path
        assert b["next"] == {outcome: nxt} and outcome in b["outcomes"], path
        assert (b["graphSchema"], b["registry"], b["revision"], b["nodePath"]) == (2, "reference@4", 4, path.split("/"))
        assert b["sourceAccess"] == "readable" and got["package"]["readOnly"]
        # the verified bytes are the release's Skill file, presented as SKILL.md
        [entry] = got["package"]["entries"]
        assert entry["path"] == "SKILL.md" and b["digest"] == "sha256:" + entry["sha256"]
        f = (await api.get(q(wf, 4, path).replace("/bound?", "/bound/file?") + "&file=SKILL.md")).json()
        assert hashlib.sha256(f["text"].encode()).hexdigest() == entry["sha256"]
        # schema 2 maps: an omitted map is the registry default, and says so
        assert b["contract"]["explicit"] == {"inputs": "inputs" in _node(d, path), "outputs": "outputs" in _node(d, path)}
        assert b["contract"]["inputs"]


def _node(d: dict, path: str) -> dict:
    a, b = path.split("/")
    return d["nodes"][a]["nodes"][b]


async def test_only_agent_nodes_resolve_and_only_by_stable_coordinates(running_app):
    api = (await running_app()).api
    await install(api, "kernel-performance-optimization")
    wf = "kernel-performance-optimization"
    for path, status, code in (("optimization_loop/select", 400, "not_agent"), ("optimization_loop", 400, "not_agent"),
                               ("optimization_loop/nope", 404, "no_binding"), ("propose", 404, "no_binding")):
        r = await api.get(q(wf, 4, path))
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), path
    assert (await api.get(q(wf, 9, "optimization_loop/propose"))).json()["error"]["code"] == "NO_WORKFLOW"
    assert (await api.get(q(wf, 4, "optimization_loop/propose", host="elsewhere"))).json()["error"]["code"] == "unknown_host"
    # an unsaved graph has no revision: that state is reported, no published version is substituted
    r = await api.get(f"{BOUND}?host=local&workflow={wf}&path=optimization_loop/propose")
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_binding"


async def test_a_fork_needs_the_reviewed_digest_and_changes_nothing_in_the_host(running_app):
    h = await running_app()
    api = h.api
    d = await install(api, "kernel-performance-optimization")
    wf, path = "kernel-performance-optimization", "optimization_loop/experiment"
    b = (await api.get(q(wf, 4, path))).json()["binding"]
    body = {"kind": "bound", "host": "local", "workflow": wf, "revision": 4, "nodePath": path.split("/")}
    for digest in (None, "sha256:" + "0" * 64):
        bad = await api.post("/api/v1/skill-packages/drafts", json=dict(body, digest=digest))
        assert bad.status_code == 409 and bad.json()["error"]["code"] == "digest_mismatch"
    assert (await api.get("/api/v1/skill-packages/drafts")).json()["drafts"] == []
    made = await api.post("/api/v1/skill-packages/drafts", json=dict(body, digest=b["digest"]))
    assert made.status_code == 201, made.text
    draft = made.json()
    o = draft["origin"]
    assert (o["kind"], o["workflow"], o["revision"], o["nodePath"], o["skillRef"], o["digest"]) == \
        ("bound", wf, 4, path.split("/"), "perf.implement@1", b["digest"])
    # saving the draft touches neither the graph, the registry nor the binding
    before = (await api.get("/api/v1/workflows/registry")).json()["digest"]
    text = (await api.get(f"/api/v1/skill-packages/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    saved = await api.post(f"/api/v1/skill-packages/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + "\nA local note.\n"}]})
    assert saved.status_code == 200, saved.text
    assert (await api.get("/api/v1/workflows/registry")).json()["digest"] == before
    again = (await api.get(q(wf, 4, path))).json()
    assert again["binding"] == b
    got = (await api.get(f"/api/v1/workflows/{wf}")).json()
    assert got["definition"] == d and [r["revision"] for r in got["revisions"]] == [4]


async def test_native_negative_latency_canvas_offers_no_bound_skill(running_app):
    api = (await running_app()).api
    d = await install(api, "latency-canvas")
    assert agents(d) == []
    for path in ("tune", "tune/measure", "tune/compare", "tune/route", "finish"):
        r = await api.get(q("latency-canvas", 1, path))
        assert r.status_code == 400 and r.json()["error"]["code"] == "not_agent", path
    run = (await api.post("/api/v1/workflows/latency-canvas/runs?wait=true", json={})).json()
    assert (run["status"], run["exitReason"]) == ("completed", "target_met")  # a passing run proves no Skill integration
    full = (await api.get(f"/api/v1/workflows/runs/{run['id']}")).json()
    assert full["invocations"] == []


async def test_native_positive_the_probe_binds_one_skill_on_both_activations(running_app):
    h = await running_app()
    api = h.api
    d = await install(api, "skill-editor-probe")
    assert agents(d) == ["tune/measure"]  # exactly one node offers Open bound Skill
    assert d["nodes"]["tune"]["nodes"]["measure"] == {
        "kind": "agent", "handler": "fixture.measure_agent", "role": "fixture.analyst", "skill": "fixture.measure_agent@1",
        "in": {"baseline": "current", "round": "round"}, "out": {"verified": "verified", "saved": "saved"},
        "next": {"done": {"node": "compare"}}}
    got = (await api.get(q("skill-editor-probe", 1, "tune/measure"))).json()
    b, pkg = got["binding"], got["package"]
    assert (b["graphSchema"], b["registry"], b["handler"], b["role"], b["skillRef"]) == \
        (3, "skill-probe@1", "fixture.measure_agent", "fixture.analyst", "fixture.measure_agent@1")
    assert b["next"] == {"done": "compare"} and b["sourceAccess"] == "readable"
    assert b["contract"]["tools"] == [] and b["contract"]["grants"] == []  # no tools, no promotion authority
    assert {p: v["type"] for p, v in b["contract"]["inputs"].items()} == {"baseline": "LatencyUs", "round": "Iteration"}
    assert {p: (v["type"], v["data"]) for p, v in b["contract"]["outputs"].items()} == \
        {"verified": ("LatencyUs", "verified"), "saved": ("DeltaUs", "saved")}
    assert pkg["root"] == "fixture-measure-agent" and pkg["identity"]["digest"] == b["digest"] and pkg["readOnly"]
    for path in ("tune", "tune/compare", "finish"):
        assert (await api.get(q("skill-editor-probe", 1, path))).json()["error"]["code"] == "not_agent"

    run = (await api.post("/api/v1/workflows/skill-editor-probe/runs?wait=true", json={})).json()
    assert (run["status"], run["exitReason"]) == ("completed", "target_met")
    rid = run["id"]
    full = (await api.get(f"/api/v1/workflows/runs/{rid}")).json()
    assert full["output"]["outputs"]["final"] == 69
    inv = [i for i in full["invocations"] if i["node"] == "tune/measure"]
    # the observed binding of both activations: the same role, Skill revision and package identity
    assert [(i["iteration"], i["role"], i["skill"]) for i in inv] == [(1, "fixture.analyst", "fixture.measure_agent@1"),
                                                                      (2, "fixture.analyst", "fixture.measure_agent@1")]
    assert {i["loader"]["digest"] for i in inv} == {b["digest"]}
    assert [i["input"] for i in inv] == [{"baseline": 100, "round": 1}, {"baseline": 76, "round": 2}]
    data = (await api.get(f"/api/v1/workflows/runs/{rid}/data")).json()["versions"]
    ver = {(v["data"], v["iteration"]): v for v in data}
    # distinct output ports and versions; round 2 reads round 1's verified result
    assert [ver[("verified", i)]["value"] for i in (1, 2)] == [76, 69] and [ver[("saved", i)]["value"] for i in (1, 2)] == [24, 7]
    assert len({ver[k]["id"] for k in (("verified", 1), ("verified", 2), ("saved", 1), ("saved", 2))}) == 4
    assert ver[("current", 2)]["producer"]["from"]["version"] == ver[("verified", 1)]["id"]
    # the pinned run resolves the same binding
    by_run = (await api.get(f"{BOUND}?host=local&run={rid}&path=tune/measure")).json()
    assert by_run["binding"]["digest"] == b["digest"] and by_run["binding"]["run"] == rid

    # reopen, draft and save: the project, registry, historical values and load identities stay as they were
    reg_before = (await api.get("/api/v1/workflows/registry?release=skill-probe@1")).json()["digest"]
    draft = (await api.post("/api/v1/skill-packages/drafts", json={
        "kind": "bound", "host": "local", "workflow": "skill-editor-probe", "revision": 1, "nodePath": ["tune", "measure"],
        "digest": b["digest"]})).json()
    text = (await api.get(f"/api/v1/skill-packages/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    saved = await api.post(f"/api/v1/skill-packages/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + "\nEdited in a draft.\n"}]})
    assert saved.status_code == 200, saved.text
    assert (await api.get("/api/v1/workflows/registry?release=skill-probe@1")).json()["digest"] == reg_before
    assert (await api.get(q("skill-editor-probe", 1, "tune/measure"))).json()["binding"] == b
    after = (await api.get("/api/v1/workflows/skill-editor-probe")).json()
    assert after["definition"] == d and [r["revision"] for r in after["revisions"]] == [1]
    full2 = (await api.get(f"/api/v1/workflows/runs/{rid}")).json()
    assert [i["loader"] for i in full2["invocations"]] == [i["loader"] for i in full["invocations"]]
    assert (await api.get(f"/api/v1/workflows/runs/{rid}/data")).json()["versions"] == data
    # the shipped package is untouched on disk
    assert "Edited in a draft" not in (canvas.PACKAGES / "fixture-measure-agent" / "SKILL.md").read_text("utf-8")


async def test_changed_package_bytes_stop_the_fork(running_app, tmp_path, monkeypatch):
    h = await running_app()
    api = h.api
    await install(api, "skill-editor-probe")
    b = (await api.get(q("skill-editor-probe", 1, "tune/measure"))).json()["binding"]
    from backend.app.workflows.routes import engine

    reg = engine(h.ctx).releases["skill-probe@1"]
    pkg = reg.packages.get("fixture.measure_agent@1")
    moved = tmp_path / "fixture-measure-agent"
    moved.mkdir()
    (moved / "SKILL.md").write_bytes((pkg.root / "SKILL.md").read_bytes() + b"\ntampered\n")
    monkeypatch.setitem(reg.packages.packages, "fixture.measure_agent@1", type(pkg)(pkg.ref, moved, pkg.identity))
    got = (await api.get(q("skill-editor-probe", 1, "tune/measure"))).json()
    assert got["package"] is None and got["binding"]["sourceAccess"] == "unavailable"
    assert got["binding"]["digest"] == b["digest"]  # the permitted binding is still shown
    assert [x["code"] for x in got["diagnostics"] if x["severity"] == "error"] == ["digest_mismatch"]
    r = await api.post("/api/v1/skill-packages/drafts", json={
        "kind": "bound", "host": "local", "workflow": "skill-editor-probe", "revision": 1, "nodePath": ["tune", "measure"],
        "digest": b["digest"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "source_unavailable" and "tampered" not in r.text
    assert (await api.get("/api/v1/skill-packages/drafts")).json()["drafts"] == []
