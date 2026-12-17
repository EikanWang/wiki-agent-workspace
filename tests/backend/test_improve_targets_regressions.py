"""Regressions of the Validate & Improve target adapters (review findings): historical Studio revisions, drafts kept
by every refused apply, standalone drafts saved concurrently, unfrozen Studio workflows, task force template scope
and identity, hand-made missions, seeded fixture inputs, shared validation, generic native execution and scratch
cleanup."""
import asyncio
import copy
import json
import tempfile
import threading
from pathlib import Path

import pytest

from backend.app import improve_targets as it
from backend.app import improve_targets_studio as its
from backend.app import improve_targets_workflow as itw
from backend.app.errors import ApiError
from backend.app.models import WfDraft
from backend.app.studio import force_catalog, service
from backend.app.studio import host as hostmod
from backend.app.workflows import fixtures4, routes
from studio_support import s1_graph
from test_improve_targets import S, force_target, install, run_count, studio_target


def apply_(app, ref, definition, base, overwrite=False, note=None):
    return asyncio.to_thread(it.apply, app, ref, None, definition, base, overwrite, note)


def snap_(app, ref, access="edit"):
    return asyncio.to_thread(it.snapshot, app, ref, None, access)


async def raises(code, coro):
    with pytest.raises(ApiError) as e:
        await coro
    assert e.value.code == code, (e.value.code, e.value.message)
    return e.value


# ====================================================================== Studio
async def test_studio_historical_candidate_is_refused_before_any_change(running_app):
    handle = await running_app()
    app = handle.app
    st, ref, take = await studio_target(handle, "hist")
    s0 = await snap_(app, ref)
    assert s0["current"]["digest"] == it.digest(s0["definition"])
    one = s0["definition"]
    two = s1_graph(take["agent"]["revision"], b_width="large")
    cur2 = await apply_(app, ref, two, s0["current"], note="wider")
    assert cur2["label"] == "revision 2"
    revs, drafts = run_count(st.host, "revision"), run_count(st.host, "draft")
    # back to revision 1's content: a freeze would reuse revision 1 and the latest would stay revision 2
    e = await raises("historical_revision", apply_(app, ref, one, cur2))
    assert e.status == 409 and e.details["number"] == 1 and e.details["current"] == cur2
    assert (run_count(st.host, "revision"), run_count(st.host, "draft")) == (revs, drafts)
    assert (await snap_(app, ref))["current"] == cur2
    # with the caller's pending draft and leave to replace it: still refused, and the draft is untouched
    d = st.draft_from(cur2["version"])
    mine = s1_graph(take["agent"]["revision"], b_width="count")
    st.save(d, mine)
    pending = (await snap_(app, ref))["current"]
    await raises("historical_revision", apply_(app, ref, one, cur2, overwrite=pending["draftToken"]))
    assert st.r(service.get_draft, st.actor, d["draft"])["body"] == mine
    # the candidate that is the current revision changes nothing, and keeps the draft
    assert await apply_(app, ref, two, cur2, overwrite=True) == pending
    assert st.r(service.get_draft, st.actor, d["draft"])["body"] == mine


async def test_studio_draft_preserved_unless_the_seen_draft_is_overwritten(running_app):
    handle = await running_app()
    app = handle.app
    st, ref, take = await studio_target(handle, "drafts")
    cur = (await snap_(app, ref))["current"]
    d = st.draft_from(cur["version"])
    mine = s1_graph(take["agent"]["revision"], b_width="count")
    st.save(d, mine)
    seen = (await snap_(app, ref))["current"]
    assert seen["draftPending"] and seen["draftToken"]
    cand = s1_graph(take["agent"]["revision"], b_width="large")
    await raises("draft_pending", apply_(app, ref, cand, cur))
    st.save(d, s1_graph(take["agent"]["revision"], b_width="small") | {"returns": ["completed"]})
    st.save(d, mine)  # changed again after the user allowed replacing what they saw
    e = await raises("draft_pending", apply_(app, ref, cand, cur, overwrite=seen["draftToken"]))
    assert "changed" in e.message
    assert st.r(service.get_draft, st.actor, d["draft"])["body"] == mine
    assert run_count(st.host, "revision") == 4  # skill, model, agent, workflow: nothing was frozen
    now = (await snap_(app, ref))["current"]
    new = await apply_(app, ref, cand, cur, overwrite=now["draftToken"])
    assert new["label"] == "revision 2" and not new["draftPending"]


async def test_studio_unfrozen_workflow_is_not_evaluated(running_app):
    handle = await running_app()
    app = handle.app
    st, ref, take = await studio_target(handle, "unfrozen")
    d = st.draft("workflow", "Only a draft", s1_graph(take["agent"]["revision"]))
    ref = dict(ref, defId=d["definition"])
    snap = await snap_(app, ref, "run")
    assert snap["exists"] and snap["current"]["digest"] is None and snap["current"]["version"] is None
    assert not snap["execution"]["available"] and "frozen revision" in snap["execution"]["reason"]
    res = await it.execute(app, ref, None, snap["definition"], {"inputs": {"count": 1, "small": 1, "large": 1}})
    assert "frozen revision" in res["execution"]["error"] and res["output"] is None
    await raises("no_revision", apply_(app, ref, snap["definition"], snap["current"]))
    assert run_count(st.host, "run_meta") == 0


# ====================================================================== standalone workflow
async def test_workflow_draft_saved_during_apply_is_not_lost(running_app, monkeypatch):
    handle = await running_app()
    app, api, ctx = handle.app, handle.api, handle.ctx
    await install(api)
    wf = "kernel-performance-optimization"
    ref = {"kind": "workflow", "wfId": wf}
    snap = it.snapshot(app, ref, None, "edit")
    cur = snap["current"]
    assert cur["digest"] == it.digest(snap["definition"])
    cand = dict(copy.deepcopy(snap["definition"]), title="Kernel (improved)")
    users = dict(copy.deepcopy(snap["definition"]), title="Kernel (the user's edit)")
    original = routes.save_definition

    def concurrent(*a, **kw):  # the user saves a draft after the adapter's first check, before the save
        r = handle.ctx.db
        with r.write() as s:
            s.add(WfDraft(wf_id=wf, definition_json=json.dumps(users), token="user-token"))
        return original(*a, **kw)

    monkeypatch.setattr(routes, "save_definition", concurrent)
    e = await raises("draft_pending", apply_(app, ref, cand, cur))
    assert e.details["current"]["draftToken"] == "user-token"
    monkeypatch.setattr(routes, "save_definition", original)
    with ctx.db.read() as s:
        assert json.loads(s.get(WfDraft, wf).definition_json)["title"] == "Kernel (the user's edit)"
    assert it.snapshot(app, ref, None, "edit")["current"]["version"] == cur["version"]
    # leave to replace another state of the draft is not leave to replace this one
    await raises("draft_pending", apply_(app, ref, cand, cur, overwrite="an-older-token"))
    new = await apply_(app, ref, cand, cur, overwrite="user-token")
    assert int(new["version"]) == int(cur["version"]) + 1 and not new["draftPending"]
    with ctx.db.read() as s:
        assert s.get(WfDraft, wf) is None


async def test_workflow_seeded_fixture_inputs_merge_with_overrides(running_app, monkeypatch):
    handle = await running_app()
    app = handle.app
    await install(handle.api)
    ref = {"kind": "workflow", "wfId": "kernel-performance-optimization"}
    snap = it.snapshot(app, ref, None, "run")
    seen = {}
    original = fixtures4.start_fixture

    def spy(eng, name, d, **kw):
        seen.update(kw.get("inputs") or {})
        return original(eng, name, d, **kw)

    monkeypatch.setattr(fixtures4, "start_fixture", spy)
    seeded = fixtures4.inputs_for("perf4-rejected")
    res = await it.execute(app, ref, None, snap["definition"],
                           {"mode": "fixture", "fixture": "perf4-rejected", "inputs": {"experimentSlots": 2}})
    assert res["execution"]["error"] is None, res
    assert seen == {**seeded, "experimentSlots": 2} and set(seeded) - {"experimentSlots"}


async def test_workflow_validate_and_execute_share_the_save_checks(running_app, monkeypatch):
    handle = await running_app()
    app = handle.app
    await install(handle.api)
    ref = {"kind": "workflow", "wfId": "kernel-performance-optimization"}
    snap = it.snapshot(app, ref, None, "run")
    original = routes.check_definition

    def incompatible(ctx, d, last, as_=None):
        d, p = original(ctx, d, last, as_)
        if d.get("title") == "Incompatible":
            p.errors.append({"path": "registry", "message": "adopting the release changes a port's type"})
        return d, p

    monkeypatch.setattr(routes, "check_definition", incompatible)
    bad = dict(snap["definition"], title="Incompatible")
    diags = it.validate(app, ref, None, bad)
    assert [d["location"] for d in diags if d["severity"] == "error"] == ["registry"]
    res = await it.execute(app, ref, None, bad, {"mode": "fixture", "fixture": "perf4-rejected"})
    assert "port's type" in res["execution"]["error"]
    e = await raises("invalid_definition", apply_(app, ref, bad, snap["current"]))
    assert e.details["diagnostics"][0]["location"] == "registry"
    unknown = dict(snap["definition"], registry="no-such-release@9")
    assert any(d["severity"] == "error" for d in it.validate(app, ref, None, unknown))
    await raises("invalid_definition", apply_(app, ref, unknown, snap["current"]))


async def test_native_generic_world_runs_the_case_inputs(running_app):
    handle = await running_app()
    app = handle.app
    await install(handle.api, "counter-fold")
    ref = {"kind": "workflow", "wfId": "counter-fold"}
    snap = it.snapshot(app, ref, None, "run")
    counters = {"counters": [{"id": "c000", "value": 4242, "unit": "GB/s"}, {"id": "x2", "value": 6, "unit": "GB/s"}]}
    res = await it.execute(app, ref, None, snap["definition"], {"mode": "native", "inputs": {"counters": counters}})
    assert res["execution"]["error"] is None, res
    assert res["execution"]["fixture"] == routes.ncat.generic(snap["definition"]["registry"])
    assert res["execution"]["status"] == "completed" and res["synthetic"] is True, res
    assert "4242" in json.dumps(res["output"])  # the generic world ran exactly these inputs
    fixture = await it.execute(app, ref, None, snap["definition"], {"mode": "fixture"})
    assert fixture["execution"]["status"] == "completed" and "4242" not in json.dumps(fixture["output"])
    # the same world refuses inputs the definition cannot use: the case's inputs reach the handlers
    miss = await it.execute(app, ref, None, snap["definition"],
                            {"mode": "native", "inputs": {"counters": {"counters": counters["counters"][1:]}}})
    assert miss["exit"] == "invalid_input" and "c000" in miss["output"]["error"]


# ====================================================================== task force
def owner_host(handle, ref):
    from backend.app.studio import store

    return hostmod.host_for(store.store_path(ref["store"], handle.ctx.settings.state_dir))


def ids(host):
    def read(db):
        return ({("run", r[0]) for r in db.execute("SELECT run_id FROM run_meta")}
                | {("mission", r[0]) for r in db.execute("SELECT mission_id FROM force_mission")})
    return host.session.read(read)


async def test_force_template_scope(running_app):
    handle = await running_app()
    app = handle.app
    ref, catalog = await force_target(handle)
    snap = await snap_(app, ref)
    d = snap["definition"]
    used = force_catalog._used(d["force"])
    unrelated = next(t for t in catalog["templates"] if t["id"] not in used) if any(
        t["id"] not in used for t in catalog["templates"]) else dict(d["templates"][0], id="not-used-here")
    cases = {
        "duplicate_template": dict(d, templates=d["templates"] + [d["templates"][0]]),
        "unrelated_template": dict(d, templates=d["templates"] + [unrelated]),
        "bad_request": dict(d, templates=[{"title": "no id"}]),
        "role_resources_read_only": dict(d, roleResources={r: [{"id": "x", "kind": "docs", "name": "X"}]
                                                           for r in d["roleResources"]} or {"r": []}),
    }
    for code, bad in cases.items():
        diags = await asyncio.to_thread(it.validate, app, ref, None, bad)
        assert diags and diags[0]["severity"] == "error", code
        e = await raises("invalid_definition", apply_(app, ref, bad, snap["current"]))
        assert e.details["diagnostics"], code
        res = await it.execute(app, ref, None, bad, {"objective": "Plan it."})
        assert res["execution"]["error"], code
    assert (await snap_(app, ref))["current"] == snap["current"]
    malformed = dict(d, force={k: v for k, v in d["force"].items() if k != "pools"})
    assert (await asyncio.to_thread(it.validate, app, ref, None, malformed))[0]["severity"] == "error"


async def test_force_identity_covers_role_resources_not_unrelated_saves(running_app):
    handle = await running_app()
    app, api = handle.app, handle.api
    ref, catalog = await force_target(handle)
    snap = await snap_(app, ref)
    cur = snap["current"]
    assert cur["digest"] == it.digest(snap["definition"]) and "roleResources" in snap["definition"]
    roles = sorted(snap["definition"]["roleResources"])
    assert roles
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces"
    # an unrelated catalog save moves the generation only: the version and digest are the same
    r = await api.post(base, json={"requestId": service.new_id(), "templates": catalog["templates"],
                                   "forces": catalog["forces"], "generation": catalog["generation"]})
    assert r.status_code in (200, 201), r.text
    catalog = r.json()
    assert (await snap_(app, ref))["current"] == cur
    # the Roles' default resources are part of what a launch pins: changing them changes the identity
    res = {roles[0]: [{"id": "guide", "kind": "docs", "name": "Guide", "description": "Read the guide."}]}
    r = await api.post(base, json={"requestId": service.new_id(), "templates": catalog["templates"],
                                   "forces": catalog["forces"], "roleResources": res,
                                   "generation": catalog["generation"]})
    assert r.status_code in (200, 201), r.text
    changed = await snap_(app, ref)
    assert changed["current"]["digest"] != cur["digest"]
    assert changed["definition"]["roleResources"][roles[0]] == r.json()["roleResources"][roles[0]]
    await raises("stale_target", apply_(app, ref, snap["definition"], cur))
    cand = copy.deepcopy(changed["definition"])
    cand["force"]["name"] += " v2"
    new = await apply_(app, ref, cand, changed["current"])
    assert new["digest"] != changed["current"]["digest"]


async def test_force_hand_made_mission_import_and_long_objective(running_app):
    handle = await running_app()
    app, api = handle.app, handle.api
    ref, catalog = await force_target(handle)
    snap = await snap_(app, ref, "run")
    pool = snap["definition"]["force"]["pools"][0]
    tasks = [{"id": "probe", "title": "Probe the service", "pool": pool["id"], "criteria": "a report"},
             {"id": "fix", "title": "Fix it", "pool": pool["id"], "dependsOn": ["probe"], "criteria": ""}]
    objective = ("Find the regression. " * 800)[:16000]
    assert len(objective) == 16000
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces/missions"
    r = await api.post(base, json={"requestId": "hand", "generation": catalog["generation"],
                                   "forceId": ref["forceId"], "objective": objective, "tasks": tasks})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    await api.post(f"{base}/{mid}", json={"requestId": "stop", "action": "cancel"})
    case = await asyncio.to_thread(it.import_run, app, ref, None, mid)
    assert case["input"]["objective"] == objective
    assert [(t["id"], t["dependsOn"]) for t in case["input"]["tasks"]] == [("probe", []), ("fix", ["probe"])]
    assert len(case["title"]) <= 200 and "hand-made" in case["notes"]
    it.check_case_input(ref, case["input"])
    host = owner_host(handle, ref)
    before = ids(host)
    res = await it.execute(app, ref, None, snap["definition"], case["input"])
    assert res["execution"]["error"] is None and res["output"]["handMade"]
    assert [t["id"] for t in res["output"]["tasks"]] == ["probe", "fix"]
    planned = await it.execute(app, ref, None, snap["definition"], {"objective": objective})
    assert planned["execution"]["error"] is None, planned
    assert planned["exit"] == "planned" and planned["output"]["tasks"]
    assert ids(host) <= before  # no run and no mission was added (the cancelled mission's run may be cleaned up)
    with pytest.raises(ApiError):
        it.check_case_input(ref, {"objective": objective + "x"})


# ====================================================================== scratch cleanup
def leftovers(root: Path) -> list[str]:
    return sorted(p.name for p in root.glob("waw-improve-*"))


@pytest.fixture
def scratch_root(tmp_path, monkeypatch):
    itw._template_db()  # the shared template database is made once per process, outside the checked folder
    root = tmp_path / "scratch"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


async def test_scratch_removed_when_setup_fails(running_app, scratch_root, monkeypatch):
    handle = await running_app()
    app = handle.app
    st, ref, _ = await studio_target(handle, "fails")
    snap = await snap_(app, ref, "run")

    def broken(*a):
        raise RuntimeError("the scratch engine cannot start")

    monkeypatch.setattr(its.Scratch, "make_host", staticmethod(broken))
    with pytest.raises(RuntimeError):
        await it.execute(app, ref, None, snap["definition"], {"inputs": {}})
    assert leftovers(scratch_root) == []
    await install(handle.api)
    wref = {"kind": "workflow", "wfId": "kernel-performance-optimization"}
    wsnap = it.snapshot(app, wref, None, "run")
    monkeypatch.setattr(itw, "Database", broken)
    with pytest.raises(RuntimeError):
        await it.execute(app, wref, None, wsnap["definition"], {"mode": "fixture", "fixture": "perf4-rejected"})
    assert leftovers(scratch_root) == []


async def test_scratch_removed_when_cancelled_during_setup(running_app, scratch_root, monkeypatch):
    handle = await running_app()
    app = handle.app
    st, ref, _ = await studio_target(handle, "cancel")
    snap = await snap_(app, ref, "run")
    entered, release = threading.Event(), threading.Event()
    made = its.Scratch.make_host

    def slow(path, origin):
        entered.set()
        release.wait(10)
        return made(path, origin)

    monkeypatch.setattr(its.Scratch, "make_host", staticmethod(slow))
    task = asyncio.ensure_future(it.execute(app, ref, None, snap["definition"], {"inputs": {}}))
    assert await asyncio.to_thread(entered.wait, 10)
    assert len(leftovers(scratch_root)) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    for _ in range(200):
        if not leftovers(scratch_root):
            break
        await asyncio.sleep(0.05)
    assert leftovers(scratch_root) == []


# ====================================================================== task force: freshness, modified missions, machines
async def test_force_candidate_applies_through_the_engine_after_an_unrelated_save(running_app, monkeypatch):
    from backend.app import improve_agent, improve_sessions
    from test_improve import FakeAgent, wait

    handle = await running_app()
    app, api = handle.app, handle.api
    ref, catalog = await force_target(handle)
    snap = await snap_(app, ref)
    agent = FakeAgent()
    monkeypatch.setattr(improve_agent, "ask", agent.ask)
    monkeypatch.setattr(improve_agent, "availability", agent.availability)
    monkeypatch.setattr(improve_sessions, "SNAP_TTL", 0.0)
    improve_sessions._SNAPS.clear()
    cand = copy.deepcopy(snap["definition"])
    first = cand["force"]["pools"][0]
    slot = f"{first['id']}:{first['max'] + 1}"  # a worker the force has no slot for: the baseline cannot plan it
    first["max"] += 1
    cand["force"]["name"] += " (improved)"
    agent.replies.append({"reply": "one more slot", "definition": cand, "summary": "add a worker slot"})
    B = "/api/v1/improve"
    r = await api.post(f"{B}/targets", json={"ref": ref})
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    pool = snap["definition"]["force"]["pools"][0]["id"]
    r = await api.post(f"{B}/targets/{tid}/cases", json={
        "title": "hand plan", "input": {"objective": "Probe it.", "tasks": [
            {"id": "probe", "title": "Probe", "pool": pool, "worker": slot, "criteria": "a report"}]},
        "criteria": [{"kind": "status", "expected": "completed"}]})
    assert r.status_code == 201, r.text
    r = await api.post(f"{B}/targets/{tid}/sessions", json={"mode": "autopilot", "maxIterations": 1})
    assert r.status_code == 202, r.text
    s = await wait(api, r.json()["id"], timeout=60)
    cands = (await api.get(f"{B}/targets/{tid}/candidates")).json()["candidates"]
    assert cands, json.dumps(s)[:2000]
    cid = cands[0]["id"]
    before = (await api.get(f"{B}/candidates/{cid}")).json()
    assert before["base"] == snap["current"] and before["score"]["training"]["pass"] == 1, before
    assert s["baseline"]["training"]["pass"] == 0  # the baseline could not plan the pinned worker
    # another force is added to the catalog: this force's version and digest stay, so the candidate stays fresh
    other = dict(copy.deepcopy(catalog["forces"][0]), id="other-force", name="Another force")
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces"
    r = await api.post(base, json={"requestId": service.new_id(), "templates": catalog["templates"],
                                   "forces": catalog["forces"] + [other], "generation": catalog["generation"]})
    assert r.status_code in (200, 201), r.text
    assert r.json()["generation"] != catalog["generation"]
    assert (await snap_(app, ref))["current"] == snap["current"]
    after = (await api.get(f"{B}/candidates/{cid}")).json()
    assert after["state"] != "stale"
    assert not any("another version" in x for x in after["verification"]["reasons"])
    assert after["verification"] == before["verification"]
    r = await api.post(f"{B}/candidates/{cid}/apply", json={"acceptRisk": True, "requestId": "ap"})
    assert r.status_code == 200, r.text
    applied = r.json()["applied"]
    now = await snap_(app, ref)
    assert applied == now["current"] and now["definition"]["force"]["name"] == cand["force"]["name"]
    assert now["definition"]["force"]["pools"][0]["max"] == first["max"]
    assert now["current"]["version"] != snap["current"]["version"]
    r = await api.get(base)
    assert any(f["id"] == "other-force" for f in r.json()["forces"])  # the unrelated save is kept


async def test_force_import_of_a_modified_hand_made_mission_is_its_latest_graph(running_app):
    handle = await running_app()
    app, api = handle.app, handle.api
    ref, catalog = await force_target(handle)
    snap = await snap_(app, ref, "run")
    pool = snap["definition"]["force"]["pools"][0]["id"]
    tasks = [{"id": "probe", "title": "Probe", "pool": pool, "criteria": "a report"},
             {"id": "fix", "title": "Fix it", "pool": pool, "dependsOn": ["probe"]}]
    base = f"{S}/stores/{ref['store']}/projects/{ref['project']}/task-forces/missions"
    r = await api.post(base, json={"requestId": "hand", "generation": catalog["generation"],
                                   "forceId": ref["forceId"], "objective": "Repair the service.", "tasks": tasks})
    assert r.status_code == 201, r.text
    mid = r.json()["id"]
    r = await api.post(f"{base}/{mid}", json={"requestId": "add", "action": "add", "tasks": [
        {"id": "verify", "title": "Verify", "pool": pool, "worker": f"{pool}:1", "dependsOn": ["probe"]}]})
    assert r.status_code == 200, r.text
    r = await api.post(f"{base}/{mid}", json={"requestId": "drop", "action": "cancelTask", "task": "fix"})
    assert r.status_code == 200, r.text
    await api.post(f"{base}/{mid}", json={"requestId": "stop", "action": "cancel"})
    case = await asyncio.to_thread(it.import_run, app, ref, None, mid)
    got = {t["id"]: t for t in case["input"]["tasks"]}
    assert list(got) == ["probe", "fix", "verify"]  # the latest graph, with the task added after launch
    assert got["verify"]["worker"] == f"{pool}:1" and got["verify"]["dependsOn"] == ["probe"]
    assert "latest task graph" in case["notes"] and "not necessarily the plan it was launched with" in case["notes"]
    plan = case["source"]["observed"]["plan"]
    assert plan["source"] == "latest" and plan["launchedTasks"] == 2 and plan["tasks"] == 3
    assert plan["activity"][:4] == [
        "1 task(s) added after launch (verify)", "task(s) pinned to a worker: verify", "task(s) cancelled: probe, fix, verify",
        "decisions recorded (retry, revise, accept or cancel) on fix (1)"], plan
    assert "Recorded since launch: 1 task(s) added after launch (verify);" in case["notes"]
    assert "changed" not in case["notes"]
    res = await it.execute(app, ref, None, snap["definition"], case["input"])
    assert res["execution"]["error"] is None, res
    assert res["output"]["handMade"] and [t["id"] for t in res["output"]["tasks"]] == ["probe", "fix", "verify"]
    # an unchanged hand-made mission says so
    r = await api.post(base, json={"requestId": "hand2", "generation": catalog["generation"],
                                   "forceId": ref["forceId"], "objective": "Again.", "tasks": tasks[:1]})
    mid2 = r.json()["id"]
    await api.post(f"{base}/{mid2}", json={"requestId": "stop2", "action": "cancel"})
    case2 = await asyncio.to_thread(it.import_run, app, ref, None, mid2)
    assert case2["source"]["observed"]["plan"]["launchedTasks"] == 1 and "added after launch" not in case2["notes"]
    assert "task(s) cancelled: probe" in case2["notes"]  # cancelling the mission cancels its open tasks


def test_force_plan_activity_is_stated_as_recorded():
    from backend.app import improve_targets_force as itf

    m = {"tasks": [{"id": "a", "status": "accepted", "revision": 1}, {"id": "b", "status": "ready"}],
         "manager": [{"phase": "update", "status": "completed"}]}
    got = itf.plan_activity(m, 2)
    # an acceptance counts as a decision and a manager review turn may leave the plan alone: neither is a change
    assert got == ["decisions recorded (retry, revise, accept or cancel) on a (1)",
                   "1 manager planning or review turn(s) recorded"]
    assert not any("changed" in x or "revised or cancelled" in x for x in got)
    assert itf.plan_activity({"tasks": [{"id": "a", "status": "ready"}], "manager": []}, 1) == []
    assert itf.plan_activity({"tasks": [], "manager": []}, None) == [
        "the number of tasks it was launched with is no longer recorded"]


async def test_force_with_manager_on_a_machine_runs_only_hand_made_cases(running_app):
    handle = await running_app()
    app = handle.app
    ref, _ = await force_target(handle)
    snap = await snap_(app, ref, "run")
    d = snap["definition"]
    manager = next(t for t in d["templates"] if t["id"] == d["force"]["manager"])
    host = owner_host(handle, ref)

    def assign(db):
        def_id = db.execute("SELECT def_id FROM revision WHERE rev_id=?", (manager["workflow"],)).fetchone()[0]
        db.execute("INSERT INTO workflow_machine(def_id,machine,timeout_seconds,set_by,set_seq) VALUES(?,?,?,?,?)",
                   (def_id, "box", 600, service.OWNER, 1))
    host.session.write(assign)
    snap = await snap_(app, ref, "run")
    ex = snap["execution"]
    assert ex["available"] and ex["planByManager"] is False and ex["managerMachine"] == "box"
    assert any("box" in n and "own tasks" in n for n in ex["notes"])
    before = ids(host)
    pool = d["force"]["pools"][0]["id"]
    hand = await it.execute(app, ref, None, d, {"objective": "Do X", "tasks": [
        {"id": "a", "title": "A", "pool": pool, "criteria": "done"}]})
    assert hand["execution"]["error"] is None and hand["execution"]["status"] == "completed", hand
    assert hand["output"]["handMade"] and hand["usage"]["calls"] == 0 and hand["exit"] == "planned"
    auto = await it.execute(app, ref, None, d, {"objective": "Plan X."})
    assert auto["exit"] == "effects_not_isolated" and "box" in auto["execution"]["error"]
    assert auto["usage"]["calls"] == 0 and auto["output"] is None
    bad = await it.execute(app, ref, None, d, {"objective": "Do X", "tasks": [{"id": "a"}]})
    assert bad["execution"]["error"]
    assert ids(host) == before  # no run, no mission
