"""Validate & Improve target adapters (`backend/app/improve_targets*.py`): read, validate, execute in isolation,
apply with a checked base and import a real run, for each kind of target, on the real engines."""
import asyncio
import copy

import pytest

from backend.app import improve_targets as it
from backend.app.errors import ApiError
from backend.app.studio import runs, service, store
from studio_support import Studio, s1_graph

S = "/api/v1/studio"


def run_count(h, table="run_meta"):
    return h.session.read(lambda db: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


async def studio_target(handle, name="vi"):
    r = await handle.api.post(f"{S}/stores/{name}/init")
    assert r.status_code == 200, r.text
    st = Studio(store.store_path(name, handle.ctx.settings.state_dir))
    st.new_project("Improve")
    take = st.take_agent()
    wf = st.component("workflow", "Pairs", s1_graph(take["agent"]["revision"]))
    def_id = wf["definition"]
    ref = {"kind": "studio-workflow", "store": name, "project": st.project, "defId": def_id}
    return st, ref, take


async def test_studio_snapshot_execute_isolated_apply_and_import(running_app):
    handle = await running_app()
    st, ref, take = await studio_target(handle)
    app = handle.app
    snap = await asyncio.to_thread(it.snapshot, app, ref, None, "run")
    assert snap["exists"] and snap["title"] == "Pairs"
    cur = snap["current"]
    assert cur["label"] == "revision 1" and not cur["draftPending"] and cur["digest"] == it.digest(snap["definition"])
    assert snap["execution"]["available"] and snap["execution"]["kind"] == "studio-run"

    case = {"inputs": {"count": 10, "small": 3, "large": 5}}
    runs_before, revs_before = run_count(st.host), run_count(st.host, "revision")
    base = await it.execute(app, ref, None, snap["definition"], case)
    assert base["execution"]["error"] is None, base
    assert base["execution"]["status"] == "completed" and base["synthetic"] is False
    assert base["output"] == {"left": 4, "taken": 3} and base["usage"]["calls"] >= 2 and base["errors"] == []

    candidate = s1_graph(take["agent"]["revision"], b_width="large")
    assert await asyncio.to_thread(it.validate, app, ref, None, candidate) == []
    cand = await it.execute(app, ref, None, candidate, case)
    assert cand["output"] == {"left": 2, "taken": 5}
    # nothing of a case reaches the user's store
    assert (run_count(st.host), run_count(st.host, "revision")) == (runs_before, revs_before)

    bad = dict(candidate, entry="Nope")
    diags = await asyncio.to_thread(it.validate, app, ref, None, bad)
    assert diags and diags[0]["severity"] == "error" and set(diags[0]) == {"severity", "location", "message"}
    unknown = await it.execute(app, ref, None, candidate, {"inputs": {"nope": 1}})
    assert unknown["execution"]["error"] and "nope" in unknown["execution"]["error"]

    # apply: a pending draft is refused, then overwritten on request; a stale base is refused
    d = st.draft_from(cur["version"])
    st.save(d, s1_graph(take["agent"]["revision"], b_width="count"))
    pending = (await asyncio.to_thread(it.snapshot, app, ref, None, "edit"))["current"]
    assert pending["draftPending"] and pending["version"] == cur["version"]
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.apply, app, ref, None, candidate, cur, False, "wider B")
    assert e.value.status == 409 and e.value.code == "draft_pending"
    new = await asyncio.to_thread(it.apply, app, ref, None, candidate, cur, True, "wider B")
    assert new["label"] == "revision 2" and new["digest"] == it.digest(candidate) and not new["draftPending"]
    note = st.r(lambda db: db.execute("SELECT note FROM revision WHERE rev_id=?", (new["version"],)).fetchone()[0])
    assert note == "Validate & Improve: wider B"
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.apply, app, ref, None, snap["definition"], cur, False, None)
    assert e.value.status == 409 and e.value.code == "stale_target" and e.value.details["current"] == new

    # a real run becomes a case
    rid = st.launch(new["version"], {"count": st.input("count", "Integer", 9),
                                     "small": st.input("small", "Integer", 2),
                                     "large": st.input("large", "Integer", 4)}, drive=False)
    await runs.drive(st.host, rid)
    draft = await asyncio.to_thread(it.import_run, app, ref, None, rid)
    assert draft["input"] == {"inputs": {"count": 9, "small": 2, "large": 4}}
    assert draft["source"]["kind"] == "run" and draft["source"]["runId"] == rid
    assert draft["source"]["observed"]["status"] == "completed"
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.import_run, app, ref, None, "nope")
    assert e.value.status == 404


async def test_studio_access_and_machine(running_app):
    handle = await running_app()
    st, ref, _ = await studio_target(handle, "vi-access")
    app = handle.app
    tokens = service.read_tokens(st.path)
    reviewer = tokens[service.REVIEWER]
    assert (await asyncio.to_thread(it.snapshot, app, ref, reviewer, "read"))["exists"]
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.snapshot, app, ref, reviewer, "edit")
    assert e.value.status in (403, 404)
    st.w(lambda db: db.execute("INSERT INTO workflow_machine(def_id,machine,timeout_seconds,set_by,set_seq) "
                               "VALUES(?,?,?,?,?)", (ref["defId"], "box", 600, service.OWNER, 1)))
    snap = await asyncio.to_thread(it.snapshot, app, ref, None, "run")
    assert not snap["execution"]["available"] and "box" in snap["execution"]["reason"]
    res = await it.execute(app, ref, None, snap["definition"], {"inputs": {}})
    assert "box" in res["execution"]["error"] and res["output"] is None
    with pytest.raises(ApiError) as e:
        it.snapshot(app, {"kind": "nope"}, None, "read")
    assert e.value.code == "bad_target_ref"


# ====================================================================== standalone workflow
async def install(api, template="kernel-performance-optimization"):
    r = await api.post(f"/api/v1/workflows/templates/{template}")
    assert r.status_code in (200, 201), r.text
    return r.json()


async def test_workflow_fixture_case_isolated_live_refused_and_apply(running_app):
    handle = await running_app()
    app, api = handle.app, handle.api
    await install(api)
    ref = {"kind": "workflow", "wfId": "kernel-performance-optimization"}
    snap = it.snapshot(app, ref, None, "run")
    assert snap["exists"] and snap["execution"]["available"], snap["execution"]
    assert snap["execution"]["kind"] in ("workflow-native", "workflow-fixture")
    cur = snap["current"]
    listed = (await api.get("/api/v1/workflows/runs")).json()
    res = await it.execute(app, ref, None, snap["definition"], {"mode": "fixture", "fixture": "perf4-rejected"})
    assert res["execution"]["error"] is None, res
    assert res["synthetic"] is True and res["execution"]["status"] in runs.TERMINAL + ("cancelled",)
    assert res["exit"]
    assert (await api.get("/api/v1/workflows/runs")).json() == listed  # the case run is not the user's
    other = await it.execute(app, ref, None, snap["definition"], {"mode": "fixture", "fixture": "wiki4"})
    assert "wiki4" in other["execution"]["error"] and other["output"] is None
    native = await it.execute(app, ref, None, snap["definition"], {"mode": "native", "inputs": {}})
    assert "fixture" in native["execution"]["error"]  # a schema-2 workflow with fixtures has no generic world

    with pytest.raises(ApiError) as e:
        await it.execute(app, ref, None, snap["definition"], {"mode": "live"})
    assert e.value.status == 400 and e.value.code == "effects_not_isolated"

    assert [d for d in it.validate(app, ref, None, snap["definition"]) if d["severity"] == "error"] == []
    wrong = it.validate(app, ref, None, dict(snap["definition"], id="other"))
    assert wrong and wrong[0]["location"] == "id"

    candidate = copy.deepcopy(snap["definition"])
    candidate["title"] = (candidate.get("title") or "Kernel") + " (improved)"
    new = it.apply(app, ref, None, candidate, cur, False, "retitled")
    assert int(new["version"]) == int(cur["version"]) + 1 and new["digest"] != cur["digest"]
    with pytest.raises(ApiError) as e:
        it.apply(app, ref, None, candidate, cur, False, None)
    assert e.value.code == "stale_target" and e.value.details["current"]["version"] == new["version"]


async def test_native_workflow_fixture_and_generic_cases(running_app):
    handle = await running_app()
    app = handle.app
    await install(handle.api, "counter-fold")
    ref = {"kind": "workflow", "wfId": "counter-fold"}
    snap = it.snapshot(app, ref, None, "run")
    assert snap["execution"]["kind"] == "workflow-native" and snap["execution"]["available"], snap["execution"]
    res = await it.execute(app, ref, None, snap["definition"], {"mode": "fixture"})
    assert res["execution"]["error"] is None, res
    assert res["execution"]["fixture"] == "counters-100" and res["synthetic"] is True
    assert res["execution"]["status"] == "completed" and res["output"] is not None


async def test_workflow_import_run(running_app):
    handle = await running_app()
    app, api = handle.app, handle.api
    await install(api)
    ref = {"kind": "workflow", "wfId": "kernel-performance-optimization"}
    r = await api.post("/api/v1/workflows/kernel-performance-optimization/runs",
                       json={"mode": "fixture", "fixture": "perf4-rejected"})
    assert r.status_code in (200, 201, 202), r.text
    rid = r.json().get("id") or r.json().get("run", {}).get("id")
    draft = it.import_run(app, ref, None, rid)
    assert draft["input"]["mode"] == "fixture" and draft["input"]["fixture"] == "perf4-rejected"
    assert draft["source"]["runId"] == rid
    with pytest.raises(ApiError):
        it.import_run(app, ref, None, "missing")


# ====================================================================== task force
async def force_target(handle, name="engineering"):
    api = handle.api
    base = f"{S}/stores/{name}"
    assert (await api.post(base + "/init")).status_code == 200
    r = await api.post(base + "/projects", json={"requestId": service.new_id(), "name": "Engineering"})
    project = r.json()["project"]
    r = await api.post(f"{base}/projects/{project}/task-forces/starter",
                       json={"requestId": service.new_id(), "generation": 0})
    assert r.status_code in (200, 201), r.text
    catalog = r.json()
    force = catalog["forces"][0]
    return {"kind": "task-force", "store": name, "project": project, "forceId": force["id"]}, catalog


async def test_force_plan_case_isolated_and_apply(running_app):
    handle = await running_app()
    app = handle.app
    ref, catalog = await force_target(handle)
    snap = await asyncio.to_thread(it.snapshot, app, ref, None, "run")
    assert snap["exists"] and snap["execution"]["available"] and snap["execution"]["kind"] == "force-plan"
    assert snap["definition"]["force"]["id"] == ref["forceId"] and snap["definition"]["templates"]
    h = store.store_path(ref["store"], handle.ctx.settings.state_dir)
    from backend.app.studio import host as hostmod
    host = hostmod.host_for(h)
    before = (run_count(host), run_count(host, "force_mission"))
    res = await it.execute(app, ref, None, snap["definition"],
                           {"objective": "Investigate a regression, develop two fixes, then check the results."})
    assert res["execution"]["error"] is None, res
    assert res["execution"]["status"] == "completed" and res["exit"] == "planned"
    assert res["output"]["tasks"] and res["usage"]["calls"] >= 1
    assert (run_count(host), run_count(host, "force_mission")) == before
    pool = snap["definition"]["force"]["pools"][0]["id"]
    hand = await it.execute(app, ref, None, snap["definition"], {"objective": "Do X", "tasks": [
        {"id": "a", "title": "A", "pool": pool, "criteria": "done"}]})
    assert hand["output"]["handMade"] and [t["id"] for t in hand["output"]["tasks"]] == ["a"]
    assert hand["usage"]["calls"] == 0
    bad = await it.execute(app, ref, None, snap["definition"], {"objective": "Do X", "tasks": [{"id": "a"}]})
    assert bad["execution"]["error"]

    m = await handle.api.post(f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces/missions",
                              json={"requestId": "m1", "generation": catalog["generation"],
                                    "forceId": ref["forceId"], "objective": "Investigate a regression."})
    mid = m.json()["id"]
    case = await asyncio.to_thread(it.import_run, app, ref, None, mid)
    assert case["input"] == {"objective": "Investigate a regression."} and case["source"]["runId"] == mid
    await handle.api.post(f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces/missions/{mid}",
                          json={"requestId": "c1", "action": "cancel"})

    assert await asyncio.to_thread(it.validate, app, ref, None, snap["definition"]) == []
    candidate = copy.deepcopy(snap["definition"])
    candidate["force"]["name"] = candidate["force"]["name"] + " v2"
    cur = snap["current"]
    new = await asyncio.to_thread(it.apply, app, ref, None, candidate, cur, False, None)
    assert new["version"] != cur["version"]
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.apply, app, ref, None, candidate, cur, False, None)
    assert e.value.code == "stale_target"
    tokens = service.read_tokens(h)
    with pytest.raises(ApiError) as e:
        await asyncio.to_thread(it.snapshot, app, ref, tokens[service.REVIEWER], "read")
    assert e.value.status == 403
