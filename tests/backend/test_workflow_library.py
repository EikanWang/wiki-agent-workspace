"""The component library (requirements V7, modules/01-Library.md; acceptance LIB-01 … LIB-04): find and inspect,
publish a Skill revision from a checked draft, adopt it at one caller, archive it and scope callers to the viewer."""

from __future__ import annotations

import asyncio
import json
import shutil

from backend.app.workflows import library
from backend.app.workflows.native import canvas

W = "/api/v1/workflows"
L = "/api/v1/library"
SP = "/api/v1/skill-packages"
SITE = ["tune", "measure"]
SKILL = "fixture.measure_agent"


async def two_callers(api) -> tuple[dict, dict]:
    """One Skill in two permitted callers: the shipped probe and a copy of it under another workflow id."""
    r = await api.post(f"{W}/templates/skill-editor-probe")
    assert r.status_code == 201, r.text
    a = r.json()["definition"]
    r = await api.post(f"{W}/import", json={"text": json.dumps(dict(a, id="probe-b"))})
    assert r.status_code in (200, 201), r.text
    return a, r.json()["definition"]


async def bound(api, wf: str, rev: int, run: str | None = None) -> dict:
    url = f"{SP}/bound?host=local&workflow={wf}&revision={rev}&path=tune/measure" + (f"&run={run}" if run else "")
    return (await api.get(url)).json()


async def publish(api, wf: str = "skill-editor-probe", rev: int = 1, line: str = "Report the saved latency first.") -> dict:
    """Open the bound Skill, fork a draft, change one instruction, save, check and publish that snapshot."""
    b = (await bound(api, wf, rev))["binding"]
    draft = (await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": wf, "revision": rev,
                                                  "nodePath": SITE, "digest": b["digest"]})).json()
    text = (await api.get(f"{SP}/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    saved = await api.post(f"{SP}/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + f"\n{line}\n"}]})
    assert saved.status_code == 200, saved.text
    snap = saved.json()["snapshot"]
    early = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": snap})
    assert early.status_code == 409 and early.json()["error"]["code"] == "not_checked"  # only a checked snapshot
    chk = (await api.post(f"{SP}/drafts/{draft['id']}/check", json={"snapshot": snap})).json()
    assert chk["ok"], chk
    r = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": snap})
    assert r.status_code == 201, r.text
    return {**r.json(), "identity": chk["identity"], "draft": draft["id"], "snapshot": snap}


async def adopt(api, wf: str, skill: str, rev: int, request: str | None = None, sites: list | None = None):
    pv = (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json={"sites": sites or [SITE], "skill": skill})).json()
    r = await api.post(f"{L}/workflows/{wf}/adoptions", json={"sites": sites or [SITE], "skill": skill, "revision": rev,
                                                             "token": pv["token"], **({"requestId": request} if request else {})})
    return pv, r


async def loaders(api, rid: str) -> set[tuple[str, str]]:
    full = (await api.get(f"{W}/runs/{rid}")).json()
    return {(i["skill"], i["loader"]["digest"]) for i in full["invocations"] if i["node"] == "tune/measure"}


async def head(api, wf: str) -> dict:
    return (await api.get(f"{W}/{wf}")).json()


# =========================================================================== find and inspect
async def test_find_searches_and_filters_every_component_kind(running_app):
    h = await running_app()
    api = h.api
    await two_callers(api)
    await api.post(f"{W}/templates/latency-canvas")
    await api.post(f"{L}/agents-md", json={"name": "house", "text": "House rules.", "create": True})
    got = (await api.get(L)).json()
    assert got["viewer"] == "author" and set(got["kinds"]) == set(library.KINDS)
    by = {}
    for it in got["items"]:
        by.setdefault(it["kind"], []).append(it)
    assert set(by) == set(library.KINDS)
    assert {"skill-editor-probe", "probe-b", "latency-canvas"} <= {w["id"] for w in by["workflow"]}
    assert {"task", "agent", "decision", "branch", "merge", "fork", "join", "loop", "end"} <= \
        {s["id"] for s in by["stencil"] if s.get("builtIn")}
    skill = next(s for s in by["skill"] if s["id"] == SKILL)
    assert skill["revisions"] == [f"{SKILL}@1"] and skill["callers"] == 2 and skill["status"] == "revision"
    agent = next(a for a in by["agent"] if a["id"] == "skill-probe@1/fixture.measure_agent")
    assert (agent["role"], agent["skill"], agent["model"], agent["outcomes"], agent["tools"]) == \
        ("fixture.analyst", f"{SKILL}@1", "scripted@1", ["done"], [])
    assert agent["inputs"] == {"baseline": "LatencyUs", "round": "Iteration"}
    scripted = next(m for m in by["model"] if m["id"] == "scripted")
    assert scripted["scripted"] and scripted["revisions"] == ["scripted@1"] and "skill-probe@1/fixture.analyst" in scripted["roles"]
    assert any(t["roles"] for t in by["tool"])  # the schema-2 roles' tools, each with the roles permitted to call it

    async def ids(query: str) -> set[str]:
        r = await api.get(f"{L}?{query}")
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    assert await ids("q=measure_agent&kind=skill") == {SKILL}
    assert "skill-probe@1/fixture.measure_agent" in await ids("kind=agent&accepts=Iteration")
    assert await ids("kind=agent&accepts=Iteration&produces=RunStatus") == set()
    of_release = await ids("release=skill-probe@1")  # its handlers and types, and the workflows that pin it
    assert {"skill-editor-probe", "probe-b", "skill-probe@1/fixture.measure_agent"} <= of_release
    assert all(i.startswith("skill-probe@1/") for i in of_release - {"skill-editor-probe", "probe-b"})
    assert "latency-canvas" in await ids("kind=workflow&q=canvas-fixture")  # the description names the release
    assert (await api.get(f"{L}?kind=nope")).json()["error"]["code"] == "BAD_KIND"
    assert (await api.get(f"{L}?as=root")).json()["error"]["code"] == "BAD_VIEWER"
    # a draft-only workflow is listed as a draft
    d = (await head(api, "latency-canvas"))["definition"]
    r = await api.put(f"{W}/sketch/draft", json={"definition": dict(d, id="sketch"), "baseRevision": 0})
    assert r.status_code == 200, r.text
    assert await ids("kind=workflow&status=draft") == {"sketch"}
    # inspect
    one = (await api.get(f"{L}/skills/{SKILL}")).json()
    rev = one["revisions"][0]
    assert rev["ref"] == f"{SKILL}@1" and rev["source"] == "release" and rev["package"] == "fixture-measure-agent"
    assert rev["digest"] == (await bound(api, "skill-editor-probe", 1))["binding"]["digest"]
    assert rev["permits"] == [{"release": "skill-probe@1", "handler": "fixture.measure_agent", "role": "fixture.analyst"}]
    assert [(c["workflow"], c["revision"], c["nodePath"]) for c in rev["callers"]] == \
        [("probe-b", 1, SITE), ("skill-editor-probe", 1, SITE)]
    assert [f["path"] for f in rev["files"]] == ["SKILL.md"] and rev["diagnostics"] == []
    assert (await api.get(f"{L}/skills/nope")).json()["error"]["code"] == "NO_SKILL"


# =========================================================================== LIB-01
async def test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it(running_app, settings):
    h = await running_app()
    api = h.api
    a, b = await two_callers(api)
    before = {wf: (await bound(api, wf, 1))["binding"] for wf in ("skill-editor-probe", "probe-b")}
    old = before["probe-b"]["digest"]
    assert before["skill-editor-probe"]["digest"] == old
    run_a1 = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    reg1 = (await api.get(f"{W}/registry?release=skill-probe@1")).json()["digest"]

    pub = await publish(api)
    assert (pub["skill"], pub["revision"], pub["created"]) == (f"{SKILL}@2", 2, True)
    assert pub["digest"] == pub["identity"] != old  # the published bytes are exactly the checked snapshot
    assert pub["release"] == {"release": "skill-probe@2", "digest": pub["release"]["digest"], "base": "skill-probe@1",
                              "created": True}
    # saving the draft and creating the revision changed neither binding, neither workflow, nor the release
    for wf in ("skill-editor-probe", "probe-b"):
        assert (await bound(api, wf, 1))["binding"] == before[wf]
        assert [r["revision"] for r in (await head(api, wf))["revisions"]] == [1]
    assert (await api.get(f"{W}/registry?release=skill-probe@1")).json()["digest"] == reg1
    assert "Report the saved latency first" not in (canvas.PACKAGES / "fixture-measure-agent" / "SKILL.md").read_text("utf-8")
    # the same bytes are not published twice
    again = await api.post(f"{L}/skills/publish", json={"draft": pub["draft"], "snapshot": pub["snapshot"]})
    assert again.status_code == 201 and (again.json()["skill"], again.json()["created"]) == (f"{SKILL}@2", False)
    revs = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"]
    assert [(r["ref"], r["source"], r["status"], len(r["callers"])) for r in revs] == \
        [(f"{SKILL}@1", "release", "revision", 2), (f"{SKILL}@2", "published", "unused", 0)]
    assert revs[1]["origin"]["workflow"] == "skill-editor-probe" and revs[1]["origin"]["digest"] == old

    # the preview: one site, one Skill difference and the release that permits it; the contract is unchanged
    pv = (await api.post(f"{L}/workflows/skill-editor-probe/adoptions/preview", json={"sites": [SITE], "skill": f"{SKILL}@2"})).json()
    assert pv["runnable"] and pv["diagnostics"] == [] and pv["otherSites"] == [] and pv["head"] == 1
    assert pv["diff"] == [{"path": "/nodes/tune/nodes/measure/skill", "from": f"{SKILL}@1", "to": f"{SKILL}@2"},
                          {"path": "/registry", "from": "skill-probe@1", "to": "skill-probe@2"}]
    site = pv["affected"][0]
    assert site["from"] == {"skill": f"{SKILL}@1", "digest": old} and site["to"] == {"skill": f"{SKILL}@2", "digest": pub["digest"]}
    assert not any(c["changed"] for c in site["contract"].values()) and set(site["contract"]) >= {"inputs", "outputs", "outcomes", "tools", "grants", "model"}
    assert "candidate" not in pv
    assert [r["revision"] for r in (await head(api, "skill-editor-probe"))["revisions"]] == [1]  # a preview stores nothing

    r = await api.post(f"{L}/workflows/skill-editor-probe/adoptions", json={
        "sites": [SITE], "skill": f"{SKILL}@2", "revision": 1, "token": pv["token"], "requestId": "adopt-0001"})
    assert r.status_code == 201, r.text
    rc = r.json()
    assert (rc["fromRevision"], rc["toRevision"], rc["replayed"]) == (1, 2, False)
    # only the selected caller's resolved digest changed
    got_a, got_b = (await bound(api, "skill-editor-probe", 2))["binding"], (await bound(api, "probe-b", 1))["binding"]
    assert (got_a["skillRef"], got_a["digest"], got_a["registry"]) == (f"{SKILL}@2", pub["digest"], "skill-probe@2")
    assert got_b == before["probe-b"] and [r["revision"] for r in (await head(api, "probe-b"))["revisions"]] == [1]
    assert (await bound(api, "skill-editor-probe", 1))["binding"] == before["skill-editor-probe"]  # revision 1 stays
    da = (await head(api, "skill-editor-probe"))["definition"]
    want = json.loads(json.dumps(a))
    want["nodes"]["tune"]["nodes"]["measure"]["skill"] = f"{SKILL}@2"
    assert da == dict(want, revision=2, registry="skill-probe@2")  # nothing else in the graph differs
    # the runs observe it: A's new run loads revision 2, B's and the earlier A run revision 1
    run_a2 = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    run_b = (await api.post(f"{W}/probe-b/runs?wait=true", json={"inputs": {"startUs": 100, "goalUs": 70}})).json()
    assert [(x["status"], x["exitReason"], x["revision"]) for x in (run_a2, run_b)] == \
        [("completed", "target_met", 2), ("completed", "target_met", 1)]
    assert await loaders(api, run_a2["id"]) == {(f"{SKILL}@2", pub["digest"])}
    assert await loaders(api, run_b["id"]) == {(f"{SKILL}@1", old)} == await loaders(api, run_a1["id"])
    text = (await api.get(f"{SP}/bound/file?host=local&workflow=skill-editor-probe&revision=2&path=tune/measure&file=SKILL.md")).json()
    assert "Report the saved latency first." in text["text"]
    revs = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"]
    assert [[(c["workflow"], c["revision"]) for c in r["callers"]] for r in revs] == [[("probe-b", 1)], [("skill-editor-probe", 2)]]
    assert [(c["workflow"], c["revision"]) for c in revs[0]["historical"]] == [("skill-editor-probe", 1)]

    # across a restart: the published revision, its release and both bindings are as they were
    await h.stop()
    h = await running_app(settings)
    api = h.api
    assert (await bound(api, "skill-editor-probe", 2))["binding"] == got_a
    assert (await bound(api, "probe-b", 1))["binding"] == before["probe-b"]
    assert (await api.get(f"{W}/registry?release=skill-probe@2")).json()["digest"] == pub["release"]["digest"]
    run_a3 = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert run_a3["status"] == "completed" and await loaders(api, run_a3["id"]) == {(f"{SKILL}@2", pub["digest"])}
    old_run = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={"revision": 1})).json()
    assert await loaders(api, old_run["id"]) == {(f"{SKILL}@1", old)}  # the in-use revision stays addressable

    # rollback: a new reviewed substitution against the current head; later revisions and runs are kept
    pv, r = await adopt(api, "skill-editor-probe", f"{SKILL}@1", 2)
    assert r.status_code == 201 and r.json()["toRevision"] == 3
    assert pv["diff"] == [{"path": "/nodes/tune/nodes/measure/skill", "from": f"{SKILL}@2", "to": f"{SKILL}@1"},
                          {"path": "/registry", "from": "skill-probe@2", "to": "skill-probe@1"}]
    back = (await head(api, "skill-editor-probe"))["definition"]
    assert back == dict(a, revision=3) and [r["revision"] for r in (await head(api, "skill-editor-probe"))["revisions"]] == [1, 2, 3]
    assert await loaders(api, run_a3["id"]) == {(f"{SKILL}@2", pub["digest"])}
    hist = (await api.get(f"{L}/workflows/skill-editor-probe/adoptions")).json()["adoptions"]
    assert [(x["fromRevision"], x["toRevision"], x["skill"]) for x in hist] == [(1, 2, f"{SKILL}@2"), (2, 3, f"{SKILL}@1")]


# =========================================================================== LIB-02
async def test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt(running_app):
    h = await running_app()
    api = h.api
    await two_callers(api)
    p2 = await publish(api)
    p3 = await publish(api, line="Name the round in the note.")
    assert (p3["skill"], p3["release"]["release"]) == (f"{SKILL}@3", "skill-probe@3")
    body = {"sites": [SITE], "revision": 1}
    pv2 = (await api.post(f"{L}/workflows/skill-editor-probe/adoptions/preview", json={**body, "skill": f"{SKILL}@2"})).json()
    pv3 = (await api.post(f"{L}/workflows/skill-editor-probe/adoptions/preview", json={**body, "skill": f"{SKILL}@3"})).json()
    assert pv2["head"] == pv3["head"] == 1 and pv2["token"] != pv3["token"]
    first = {**body, "skill": f"{SKILL}@2", "token": pv2["token"], "requestId": "race-0002"}
    second = {**body, "skill": f"{SKILL}@3", "token": pv3["token"], "requestId": "race-0003"}
    ra, rb = await asyncio.gather(api.post(f"{L}/workflows/skill-editor-probe/adoptions", json=first),
                                  api.post(f"{L}/workflows/skill-editor-probe/adoptions", json=second))
    won, lost = (ra, rb) if ra.status_code == 201 else (rb, ra)
    assert (won.status_code, lost.status_code) == (201, 409), (ra.text, rb.text)
    assert lost.json()["error"]["code"] == "STALE_PREVIEW" and lost.json()["error"]["details"] == {"head": 2, "base": 1}
    receipt = won.json()
    winner = first if won is ra else second
    assert [r["revision"] for r in (await head(api, "skill-editor-probe"))["revisions"]] == [1, 2]  # one new revision
    # the reply was lost: the same request again returns the original receipt and creates nothing
    retry = await api.post(f"{L}/workflows/skill-editor-probe/adoptions", json=winner)
    assert retry.status_code == 201
    assert retry.json() == {**receipt, "replayed": True}
    assert [r["revision"] for r in (await head(api, "skill-editor-probe"))["revisions"]] == [1, 2]
    assert len((await api.get(f"{L}/workflows/skill-editor-probe/adoptions")).json()["adoptions"]) == 1
    # other content under that request id conflicts; the loser must preview again on the new head
    other = await api.post(f"{L}/workflows/skill-editor-probe/adoptions", json={**winner, "skill": f"{SKILL}@1"})
    assert other.status_code == 409 and other.json()["error"]["code"] == "REQUEST_CONFLICT"
    loser = second if won is ra else first
    stale = await api.post(f"{L}/workflows/skill-editor-probe/adoptions", json={**loser, "revision": 2, "requestId": "race-0004"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_PREVIEW"  # the token names the old head
    assert (await api.post(f"{L}/workflows/skill-editor-probe/adoptions/preview", json={**body, "skill": loser["skill"]})
            ).json()["error"]["code"] == "STALE_PREVIEW"
    pv, r = await adopt(api, "skill-editor-probe", loser["skill"], 2, "race-0005")
    assert r.status_code == 201 and r.json()["toRevision"] == 3 and pv["head"] == 2
    assert p2["digest"] != p3["digest"]


async def test_an_adoption_is_refused_with_its_reason_and_stores_nothing(running_app):
    h = await running_app()
    api = h.api
    await two_callers(api)
    await api.post(f"{W}/templates/latency-canvas")
    await api.post(f"{W}/templates/wiki-evidence-review")
    U = f"{L}/workflows/skill-editor-probe/adoptions"

    async def pv(wf: str, sites: list, skill: str) -> dict:
        return (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json={"sites": sites, "skill": skill})).json()

    assert (await pv("skill-editor-probe", [["tune", "compare"]], f"{SKILL}@1"))["error"]["code"] == "NOT_AGENT"
    assert (await pv("latency-canvas", [["tune", "measure"]], f"{SKILL}@1"))["error"]["code"] == "NOT_AGENT"  # a Task
    assert (await pv("skill-editor-probe", [SITE], "nope"))["error"]["code"] == "BAD_REFERENCE"
    assert (await pv("skill-editor-probe", [], f"{SKILL}@1"))["error"]["code"] == "NO_SITE"
    assert (await pv("nope", [SITE], f"{SKILL}@1"))["error"]["code"] == "NO_WORKFLOW"
    same = await pv("skill-editor-probe", [SITE], f"{SKILL}@1")
    assert same["unchanged"] and not same["runnable"] and same["diff"] == []
    for skill in (f"{SKILL}@9", "profile.analyst@1"):  # an unpublished revision, another Skill: no release permits it
        got = await pv("skill-editor-probe", [SITE], skill)
        assert not got["runnable"] and [(d["code"], d["path"]) for d in got["diagnostics"]] == [("no_release", "registry")]
        assert got["diagnostics"][0]["repair"]
        r = await api.post(U, json={"sites": [SITE], "skill": skill, "revision": 1, "token": got["token"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE"
        assert r.json()["error"]["details"]["problems"][0]["code"] == "no_release"
    # schema 2: the release permits one Skill per role, so another revision has no release either
    legacy = await pv("wiki-evidence-review", [["review_loop", "research"]], "wiki.research@2")
    assert [d["code"] for d in legacy["diagnostics"]] == ["no_release"]
    assert (await pv("wiki-evidence-review", [["review_loop", "research"]], "wiki.research@1"))["unchanged"]
    # a token of another preview, and an archived revision
    pub = await publish(api)
    good = await pv("skill-editor-probe", [SITE], pub["skill"])
    r = await api.post(U, json={"sites": [SITE], "skill": pub["skill"], "revision": 1, "token": same["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_PREVIEW"
    assert (await api.post(f"{L}/skills/archive", json={"ref": pub["skill"]})).status_code == 200
    arch = await pv("skill-editor-probe", [SITE], pub["skill"])
    assert not arch["runnable"] and [d["code"] for d in arch["diagnostics"]] == ["archived"]
    r = await api.post(U, json={"sites": [SITE], "skill": pub["skill"], "revision": 1, "token": good["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] in ("STALE_PREVIEW", "NOT_ADOPTABLE")
    for wf in ("skill-editor-probe", "probe-b", "wiki-evidence-review"):
        assert len((await head(api, wf))["revisions"]) == 1
    # a draft that was not forked from a native binding has no role to be published for
    draft = (await api.post(f"{SP}/drafts", json={"kind": "new", "name": "loose-skill", "description": "A loose package."})).json()
    await api.post(f"{SP}/drafts/{draft['id']}/check", json={"snapshot": draft["snapshot"]})
    r = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": draft["snapshot"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NO_TARGET"


# =========================================================================== LIB-03
async def test_lib03_an_archived_pin_resolves_exactly_then_reports_missing_bytes(running_app, settings):
    h = await running_app()
    api = h.api
    await two_callers(api)
    pub = await publish(api)
    _, r = await adopt(api, "skill-editor-probe", pub["skill"], 1)
    assert r.status_code == 201
    run = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert await loaders(api, run["id"]) == {(pub["skill"], pub["digest"])}
    seen = (await api.get(f"{W}/runs/{run['id']}")).json()

    assert (await api.post(f"{L}/skills/archive", json={"ref": pub["skill"]})).json() == {"ref": pub["skill"], "archived": True}
    # hidden from new use by default, listed when asked for
    listed = {i["id"]: i for i in (await api.get(f"{L}?kind=skill")).json()["items"]}
    assert listed[SKILL]["status"] == "revision"  # revision 1 is still current
    revs = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"]
    assert [(x["ref"], x["archived"], x["status"]) for x in revs] == [(f"{SKILL}@1", False, "revision"), (pub["skill"], True, "archived")]
    assert (await api.post(f"{L}/workflows/probe-b/adoptions/preview", json={"sites": [SITE], "skill": pub["skill"]})
            ).json()["diagnostics"][0]["code"] == "archived"
    # the historical run reopens with its exact, verified pin: the same digest, the same bytes
    by_run = await bound(api, "skill-editor-probe", 2, run["id"])
    assert by_run["binding"]["digest"] == pub["digest"] and by_run["binding"]["sourceAccess"] == "readable"
    assert by_run["package"]["identity"]["digest"] == pub["digest"] and not [d for d in by_run["diagnostics"] if d["severity"] == "error"]
    assert (await api.get(f"{W}/runs/{run['id']}")).json() == seen
    again = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert again["status"] == "completed" and await loaders(api, again["id"]) == {(pub["skill"], pub["digest"])}

    # the bytes become unavailable: an explicit missing-pin diagnostic, and nothing is substituted
    shutil.rmtree(settings.state_dir / "skill-library" / "packages" / SKILL / "2")
    gone = await bound(api, "skill-editor-probe", 2, run["id"])
    assert gone["package"] is None and gone["binding"]["sourceAccess"] == "unavailable"
    assert (gone["binding"]["skillRef"], gone["binding"]["digest"]) == (pub["skill"], pub["digest"])  # the pin is still named
    assert [d["code"] for d in gone["diagnostics"] if d["severity"] == "error"] == ["source_unavailable"]
    fork = await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": "skill-editor-probe", "revision": 2,
                                               "nodePath": SITE, "digest": pub["digest"]})
    assert fork.status_code == 409 and fork.json()["error"]["code"] == "source_unavailable"
    rev2 = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"][1]
    assert not rev2["available"] and [d["code"] for d in rev2["diagnostics"]] == ["missing_pin"]
    failed = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert (failed["status"], failed["errorCode"]) == ("failed", "skill_unavailable")
    assert await loaders(api, failed["id"]) == set()  # no model call was made with another revision
    assert (await api.get(f"{W}/runs/{run['id']}")).json() == seen  # what the historical run recorded is unchanged
    # the same after a restart: the release is still registered with its recorded identity
    await h.stop()
    h = await running_app(settings)
    api = h.api
    gone2 = await bound(api, "skill-editor-probe", 2, run["id"])
    assert gone2["binding"]["digest"] == pub["digest"] and gone2["package"] is None
    assert (await bound(api, "probe-b", 1))["binding"]["sourceAccess"] == "readable"


# =========================================================================== LIB-04
async def test_lib04_a_hidden_caller_is_absent_from_every_view_of_the_viewer(running_app):
    h = await running_app()
    api = h.api
    await two_callers(api)
    run_b = (await api.post(f"{W}/probe-b/runs?wait=true", json={"inputs": {"startUs": 100, "goalUs": 70}})).json()
    assert (await api.post(f"{L}/visibility", json={"workflow": "nope", "visibility": "reviewer"})).json()["error"]["code"] == "NO_WORKFLOW"
    r = await api.post(f"{L}/visibility", json={"workflow": "probe-b", "visibility": "reviewer"})
    assert r.status_code == 200, r.text

    urls = [L, f"{L}?kind=workflow", f"{L}/skills/{SKILL}", f"{L}/visibility", W, f"{W}/runs/list",
            f"{W}/skill-editor-probe", f"{W}/skill-editor-probe/export"]
    for url in urls:
        r = await api.get(url)
        assert r.status_code == 200, url
        assert "probe-b" not in r.text and run_b["id"] not in r.text, url
    skill = next(i for i in (await api.get(f"{L}?kind=skill")).json()["items"] if i["id"] == SKILL)
    assert skill["callers"] == 1  # the count does not betray the hidden caller
    rev = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"][0]
    assert [c["workflow"] for c in rev["callers"]] == ["skill-editor-probe"]
    # every route of the hidden workflow and of its runs answers as if it did not exist
    for url in (f"{W}/probe-b", f"{W}/probe-b/export", f"{W}/probe-b/draft", f"{W}/probe-b/mapping", f"{W}/probe-b/values",
                f"{W}/runs/{run_b['id']}", f"{W}/runs/{run_b['id']}/data", f"{W}/runs/{run_b['id']}/replay",
                f"{W}/runs/{run_b['id']}/traces", f"{L}/workflows/probe-b/adoptions",
                f"{SP}/bound?host=local&workflow=probe-b&revision=1&path=tune/measure"):
        r = await api.get(url)
        assert r.status_code == 404, (url, r.status_code)
        assert r.json()["error"]["code"] in ("NO_WORKFLOW", "NO_RUN"), url
    assert (await api.post(f"{W}/probe-b/runs?wait=true", json={})).status_code == 404
    assert (await api.post(f"{L}/workflows/probe-b/adoptions/preview", json={"sites": [SITE], "skill": f"{SKILL}@1"})).status_code == 404
    # the reviewer principal still sees it
    as_rev = (await api.get(f"{L}/skills/{SKILL}?as=reviewer")).json()["revisions"][0]
    assert [c["workflow"] for c in as_rev["callers"]] == ["probe-b", "skill-editor-probe"]
    assert "probe-b" in (await api.get(f"{W}?as=reviewer")).text
    assert (await api.get(f"{W}/probe-b?as=reviewer")).status_code == 200
    assert (await api.get(f"{W}/runs/{run_b['id']}?as=reviewer")).status_code == 200
    assert (await api.get(f"{L}/visibility?as=reviewer")).json()["restricted"] == {"probe-b": "reviewer"}
    # restoring the grant brings it back
    await api.post(f"{L}/visibility", json={"workflow": "probe-b", "visibility": "public"})
    assert (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"][0]["callers"][0]["workflow"] == "probe-b"
    assert (await api.get(f"{W}/probe-b")).status_code == 200


async def test_a_role_shared_by_two_sites_is_adopted_only_when_both_are_selected(running_app):
    """§7.2 step 3: the release that permits the new Skill changes every site of that role, so each one is reviewed."""
    h = await running_app()
    api = h.api
    a, _ = await two_callers(api)
    d = json.loads(json.dumps(dict(a, id="probe-twice")))
    body = d["nodes"]["tune"]
    body["data"] |= {"verified2": {"type": "LatencyUs"}, "saved2": {"type": "DeltaUs"}}
    body["nodes"]["measure"]["next"] = {"done": {"node": "again"}}
    body["nodes"]["again"] = {"kind": "agent", "handler": "fixture.measure_agent", "role": "fixture.analyst",
                              "skill": f"{SKILL}@1", "in": {"baseline": "current", "round": "round"},
                              "out": {"verified": "verified2", "saved": "saved2"}, "next": {"done": {"node": "compare"}}}
    body["nodes"]["compare"]["in"]["left"] = "verified2"
    body["slots"]["baseline"]["feedback"] = {"measure": "verified2"}
    body["publish"] = {k: {"latency": "verified2"} for k in body["publish"]}
    r = await api.post(f"{W}/import", json={"text": json.dumps(d)})
    assert r.status_code in (200, 201), r.text
    pub = await publish(api)
    U = f"{L}/workflows/probe-twice/adoptions"
    one = (await api.post(f"{U}/preview", json={"sites": [SITE], "skill": pub["skill"]})).json()
    assert not one["runnable"] and [x["code"] for x in one["diagnostics"]] == ["shared_role"]
    assert [o["nodePath"] for o in one["otherSites"]] == [["tune", "again"]] and one["otherSites"][0]["to"]["skill"] == pub["skill"]
    r = await api.post(U, json={"sites": [SITE], "skill": pub["skill"], "revision": 1, "token": one["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE"
    assert len((await head(api, "probe-twice"))["revisions"]) == 1
    both = [SITE, ["tune", "again"]]
    pv, r = await adopt(api, "probe-twice", pub["skill"], 1, sites=both)
    assert pv["runnable"] and pv["otherSites"] == [] and r.status_code == 201, r.text
    assert sorted(x["path"] for x in pv["diff"]) == ["/nodes/tune/nodes/again/skill", "/nodes/tune/nodes/measure/skill", "/registry"]
    assert all(not c["changed"] for s in pv["affected"] for c in s["contract"].values()) and len(pv["affected"]) == 2
    run = (await api.post(f"{W}/probe-twice/runs?wait=true", json={"inputs": {"startUs": 100, "goalUs": 70}})).json()
    assert run.get("status") == "completed", (run.get("errorCode"), run.get("error"))
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert {(i["node"], i["skill"], i["loader"]["digest"]) for i in full["invocations"]} == \
        {("tune/measure", pub["skill"], pub["digest"]), ("tune/again", pub["skill"], pub["digest"])}


# =========================================================================== ADP-01 (the schema-2 roles and their tools)
async def test_adp01_one_model_adapter_serves_roles_with_their_own_tool_lists(running_app):
    from conftest import TOKEN

    h = await running_app()
    api = h.api
    await api.post(f"{W}/templates/wiki-evidence-review")
    items = (await api.get(f"{L}?release=reference@4")).json()["items"]
    permitted = {a["role"]: a["tools"] for a in items if a["kind"] == "agent"}
    model = next(m for m in (await api.get(f"{L}?kind=model")).json()["items"] if m["id"] == "host model adapter")
    assert {"reference@4/wiki.write", "reference@4/wiki.final_review"} <= set(model["roles"])  # one profile, several roles
    assert permitted["wiki.write"] == ["skills.load"] and permitted["wiki.final_review"] == ["skills.load", "sources.read"]
    run = (await api.post(f"{W}/wiki-evidence-review/runs?wait=true", json={"fixture": "wiki4-escalation", "autopilot": True})).json()
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    seen = {(i["role"], tuple(i["tools"])) for i in full["invocations"]}
    assert seen == {(role, tuple(permitted[role])) for role, _ in seen} and len(seen) == 4  # the list the model was given
    # the Writer asked for more: every such call is denied and recorded, none is in its manifest
    writer = next(i for i in full["invocations"] if i["role"] == "wiki.write" and any(not a["allowed"] for a in i["authz"]))
    assert {a["tool"] for a in writer["authz"] if not a["allowed"]} == {"skills.load", "roles.invoke"}  # the Review Skill, another role
    for url in (f"{W}/wiki-evidence-review/export", L, f"{W}/registry/manifest?release=reference@4"):
        text = (await api.get(url)).text
        assert TOKEN not in text and h.api.csrf not in text, url
    tool = next(t for t in (await api.get(f"{L}?kind=tool")).json()["items"] if t["id"] == "sources.read")
    assert "reference@4/wiki.write" not in tool["roles"] and "reference@4/wiki.final_review" in tool["roles"]


# =========================================================================== ADP-02 (a model revision lacking a capability)
async def test_adp02_a_model_revision_lacking_a_required_capability_is_marked_and_never_activated(running_app, settings):
    h = await running_app()
    api = h.api
    await two_callers(api)
    wf = "skill-editor-probe"
    pinned = lambda run: run["resolved"]["_nodes"]["tune/measure"]  # noqa: E731
    first = (await api.post(f"{W}/{wf}/runs?wait=true", json={})).json()
    before = pinned((await api.get(f"{W}/runs/{first['id']}")).json())
    assert before["model"] == "scripted@1" and before["modelSettings"]["structuredOutput"] is True
    # the adapter's contract: an unsupported or out-of-range setting is a field-level error and stores nothing
    r = await api.post(f"{L}/models", json={"name": "scripted", "settings": {"temperature": 2, "maxOutputTokens": 0, "apiKey": "sk-x"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "BAD_PROFILE"
    assert [(p["path"], p["code"]) for p in r.json()["error"]["details"]["problems"]] == [
        ("settings.temperature", "unsupported_setting"), ("settings.maxOutputTokens", "bad_setting"),
        ("settings.apiKey", "unsupported_setting")]
    assert (await api.post(f"{L}/models", json={"name": "scripted", "adapter": "gpt"})).json()["error"]["details"]["problems"][0]["path"] == "adapter"
    shown = (await api.get(f"{L}/models/scripted")).json()
    assert [e["ref"] for e in shown["revisions"]] == ["scripted@1"] and shown["revisions"][0]["source"] == "release"
    assert {c["workflow"] for c in shown["revisions"][0]["callers"]} == {wf, "probe-b"}
    # revision 2 lacks structured output, which every Agent leaf requires of its model
    weak = (await api.post(f"{L}/models", json={"name": "scripted", "settings": {"structuredOutput": False}})).json()
    assert (weak["ref"], weak["created"]) == ("scripted@2", True)
    again = (await api.post(f"{L}/models", json={"name": "scripted", "settings": {"structuredOutput": False}})).json()
    assert (again["ref"], again["created"]) == ("scripted@2", False)  # the same settings are not a new revision
    body = {"sites": [SITE], "model": "scripted@2"}
    pv = (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json=body)).json()
    assert not pv["runnable"] and pv["to"] is None and pv["diff"] == []
    assert [(d["code"], d["path"]) for d in pv["diagnostics"]] == [("missing_capability", "/nodes/tune/nodes/measure")]
    site = pv["affected"][0]
    assert (site["compatible"], site["missing"], site["from"]["model"], site["to"]["model"]) == \
        (False, ["structuredOutput"], "scripted@1", "scripted@2")
    assert site["requires"]["structuredOutput"] is True and site["provides"]["structuredOutput"] is False
    # activation is prevented on every path: the commit, the approval of a release, a hand-written registry
    r = await api.post(f"{L}/workflows/{wf}/adoptions", json={**body, "revision": 1, "token": pv["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE"
    assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == ["missing_capability"]
    r = await api.post(f"{L}/models/approve", json={"ref": "scripted@2", "release": "skill-probe@1", "handler": "fixture.measure_agent"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "INCOMPATIBLE_MODEL"
    assert not [k for k in (await api.get(W)).json()["releases"] if k not in ("skill-probe@1",) and k.startswith("skill-probe@")]
    assert [x["revision"] for x in (await head(api, wf))["revisions"]] == [1]
    assert (await api.get(f"{L}/workflows/{wf}/adoptions")).json()["adoptions"] == []
    # the existing revision still runs, on its own profile
    still = (await api.post(f"{W}/{wf}/runs?wait=true", json={})).json()
    assert (still["status"], still["exitReason"]) == ("completed", "target_met")
    assert pinned((await api.get(f"{W}/runs/{still['id']}")).json()) == before

    # a compatible revision with other pinned settings: approved for the role, then adopted at one caller only
    ok = (await api.post(f"{L}/models", json={"name": "scripted", "settings": {"maxOutputTokens": 512}})).json()
    assert ok["ref"] == "scripted@3"
    body = {"sites": [SITE], "model": "scripted@3"}
    pv = (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json=body)).json()
    assert [d["code"] for d in pv["diagnostics"]] == ["no_release"] and pv["affected"][0]["compatible"]
    rel = (await api.post(f"{L}/models/approve", json={"ref": "scripted@3", "release": "skill-probe@1", "handler": "fixture.measure_agent"})).json()
    assert rel["created"] and rel["release"] == "skill-probe@2"
    pv = (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json=body)).json()
    assert pv["runnable"] and pv["diff"] == [{"path": "/registry", "from": "skill-probe@1", "to": "skill-probe@2"}]
    changed = {k for k, v in pv["affected"][0]["contract"].items() if v["changed"]}
    assert changed == {"model"} and pv["affected"][0]["from"]["digest"] == pv["affected"][0]["to"]["digest"]
    for both in ({"sites": [SITE]}, {"sites": [SITE], "skill": f"{SKILL}@1", "model": "scripted@3"}):
        assert (await api.post(f"{L}/workflows/{wf}/adoptions/preview", json=both)).json()["error"]["code"] == "BAD_TARGET"
    r = await api.post(f"{L}/workflows/{wf}/adoptions", json={**body, "revision": 1, "token": pv["token"], "requestId": "model-req-1"})
    assert r.status_code == 201 and (r.json()["toRevision"], r.json()["model"]) == (2, "scripted@3"), r.text
    await h.stop()
    h = await running_app(settings)
    api = h.api
    new = (await api.post(f"{W}/{wf}/runs?wait=true", json={})).json()
    other = (await api.post(f"{W}/probe-b/runs?wait=true", json={"inputs": {"startUs": 100, "goalUs": 70}})).json()
    assert [(x["status"], x["exitReason"]) for x in (new, other)] == [("completed", "target_met")] * 2
    after = pinned((await api.get(f"{W}/runs/{new['id']}")).json())
    assert (after["model"], after["modelSettings"]["maxOutputTokens"], after["skill"]) == ("scripted@3", 512, before["skill"])
    assert pinned((await api.get(f"{W}/runs/{other['id']}")).json()) == before  # the caller that did not adopt
    assert pinned((await api.get(f"{W}/runs/{first['id']}")).json()) == before  # the earlier run keeps its own settings
    shown = {e["ref"]: e for e in (await api.get(f"{L}/models/scripted")).json()["revisions"]}
    assert [c["workflow"] for c in shown["scripted@3"]["callers"]] == [wf] and shown["scripted@2"]["status"] == "unused"
    assert [c["workflow"] for c in shown["scripted@1"]["callers"]] == ["probe-b"] and shown["scripted@2"]["permits"] == []
    # no secret is ever part of a profile: the export and the library carry the settings only
    text = (await api.get(f"{W}/{wf}/export")).text + (await api.get(f"{L}/models/scripted")).text
    assert "sk-x" not in text and "apiKey" not in text


# =========================================================================== fork (a new definition id that keeps its origin)
async def test_fork_copies_a_revision_into_a_draft_under_a_new_id_and_keeps_its_origin(running_app, settings):
    h = await running_app()
    api = h.api
    a, _ = await two_callers(api)
    wf = "skill-editor-probe"
    item = lambda items, wid: next((i for i in items if i["kind"] == "workflow" and i["id"] == wid), None)  # noqa: E731
    for bad, code, status in (("Bad Id", "BAD_ID", 400), ("runs", "BAD_ID", 400), ("probe-b", "ID_TAKEN", 409)):
        r = await api.post(f"{L}/workflows/{wf}/fork", json={"id": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (status, code)
    assert (await api.post(f"{L}/workflows/nope/fork", json={"id": "x"})).json()["error"]["code"] == "NO_REVISION"
    assert (await api.post(f"{L}/workflows/{wf}/fork", json={"id": "x", "revision": 9})).json()["error"]["code"] == "NO_REVISION"
    r = await api.post(f"{L}/workflows/{wf}/fork", json={"id": "probe-fork"})
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["origin"]["workflow"] == wf and made["origin"]["revision"] == 1
    draft = made["draft"]
    assert draft["valid"] and draft["baseRevision"] is None and "revision" not in draft["definition"]
    assert {k: v for k, v in draft["definition"].items() if k != "id"} == {k: v for k, v in a.items() if k not in ("id", "revision")}
    assert (await api.post(f"{L}/workflows/{wf}/fork", json={"id": "probe-fork"})).json()["error"]["code"] == "ID_TAKEN"
    # a fork is a draft: it does not run, it is no caller yet, and the origin is as it was
    assert (await api.post(f"{W}/probe-fork/runs?wait=true", json={})).json()["error"]["code"] == "DRAFT_ONLY"
    got = (await api.get(f"{W}/probe-fork")).json()
    assert got["definition"] is None and got["draft"]["token"] == draft["token"]
    assert [x["revision"] for x in (await head(api, wf))["revisions"]] == [1] and (await head(api, wf))["definition"] == a
    items = (await api.get(L)).json()["items"]
    assert item(items, "probe-fork")["status"] == "draft" and item(items, "probe-fork")["origin"]["workflow"] == wf
    callers = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"][0]["callers"]
    assert {c["workflow"] for c in callers} == {wf, "probe-b"}
    # published, it is revision 1 of its own id, a caller of the same Skill, and it runs
    r = await api.put(f"{W}/probe-fork", json={"definition": draft["definition"], "baseRevision": 0})
    assert r.status_code == 200 and r.json()["definition"]["revision"] == 1, r.text
    run = (await api.post(f"{W}/probe-fork/runs?wait=true", json={"inputs": {"startUs": 100, "goalUs": 70}})).json()
    assert (run["status"], run["exitReason"]) == ("completed", "target_met")
    callers = (await api.get(f"{L}/skills/{SKILL}")).json()["revisions"][0]["callers"]
    assert {c["workflow"] for c in callers} == {wf, "probe-b", "probe-fork"}
    # the origin is kept across a restart, and named only to a principal that may see it
    await h.stop()
    h = await running_app(settings)
    api = h.api
    assert item((await api.get(L)).json()["items"], "probe-fork")["origin"]["revision"] == 1
    assert (await api.post(f"{L}/visibility", json={"workflow": wf, "visibility": "reviewer"})).status_code == 200
    assert "origin" not in item((await api.get(L)).json()["items"], "probe-fork")
    assert item((await api.get(L)).json()["items"], wf) is None
    assert item((await api.get(f"{L}?as=reviewer")).json()["items"], "probe-fork")["origin"]["workflow"] == wf
    assert (await api.post(f"{L}/workflows/{wf}/fork", json={"id": "probe-fork-2"})).status_code == 404  # hidden from the author
    # a deleted fork leaves no origin behind for a later workflow of the same id
    assert (await api.delete(f"{W}/probe-fork")).status_code == 200
    r = await api.post(f"{W}/import", json={"text": json.dumps(dict(a, id="probe-fork"))})
    assert r.status_code in (200, 201), r.text
    assert "origin" not in item((await api.get(f"{L}?as=reviewer")).json()["items"], "probe-fork")


# =========================================================================== ADP-03 (a write without the grant; an isolated sink)
async def test_adp03_a_write_is_denied_without_the_grant_and_the_isolated_sink_records_a_duplicate_once(tmp_path):
    """On the schema-2 engine (reference@4), whose roles have tool manifests: the native releases register no tool."""
    import dataclasses

    import pytest

    from backend.app.db import Database
    from backend.app.workflows import fixtures4 as fx4
    from backend.app.workflows import perf4
    from backend.app.workflows.engine import Engine
    from backend.app.workflows.isolation import Denied, ToolGateway
    from backend.app.workflows.registry import default_releases

    db = Database(tmp_path / "wf.sqlite3")
    db.migrate()
    eng = Engine(db)
    rid = fx4.start_fixture(eng, "perf4", autopilot=False)
    reg, ad = default_releases()["reference@4"], eng.adapters(rid)
    sink = ad.bench.world.data["patches"]  # the fixture's own sink: nothing outside this run's world is written
    args = {"reservationId": "res-1", "planId": "spill", "base": "b0", "diff": "--- a/k.c\n+++ b/k.c\n"}
    gate = lambda role, op="op-1": ToolGateway(role, reg, ad, fx4.inputs_for("perf4"), run_id=rid, op_id=op,  # noqa: E731
                                               binding=f"{role.id}|{role.skill_ref}|implement")
    # the analyst's manifest is read-only: the write is refused at the boundary and nothing reaches the sink
    reader = gate(perf4.PROPOSE_ROLE)
    assert "perf.submit_patch" not in reader.tools and reader.tools == ("skills.load", "perf.read_artifact")
    with pytest.raises(Denied, match="perf.propose may not perf.submit_patch"):
        await reader.call("perf.submit_patch", args)
    assert reader.decisions == [{"role": "perf.propose", "tool": "perf.submit_patch", "args": reader.decisions[0]["args"],
                                 "allowed": False, "reason": "not in the role's tool manifest"}]
    # naming the tool is not enough either: without the sink's resource grant the call is refused
    no_sink = gate(dataclasses.replace(perf4.IMPLEMENT_ROLE, resources=("perf:artifacts",)))
    with pytest.raises(Denied, match="may not reach perf:patches"):
        await no_sink.call("perf.submit_patch", args)
    assert sink == {}
    # the authorized role writes to the isolated sink; the same submission again is the same receipt
    writer = gate(perf4.IMPLEMENT_ROLE)
    first = await writer.call("perf.submit_patch", args)
    again = await writer.call("perf.submit_patch", args)
    assert first == again == {"patchRef": first["patchRef"], "base": "b0"} and list(sink) == [first["patchRef"]]
    info = await ad.bench.patch_info(first["patchRef"])
    assert (info["runId"], info["op"], info["reservationId"], info["binding"]) == (rid, "op-1", "res-1", writer.binding)
    assert [(d["tool"], d["allowed"]) for d in writer.decisions] == [("perf.submit_patch", True)] * 2
    # another logical operation is another effect
    other = await gate(perf4.IMPLEMENT_ROLE, "op-2").call("perf.submit_patch", args)
    assert other["patchRef"] != first["patchRef"] and len(sink) == 2
