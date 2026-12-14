"""Stage 4 qualification of the V7 package: the cases whose earlier evidence left a gap (acceptance/Skills.md E07,
E21, E28 and the others named in each test), each against the real app with its real storage."""

from __future__ import annotations

import asyncio
import json

from backend.app.workflows.library import SkillLibrary
from test_workflow_library import L, SITE, SKILL, SP, W, bound, two_callers


async def _checked_draft(api, line: str, wf: str = "skill-editor-probe") -> tuple[str, str]:
    """A checked snapshot of a draft forked from the bound Skill at tune/measure, with one instruction added."""
    b = (await bound(api, wf, 1))["binding"]
    draft = (await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": wf, "revision": 1,
                                                  "nodePath": SITE, "digest": b["digest"]})).json()
    text = (await api.get(f"{SP}/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    saved = (await api.post(f"{SP}/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + f"\n{line}\n"}]})).json()
    assert (await api.post(f"{SP}/drafts/{draft['id']}/check", json={"snapshot": saved["snapshot"]})).json()["ok"]
    return draft["id"], saved["snapshot"]


async def _revisions(api) -> list[str]:
    return [r["ref"] for r in (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"]]


async def test_e07_e21_identical_publication_requests_make_one_revision_and_a_reused_id_is_refused(running_app):
    h = await running_app()
    api = h.api
    await two_callers(api)
    draft, snap = await _checked_draft(api, "Report the saved latency first.")
    body = {"draft": draft, "snapshot": snap, "requestId": "pub-0001-identical"}
    # E21: two identical requests race; one write is effective and both get its receipt
    a, b = await asyncio.gather(api.post(f"{L}/skills/publish", json=body), api.post(f"{L}/skills/publish", json=body))
    assert a.status_code == b.status_code == 201, (a.text, b.text)
    ra, rb = a.json(), b.json()
    assert sorted([ra["replayed"], rb["replayed"]]) == [False, True]
    assert ra["id"] == rb["id"] and ra["skill"] == rb["skill"] == f"{SKILL}@2" and ra["created"] and rb["created"]
    assert await _revisions(api) == [f"{SKILL}@1", f"{SKILL}@2"]
    # E07: the reply was lost; the retry with the same id returns the same receipt and writes nothing
    again = (await api.post(f"{L}/skills/publish", json=body)).json()
    assert (again["id"], again["replayed"]) == (ra["id"], True) and await _revisions(api) == [f"{SKILL}@1", f"{SKILL}@2"]
    # E07: the same request id for other content is refused and stores nothing
    other_draft, other_snap = await _checked_draft(api, "Report the variance too.")
    r = await api.post(f"{L}/skills/publish", json={**body, "draft": other_draft, "snapshot": other_snap})
    assert r.status_code == 409 and r.json()["error"]["code"] == "REQUEST_CONFLICT"
    assert await _revisions(api) == [f"{SKILL}@1", f"{SKILL}@2"]
    # E21: the receipt is retrieved with the viewer's current authorization
    got = (await api.get(f"{L}/skills/publications/{body['requestId']}")).json()
    assert (got["state"], got["id"], got["skill"]) == ("published", ra["id"], f"{SKILL}@2")
    assert (await api.post(f"{L}/visibility", json={"workflow": "skill-editor-probe", "visibility": "reviewer"})).status_code == 200
    hidden = await api.get(f"{L}/skills/publications/{body['requestId']}?as=author")
    unknown = await api.get(f"{L}/skills/publications/pub-0002-never-made?as=author")
    assert hidden.status_code == unknown.status_code == 404
    assert hidden.json()["error"]["code"] == unknown.json()["error"]["code"] == "NO_PUBLICATION"
    assert (await api.get(f"{L}/skills/publications/{body['requestId']}?as=reviewer")).json()["id"] == ra["id"]
    await api.post(f"{L}/visibility", json={"workflow": "skill-editor-probe", "visibility": "public"})


async def test_e28_an_uncertain_publication_is_reconciled_from_its_stored_bytes(running_app, settings, monkeypatch):
    h = await running_app()
    api = h.api
    await two_callers(api)
    draft, snap = await _checked_draft(api, "Report the saved latency first.")
    body = {"draft": draft, "snapshot": snap, "requestId": "pub-0003-uncertain"}
    real = SkillLibrary._record

    def crash(self, *a, **k):  # the bytes have landed; the process dies before the index records the revision
        raise RuntimeError("simulated crash after the package write")

    monkeypatch.setattr(SkillLibrary, "_record", crash)
    try:
        await api.post(f"{L}/skills/publish", json=body)
    except RuntimeError:
        pass
    monkeypatch.setattr(SkillLibrary, "_record", real)
    pkgs = settings.state_dir / "skill-library" / "packages" / SKILL
    assert [p.name for p in pkgs.iterdir() if not p.name.startswith(".")] == ["2"]  # written, but not recorded
    assert await _revisions(api) == [f"{SKILL}@1"]
    state = (await api.get(f"{L}/skills/publications/{body['requestId']}")).json()
    assert state["state"] == "uncertain"
    # the retry does not write again: it finds its own bytes, records them and returns the actual receipt
    r = (await api.post(f"{L}/skills/publish", json=body)).json()
    assert (r["skill"], r["created"], r["replayed"]) == (f"{SKILL}@2", True, False), r
    assert await _revisions(api) == [f"{SKILL}@1", f"{SKILL}@2"]
    assert [p.name for p in pkgs.iterdir() if not p.name.startswith(".")] == ["2"]
    assert (await api.get(f"{L}/skills/publications/{body['requestId']}")).json()["id"] == r["id"]
    index = json.loads((settings.state_dir / "skill-library" / "index.json").read_text())
    assert list(index["skills"][SKILL]) == ["2"] and index["publications"][body["requestId"]]["receipt"]["id"] == r["id"]
    # a run of a caller after adoption reads exactly those bytes
    pv = (await api.post(f"{L}/workflows/skill-editor-probe/adoptions/preview", json={"sites": [SITE], "skill": f"{SKILL}@2"})).json()
    done = await api.post(f"{L}/workflows/skill-editor-probe/adoptions", json={"sites": [SITE], "skill": f"{SKILL}@2",
                                                                             "revision": 1, "token": pv["token"]})
    assert done.status_code == 201, done.text
    run = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert {i["skill"] for i in full["invocations"] if i["node"] == "tune/measure"} == {f"{SKILL}@2"}


# =========================================================================== DAT-01, DAT-02, DAT-06 through the API
async def test_dat01_dat02_a_value_row_changes_no_type_or_graph_and_only_the_reviewed_binding_selects_it(running_app):
    import copy

    from backend.app.workflows.native import profile

    h = await running_app()
    api = h.api
    wf = f"{W}/{profile.WORKFLOW}"
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    reg = (await api.get(f"{W}/registry?release=profile-demo@1")).json()
    types = json.dumps(reg["types"], sort_keys=True)
    v1 = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
    grown = copy.deepcopy(v1["value"])
    grown["counters"].append({"id": "l2_hit", "value": 87, "unit": "%"})
    v2 = (await api.post(f"{wf}/values", json={"name": "profile", "value": grown, "base": v1["id"]})).json()
    # DAT-01: a new value version; neither the type nor the graph has a new revision
    assert (v2["version"], v2["sha256"] != v1["sha256"]) == (2, True)
    again = (await api.get(f"{W}/registry?release=profile-demo@1")).json()
    assert again["digest"] == reg["digest"] and json.dumps(again["types"], sort_keys=True) == types
    assert [r["revision"] for r in (await api.get(wf)).json()["revisions"]] == [1]
    run = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial", "values": {"profile": v2["id"]}})).json()
    assert (run["status"], run["release"]) == ("completed", "profile-demo@1")
    assert (await api.get(f"{W}/runs/{run['id']}")).json()["invocations"][0]["input"] == profile.expected("A")["agentInput"]
    # DAT-02: the reviewed mapping change selects L2 at that consumer only
    before = {c["consumer"]: c for c in (await api.get(f"{wf}/mapping")).json()["consumers"]}
    cb = (await api.post(f"{wf}/bindings", json={"consumer": "analyze.profile", "requiredIds": ["bandwidth", "l2_hit"]})).json()
    assert cb["created"] and cb["definition"] == profile.definition_for(revision="B")
    after = {c["consumer"]: c for c in (await api.get(f"{wf}/mapping?revision=2")).json()["consumers"]}
    assert set(after) == set(before)
    changed = {k for k in after if (after[k]["projection"], after[k].get("requiredIds")) != (before[k]["projection"], before[k].get("requiredIds"))}
    assert changed == {"analyze.profile"} and after["analyze.profile"]["requiredIds"] == ["bandwidth", "l2_hit"]
    assert all("l2_hit" not in (c.get("requiredIds") or []) for k, c in after.items() if k != "analyze.profile")
    rb = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-reordered"})).json()
    assert (await api.get(f"{W}/runs/{rb['id']}")).json()["invocations"][0]["input"] == profile.expected("B")["agentInput"]
    # the earlier release and the types are still the same bytes
    assert (await api.get(f"{W}/registry?release=profile-demo@1")).json()["digest"] == reg["digest"]


async def test_dat06_null_absence_and_duplicate_keys_are_refused_through_the_api_with_distinct_codes(running_app):
    import copy

    from backend.app.workflows.native import profile

    h = await running_app()
    api = h.api
    wf = f"{W}/{profile.WORKFLOW}"
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    good = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
    zero = copy.deepcopy(good["value"])
    zero["counters"][0]["value"] = 0
    kept = await api.post(f"{wf}/values", json={"name": "profile", "value": zero, "base": good["id"]})
    assert kept.status_code in (200, 201) and kept.json()["value"]["counters"][0]["value"] == 0  # valid zero is kept

    def variant(f):
        v = copy.deepcopy(good["value"])
        f(v)
        return v

    cases = {"null_not_allowed": variant(lambda v: v.update(latencyUs=None)),
             "missing_required": variant(lambda v: v.pop("latencyUs")),
             "duplicate_key": variant(lambda v: v["counters"].append(dict(v["counters"][0])))}
    for code, value in cases.items():
        r = await api.post(f"{wf}/values", json={"name": "profile", "value": value, "base": good["id"]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_VALUE", r.text
        assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == [code], r.text
        # the same value as a typed run input is refused before any operation
        s = await api.post(f"{wf}/runs?wait=true", json={"inputs": {"profile": value, "goalUs": 70}})
        assert s.status_code == 400 and code in s.text, s.text
    # false is a value of a Boolean, not an absence (the Boolean type of the release)
    from backend.app.workflows.native.types import check
    from backend.app.workflows.routes import engine

    T = engine(h.ctx).releases["profile-demo@1"].types
    assert check(False, {"ref": "Boolean"}, T) == []
    assert len((await api.get(f"{wf}/values")).json()["values"]) == 2  # nothing refused was stored


# =========================================================================== OBS-03: replaying a finished run with PRs
async def test_obs03_replaying_a_finished_optimization_twice_opens_no_pr_and_writes_no_effect(tmp_path):
    from sqlalchemy import func, select

    from backend.app.db import Database
    from backend.app.models import WfIntent, WfOperation, WfTransition
    from backend.app.workflows.engine import Engine
    from test_workflows_perf4 import restart, row, run, world

    db = Database(tmp_path / "wf.sqlite3")
    db.migrate()
    rid = await run(Engine(db), "perf4")
    assert row(db, rid).status == "completed"

    def ledger():
        with db.read() as s:
            return (sorted(world(restart(db), rid).data["prs"]),
                    [(i.effect, i.status, i.how) for i in s.scalars(select(WfIntent).where(WfIntent.run_id == rid).order_by(WfIntent.effect))],
                    s.scalar(select(func.count()).select_from(WfOperation).where(WfOperation.run_id == rid)),
                    s.scalar(select(func.count()).select_from(WfTransition).where(WfTransition.run_id == rid)))

    before = ledger()
    assert len(before[0]) == 4 and all(st == "done" for _, st, _ in before[1])  # two PR pairs
    for _ in range(2):  # replay: a restarted executor recovers and drives the finished run again
        e = restart(db)
        await e.recover()
        await e.drive(rid)
        assert ledger() == before


# =========================================================================== ISO-04 through the product's run views and log
async def test_iso04_the_marker_of_one_concurrent_run_is_in_no_view_or_log_line_of_the_other(running_app, caplog):
    import logging

    from backend.app.workflows import fixtures_wiki4 as fw

    caplog.set_level(logging.DEBUG)
    h = await running_app()
    api = h.api
    wf = "wiki-evidence-review"
    assert (await api.post(f"{W}/templates/{wf}")).status_code == 201
    a, b = await asyncio.gather(
        api.post(f"{W}/{wf}/runs?wait=true", json={"mode": "fixture", "fixture": "wiki4", "autopilot": True}),
        api.post(f"{W}/{wf}/runs?wait=true", json={"mode": "fixture", "fixture": "wiki4-private-marker", "autopilot": True}))
    a, b = a.json(), b.json()
    assert (a["status"], b["status"]) == ("completed", "completed"), (a, b)
    markers = (fw.PRIVATE_MARKER, fw.RESEARCH_MARKER)
    tb = (await api.get(f"{W}/runs/{b['id']}/traces")).text
    assert all(m in tb for m in markers)  # it was there, in b only
    for url in (f"{W}/runs/{a['id']}", f"{W}/runs/{a['id']}/invocations", f"{W}/runs/{a['id']}/traces",
                f"{W}/runs/list?workflow={wf}", f"{W}/{wf}"):
        text = (await api.get(url)).text
        assert not any(m in text for m in markers), url
    log = "\n".join(r.getMessage() for r in caplog.records)
    assert not any(m in log for m in markers)  # the server's ordinary log: no private value of either run


# =========================================================================== ADP-03 through a run started over the API
async def test_adp03_in_a_run_the_read_only_role_is_denied_the_write_and_a_duplicate_submission_is_one_receipt(
        running_app, monkeypatch):
    from backend.app.workflows import fixtures_perf4 as fp
    from backend.app.workflows.isolation import Denied
    from backend.app.workflows.routes import engine

    propose, implement = fp.ScriptedPerfModel4.propose, fp.ScriptedPerfModel4.implement
    tried: list[str] = []

    async def greedy(self, d, tools):  # the read-only Analyst asks for the write first
        try:
            await tools.call("perf.submit_patch", {"reservationId": "res-x", "planId": "spill", "base": "b0",
                                                   "diff": "--- a/k.cu\n+++ b/k.cu\n"})
            tried.append("allowed")
        except Denied:
            tried.append("denied")
        return await propose(self, d, tools)

    async def twice(self, d, tools):  # the authorized Implementer's submission is delivered twice
        out = await implement(self, d, tools)
        again = await implement(self, d, tools)
        assert again["data"]["patch"] == out["data"]["patch"]
        return out

    monkeypatch.setattr(fp.ScriptedPerfModel4, "propose", greedy)
    monkeypatch.setattr(fp.ScriptedPerfModel4, "implement", twice)
    h = await running_app()
    api = h.api
    wf = "kernel-performance-optimization"
    assert (await api.post(f"{W}/templates/{wf}")).status_code == 201
    run = (await api.post(f"{W}/{wf}/runs?wait=true", json={"mode": "fixture", "fixture": "perf4", "autopilot": True})).json()
    assert (run["status"], run["exitReason"]) == ("completed", "target_met"), run
    assert tried and set(tried) == {"denied"}
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    denied = [a for i in full["invocations"] if i["role"] == "perf.propose" for a in i["authz"] if not a["allowed"]]
    assert len(denied) == len(tried) and {a["tool"] for a in denied} == {"perf.submit_patch"}
    assert all(a["reason"] == "not in the role's tool manifest" for a in denied)
    sink = engine(h.ctx).adapters(run["id"]).bench.world.data["patches"]
    impl = [i for i in full["invocations"] if i["role"] == "perf.implement"]
    allowed = [a for i in impl for a in i["authz"] if a["tool"] == "perf.submit_patch" and a["allowed"]]
    assert len(allowed) == 2 * len(impl) and len(sink) == len(impl)  # each submission twice, one receipt each
    assert all(p["reservationId"] != "res-x" for p in sink.values())  # the denied call reached nothing


# =========================================================================== DAT-03 an incompatible unit blocks adoption
async def test_dat03_a_unit_change_blocks_the_adoption_at_the_affected_ports_and_prior_callers_stay_pinned(running_app):
    import copy

    from backend.app.workflows.native import profile
    from backend.app.workflows.routes import engine

    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    wf = f"{W}/{profile.WORKFLOW}"
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    old = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial"})).json()
    rev1 = (await api.get(wf)).json()["definition"]
    kp = eng.reg(rev1).types["KernelProfile"]
    # 1. an optional field: saved as type revision 2 in a new release, adopted as caller revision 2
    plus = copy.deepcopy({"kind": "record", "fields": kp["fields"]})
    plus["fields"].append({"id": "note", "type": {"kind": "scalar", "base": "string"}, "required": False})
    r = await api.post(f"{wf}/types/save", json={"type": "KernelProfile", "draft": plus, "revision": 1})
    assert r.status_code == 201, r.text
    saved = r.json()
    assert (saved["base"], saved["typeRevision"], saved["compatible"], saved["problems"]) == (rev1["registry"], 2, True, [])
    assert [c["change"] for c in saved["changes"]] == ["added"] and saved["release"] != rev1["registry"]
    again = await api.post(f"{wf}/types/save", json={"type": "KernelProfile", "draft": plus, "revision": 1})
    assert (again.status_code, again.json()["release"], again.json()["created"]) == (200, saved["release"], False)
    assert [x["revision"] for x in (await api.get(wf)).json()["revisions"]] == [1]  # saving adopts nothing
    r = await api.post(f"{wf}/types/adopt", json={"release": saved["release"], "revision": 1})
    assert r.status_code == 201 and r.json()["definition"]["registry"] == saved["release"], r.text
    rev2 = r.json()["definition"]
    assert rev2["revision"] == 2 and {**rev2, "registry": None, "revision": None} == {**rev1, "registry": None, "revision": None}
    # 2. the unit of the required latency field: saved as type revision 3, its adoption refused at the affected ports
    ms = copy.deepcopy(plus)
    lat = next(f for f in ms["fields"] if f["id"] == "latencyUs")
    lat["type"] = {**lat["type"], "unit": "ms"}
    r = await api.post(f"{wf}/types/save", json={"type": "KernelProfile", "draft": ms, "revision": 2})
    assert r.status_code == 201, r.text
    unit = r.json()
    assert (unit["base"], unit["typeRevision"], unit["compatible"]) == (saved["release"], 3, False)
    assert [c["change"] for c in unit["changes"]] == ["unit"]
    ports = {"nodes.project.in.source", "nodes.analyze.in.profile", "nodes.project.out.view"}
    assert ports <= {p["path"] for p in unit["problems"]}
    r = await api.post(f"{wf}/types/adopt", json={"release": unit["release"], "revision": 2})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "INCOMPATIBLE_RELEASE"), r.text
    probs = r.json()["error"]["details"]["problems"]
    assert {p["code"] for p in probs} == {"incompatible_type"} and ports <= {p["path"] for p in probs}
    assert all("unit of latencyUs changes" in p["message"] for p in probs)
    assert [c["change"] for c in probs[0]["changes"]] == ["unit"]
    # switching the registry by hand is the same adoption: refused at the same ports, nothing stored
    r = await api.put(wf, json={"definition": {**rev2, "registry": unit["release"]}, "baseRevision": 2})
    assert (r.status_code, r.json()["error"]["code"]) == (400, "INVALID_DEFINITION"), r.text
    assert ports <= {p["path"] for p in r.json()["error"]["details"]["problems"]}
    assert [x["revision"] for x in (await api.get(wf)).json()["revisions"]] == [1, 2]
    # prior callers stay pinned: revision 1 to its release, revision 2 to the optional-field revision
    assert (await api.get(f"{wf}?revision=1")).json()["definition"] == rev1
    one = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial", "revision": 1})).json()
    two = (await api.post(f"{wf}/runs?wait=true", json={"fixture": "profile-initial", "revision": 2})).json()
    assert (one["release"], one["revision"], old["release"]) == (rev1["registry"], 1, rev1["registry"])
    assert (two["release"], two["revision"], two["status"]) == (saved["release"], 2, "completed")
    # the saved revisions survive a restart (they are releases of the component library)
    eng.releases.pop(saved["release"]), eng.releases.pop(unit["release"])
    from backend.app.workflows import library
    library.store(h.ctx).install(eng)
    assert eng.releases[unit["release"]].types["KernelProfile"]["revision"] == 3
    assert eng.releases[saved["release"]].digest == saved["digest"]


# =========================================================================== CAN-12 a layout edit and an export of V4
async def test_can12_moving_and_exporting_the_v4_definitions_keeps_runs_traces_results_and_active_identities(running_app):
    from backend.app.workflows.fixtures import TEMPLATES_DIR

    h = await running_app()
    api = h.api
    PERF, WIKI = "kernel-performance-optimization", "wiki-evidence-review"
    for t in (PERF, WIKI):
        text = (TEMPLATES_DIR / f"{t}.json").read_text("utf-8")
        assert (await api.post(f"{W}/import", json={"text": text})).status_code == 201
    done = {t: (await api.post(f"{W}/{t}/runs?wait=true", json={"mode": "fixture", "fixture": f})).json()
            for t, f in ((PERF, "perf4"), (WIKI, "wiki4"))}
    active = (await api.post(f"{W}/{PERF}/runs?wait=true", json={"mode": "fixture", "fixture": "perf4",
                                                                 "autopilot": False})).json()
    assert active["status"] == "waiting" and {r["status"] for r in done.values()} == {"completed"}

    async def snapshot() -> dict:
        out = {}
        for t in (PERF, WIKI):
            g = (await api.get(f"{W}/{t}")).json()
            out[t] = {"definition": g["definition"], "revisions": [x["revision"] for x in g["revisions"]],
                      "export": (await api.get(f"{W}/{t}/export")).json()["definition"]}
        for name, r in {**done, "active": active}.items():
            d = (await api.get(f"{W}/runs/{r['id']}")).json()
            out[f"run:{name}"] = {k: d.get(k) for k in ("id", "status", "revision", "release", "node", "output", "exitReason")}
            out[f"traces:{name}"] = (await api.get(f"{W}/runs/{r['id']}/traces")).json()
        return out

    before = await snapshot()
    ident = ("id", "workflow", "revision", "release", "mode", "fixture", "created", "iteration", "node")
    act0 = (await api.get(f"{W}/runs/{active['id']}")).json()
    # the derived data view: one data node per field, a version per producer port, the resolved read at each reader
    derived = {t: {r["id"]: r for r in (await api.get(f"{W}/{t}/derived-data")).json()["data"]} for t in (PERF, WIKI)}
    cur = derived[PERF]["currentBaseline"]
    assert [p["version"] for p in cur["producers"]] == ["optimization_loop.profile.currentBaseline",
                                                          "optimization_loop.promote.currentBaseline"]
    read = next(r for r in cur["readers"] if r["node"] == "optimization_loop.propose")
    assert read["reads"] == ["init", "optimization_loop.profile.currentBaseline", "optimization_loop.promote.currentBaseline"]
    assert [p["version"] for p in derived[WIKI]["question"]["producers"]] == ["input"]
    assert len(derived[WIKI]["sourceDecisions"]["producers"]) == 2
    placed, folds = {}, {}
    for t in (PERF, WIKI):
        d = before[t]["definition"]
        assert (d["schemaVersion"], d["registry"], d["revision"]) == (2, "reference@4", 4)
        lay = (await api.get(f"{W}/{t}")).json()["layout"]
        ids = sorted(derived[t])
        # move every node and data node, expand two data nodes (the rest stay folded), and one unknown id is dropped
        data = {k: {"folded": i >= 2, "x": 500 + 20 * i, "y": 400 + 10 * i} for i, k in enumerate(ids)}
        moved = {**lay, "nodes": {k: {"x": 40 * i, "y": 30 * i} for i, k in enumerate(d["nodes"])},
                 "data": {**data, "noSuchField": {"folded": False, "x": 1, "y": 1}}}
        assert (await api.put(f"{W}/{t}/layout", json={"layout": moved})).status_code == 200
        placed[t], folds[t] = moved["nodes"], data
        # fold one of the expanded ones again
        data[ids[0]] = {**data[ids[0]], "folded": True}
        assert (await api.put(f"{W}/{t}/layout", json={"layout": {**moved, "data": data}})).status_code == 200
    after = await snapshot()
    assert after == before  # the definitions, revisions, export, runs and traces are unchanged by the move and folds
    for t in (PERF, WIKI):  # only the exported layout carries them
        lay = (await api.get(f"{W}/{t}/export")).json()["layout"]
        assert lay["nodes"] == placed[t] and lay["data"] == folds[t]
        assert [k for k, v in lay["data"].items() if not v["folded"]] == [sorted(derived[t])[1]]
        assert (await api.get(f"{W}/{t}/derived-data")).json()["data"] == list(derived[t].values())
    # the six Agent bindings, and no map the V4 definitions omit, are in the export
    agents = sorted((t, k, c) for t in (PERF, WIKI) for k, n in after[t]["export"]["nodes"].items()
                    for c, m in (n.get("nodes") or {}).items() if m.get("kind") == "agent")
    assert len(agents) == 6
    text = (TEMPLATES_DIR / f"{PERF}.json").read_text("utf-8")
    assert after[PERF]["export"] == json.loads(text)
    # the active run still resumes under the same identity, and the fixture results are unchanged
    act1 = (await api.get(f"{W}/runs/{active['id']}")).json()
    assert {k: act1[k] for k in ident} == {k: act0[k] for k in ident} and act1["resolved"] == act0["resolved"]
    assert (await api.post(f"{W}/runs/{active['id']}/fixture", json={"action": "merge"})).status_code == 200
    act2 = (await api.get(f"{W}/runs/{active['id']}")).json()
    assert {k: act2[k] for k in ident[:7]} == {k: act0[k] for k in ident[:7]} and act2["resolved"] == act0["resolved"]
    assert act2["transitions"][:len(act0["transitions"])] == act0["transitions"]  # it went on from where it waited
    again = {t: (await api.post(f"{W}/{t}/runs?wait=true", json={"mode": "fixture", "fixture": f})).json()
             for t, f in ((PERF, "perf4"), (WIKI, "wiki4"))}
    assert {t: (r["status"], r.get("exitReason"), r.get("output")) for t, r in again.items()} == \
        {t: (r["status"], r.get("exitReason"), r.get("output")) for t, r in done.items()}
