"""Acceptance V7 privacy evidence through the API: private markers across roles, Skills, runs, exports and actual
input projections (E13), the composition markers in author previews (CMP-09), reviewer-only canvas data in editor,
mapping and run views (CAN-11), and independent revocation of source, execution and audit access (E15)."""

from __future__ import annotations

import json

from sqlalchemy import select

from backend.app.models import WfData, WfRun
from backend.app.workflows import fixtures_wiki4 as fw
from backend.app.workflows import routes
from backend.app.workflows.native import composition, profile
from test_workflow_library import L, SP, W
from test_workflows_canvas import private, task
from test_workflows_composition import _internal, _optimize_with
from test_workflows_wiki4 import calls, writer_text

WIKI = "wiki-evidence-review"
WIKI_MARKERS = (fw.PRIVATE_MARKER, fw.RESEARCH_MARKER)
MARKERS = (composition.MARKER, composition.TOOL_MARKER)
LEAF = "tune/roundAgent/attempts/build/analyze"
VIEWS = ("", "/invocations", "/data", "/replay", "/traces")
HIDDEN = {"restricted": "reviewer"}


def leaks(text: str, markers=MARKERS) -> list[str]:
    return [m for m in markers if m in text]


async def wiki_run(api) -> str:
    assert (await api.post(f"{W}/templates/{WIKI}")).status_code == 201
    r = await api.post(f"{W}/{WIKI}/runs?wait=true", json={"mode": "fixture", "fixture": "wiki4-private-marker"})
    assert r.status_code == 201 and r.json()["status"] == "completed", r.text
    return r.json()["id"]


async def optimize_run(api, monkeypatch) -> tuple[str, list[dict]]:
    """The optimize fixture whose Analyst also tries a local tool carrying the tool marker (refused at the leaf)."""
    made = composition.make_world

    def probing(name, world_json=None):
        w = made(name, world_json)
        if world_json is None:
            w.data["toolProbe"] = True
        return w
    monkeypatch.setattr(composition, "make_world", probing)
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201
    r = await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})
    assert r.status_code == 201 and r.json()["status"] == "completed", r.text
    runs = (await api.get(f"{W}/runs/list?children=true")).json()["runs"]
    assert {x["workflow"] for x in runs} == {"optimize", "round-cycle", "candidate"}
    return r.json()["id"], runs


def world(h, rid: str) -> dict:
    with h.ctx.db.read() as s:
        return json.loads(s.get(WfRun, rid).world_json)


# =========================================================================== E13 private markers
async def test_e13_wiki_markers_stay_out_of_export_list_invocations_and_the_writer_projection(running_app):
    h = await running_app()
    api = h.api
    rid = await wiki_run(api)
    for url in (f"{W}/{WIKI}/export", f"{W}/runs/list", f"{W}/runs/{rid}/invocations"):
        r = await api.get(url)
        assert r.status_code == 200 and leaks(r.text, WIKI_MARKERS) == [], url
    # the Writer's actual input projection: its invocation input in the run view and its assembled requests
    run = (await api.get(f"{W}/runs/{rid}")).json()
    writer = [i for i in run["invocations"] if i["role"] == "wiki.write"]
    assert writer and leaks(json.dumps([i["input"] for i in writer]), WIKI_MARKERS) == []
    traces = (await api.get(f"{W}/runs/{rid}/traces")).json()["traces"]
    wt = [t for t in traces if t["role"] == "wiki.write"]
    assert wt and leaks(json.dumps([t["requests"] for t in wt]), WIKI_MARKERS) == []
    assert leaks(writer_text(h.ctx.db, rid), WIKI_MARKERS) == []
    # present where it belongs: the source reviewer's own reply carries its private rationale
    sr = calls(h.ctx.db, rid, "wiki.source_review")
    assert fw.PRIVATE_MARKER in json.dumps(sr[0]["replies"])


async def test_e13_the_author_view_of_a_schema2_run_and_its_traces_holds_no_role_private_marker(running_app):
    h = await running_app()
    api = h.api
    rid = await wiki_run(api)
    # the host's whole view (and the reviewer's) keeps the audit record: the reviewer's note and the researcher's query
    for q in ("", "?as=reviewer"):
        run = (await api.get(f"{W}/runs/{rid}{q}")).json()
        assert all(fw.PRIVATE_MARKER in d["reason"] for d in run["state"]["sourceDecisions"])
        assert fw.RESEARCH_MARKER in json.dumps([i["authz"] for i in run["invocations"]])
        tr = await api.get(f"{W}/runs/{rid}/traces{q}")
        assert tr.status_code == 200 and leaks(tr.text, WIKI_MARKERS) == list(WIKI_MARKERS)
    # the author's view: the same decisions, statuses and tool decisions, without the role-private values
    whole = (await api.get(f"{W}/runs/{rid}")).json()
    run = (await api.get(f"{W}/runs/{rid}?as=author")).json()
    assert leaks(json.dumps(run), WIKI_MARKERS) == [] and run["viewer"] == "author"
    assert [(d["evidence"], d["decision"], d["reason"]) for d in run["state"]["sourceDecisions"]] == \
        [(d["evidence"], d["decision"], "restricted") for d in whole["state"]["sourceDecisions"]]
    assert [[(a["tool"], a["allowed"]) for a in i["authz"]] for i in run["invocations"]] == \
        [[(a["tool"], a["allowed"]) for a in i["authz"]] for i in whole["invocations"]]
    assert (run["status"], run["output"], run["state"]["claimDecisions"] == whole["state"]["claimDecisions"]) == \
        (whole["status"], whole["output"], True)
    tr = (await api.get(f"{W}/runs/{rid}/traces?as=author")).json()
    assert leaks(json.dumps(tr), WIKI_MARKERS) == [] and tr["viewer"] == "author"
    assert [t["invocation"] for t in tr["traces"]] == [t["invocation"] for t in
                                                      (await api.get(f"{W}/runs/{rid}/traces")).json()["traces"]]
    assert all(t["content"] == "restricted" and t["requests"] >= 1 for t in tr["traces"])
    assert (await api.get(f"{W}/runs/{rid}?as=nobody")).json()["error"]["code"] == "BAD_VIEWER"
    for url in (f"{W}/runs/{rid}/data", f"{W}/runs/{rid}/replay"):  # native-only views
        r = await api.get(url)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "NOT_NATIVE"), url


async def test_e13_composition_markers_are_absent_from_every_run_view_and_export_but_reach_their_leaf(running_app, monkeypatch):
    h = await running_app()
    api = h.api
    rid, runs = await optimize_run(api, monkeypatch)
    for wf in ("optimize", "round-cycle", "candidate"):
        r = await api.get(f"{W}/{wf}/export")
        assert r.status_code == 200 and leaks(r.text) == [], wf
    r = await api.get(f"{W}/runs/list?children=true")
    assert leaks(r.text) == []
    for x in runs:
        for who in ("author", "reviewer"):
            for v in VIEWS:
                r = await api.get(f"{W}/runs/{x['id']}{v}?as={who}")
                assert r.status_code == 200 and leaks(r.text) == [], (x["workflow"], v, who)
    # the actual input projections: the Analyst's tool call was refused at its leaf, the sibling Engineer never had
    # the Skill text; the Analyst's own activations did
    for x in (x for x in runs if x["workflow"] == "candidate"):
        d = (await api.get(f"{W}/runs/{x['id']}/data")).json()
        assert leaks(json.dumps([i["input"] for i in d["invocations"]])) == []
        inv = (await api.get(f"{W}/runs/{x['id']}")).json()["invocations"]
        assert [i["authz"] for i in inv if i["role"] == "demo.analyst"] == \
            [[{"tool": "private.read", "allowed": False, "reason": "not granted to the leaf"}]]
    assert world(h, rid)["markerSeen"] == [["demo.analyze", True], ["demo.implement", False]] * 3
    # the author may read the bound Skill source itself (the authorized place of the Skill marker)
    src = await api.get(f"{SP}/bound/file?host=local&workflow=candidate&revision=1&path=analyze&file=SKILL.md")
    assert src.status_code == 200 and composition.MARKER in src.text and composition.TOOL_MARKER not in src.text


# =========================================================================== CMP-09 author previews
async def test_cmp09_author_previews_and_the_bound_skill_view_carry_no_marker(running_app, monkeypatch):
    h = await running_app()
    api = h.api
    rid, runs = await optimize_run(api, monkeypatch)
    cand = [x["id"] for x in runs if x["workflow"] == "candidate"]
    gets = [f"{W}/{wf}/{p}" for wf in ("optimize", "round-cycle", "candidate") for p in ("mapping", "values")]
    gets += [f"{L}/workflows/{wf}/interface" for wf in ("optimize", "round-cycle", "candidate")]
    gets += [f"{SP}/bound?host=local&workflow=optimize&revision=1&path={LEAF}",
             f"{SP}/bound?host=local&run={rid}&path={LEAF}",
             f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze",
             f"{W}/runs/{cand[0]}/data?as=author", f"{W}/runs/{cand[0]}/compare/{cand[-1]}?as=author"]
    for url in gets:
        r = await api.get(url)
        assert r.status_code == 200 and leaks(r.text) == [], url
    b = (await api.get(f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze")).json()["binding"]
    assert (b["role"], b["skillRef"], b["sourceAccess"]) == ("demo.analyst", "demo.analyst@1", "readable")
    posts = [(f"{L}/workflows/optimize/implementation/preview",
              {"site": ["tune", "roundAgent"], "workflow": {"id": "round-cycle", "revision": 1}}),
             (f"{L}/workflows/candidate/extract/preview", {"nodes": ["analyze", "implement"], "id": "cc"})]
    for url, body in posts:
        r = await api.post(url, json=body)
        assert r.status_code == 200 and leaks(r.text) == [], url
    # the mapping preview of an Agent consumer: there is no projection to show, and the refusal names no content
    r = await api.post(f"{W}/candidate/preview?as=author", json={"consumer": "analyze.base"})
    assert r.json()["error"]["code"] == "NO_PROJECTION" and leaks(r.text) == []
    # adoption preview of a new Analyst Skill revision (its source still carries the marker)
    draft = (await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": "candidate", "revision": 1,
                                                  "nodePath": ["analyze"], "digest": b["digest"]})).json()
    text = (await api.get(f"{SP}/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    assert composition.MARKER in text
    snap = (await api.post(f"{SP}/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + "\nBe brief.\n"}]})).json()["snapshot"]
    assert (await api.post(f"{SP}/drafts/{draft['id']}/check", json={"snapshot": snap})).json()["ok"]
    pub = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": snap})
    assert pub.status_code == 201, pub.text
    pv = await api.post(f"{L}/workflows/candidate/adoptions/preview", json={"sites": [["analyze"]], "skill": pub.json()["skill"]})
    assert pv.status_code == 200 and pv.json()["skill"] == "demo.analyst@2" and leaks(pv.text) == []
    # exporting an internal child value through the caller's mapping is refused, without content in the diagnostic
    r = await api.post(f"{W}/validate", json={"definition": _optimize_with(_internal)})
    assert not r.json()["valid"] and "unknown_port" in {e["code"] for e in r.json()["errors"]} and leaks(r.text) == []


# =========================================================================== CAN-11 reviewer-only canvas data
def _variant(target: str) -> dict:
    d = private()
    d["nodes"]["compare"]["next"]["done"] = {"node": target}
    if target == "write":
        d["data"]["draft"] = {"type": "LatencyUs"}
        d["nodes"]["write"] = task("lab.write", {"note": "note"}, {"result": "draft"}, "done")
    elif target == "notify":
        d["data"]["shown"] = {"type": "LatencyUs"}
        d["nodes"]["notify"] = task("lab.notify", {"flag": "met", "latency": "latency"}, {"result": "shown"}, "done")
    else:
        d["data"]["sel"] = {"type": "Case"}
        d["nodes"]["route"] = {"kind": "branch", "in": {"selector": "met"}, "out": {"selected": "sel"},
                               "next": {"true": {"node": "done"}, "false": {"node": "done"}}}
    return d


async def test_can11_editor_validation_and_import_refuse_both_transfers(running_app):
    h = await running_app()
    api = h.api
    expect = {"write": ("nodes.write.in.note", "restricted_transfer"),
              "notify": ("nodes.notify.in.flag", "restricted_transfer"),
              "route": ("nodes.route.in.selector", "restricted_disclosure")}
    for target, (path, code) in expect.items():
        d = _variant(target)
        r = (await api.post(f"{W}/validate", json={"definition": d})).json()
        assert not r["valid"] and (path, code) in {(e["path"], e["code"]) for e in r["errors"]}, target
        imp = await api.post(f"{W}/import", json={"text": json.dumps(dict(d, id=f"lab-{target}"))})
        assert imp.status_code >= 400, (target, imp.text)
        assert (await api.get(f"{W}/lab-{target}")).status_code == 404


async def test_can11_run_views_keep_value_case_and_lineage_digest_from_the_author(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/import", json={"text": json.dumps(private())})).status_code == 201
    a = (await api.post(f"{W}/lab/runs?wait=true", json={"inputs": {"latencyUs": 72, "goalUs": 70}})).json()
    b = (await api.post(f"{W}/lab/runs?wait=true", json={"inputs": {"latencyUs": 60, "goalUs": 70}})).json()
    assert a["status"] == b["status"] == "completed"
    with h.ctx.db.read() as s:
        met = {r.run_id: r.sha256 for r in s.scalars(select(WfData).where(WfData.data_id == "met"))}
    assert len(set(met.values())) == 2  # false in a, true in b
    for url in (f"{W}/runs/{a['id']}", f"{W}/runs/{a['id']}/data", f"{W}/runs/{a['id']}/replay",
                f"{W}/runs/{a['id']}/traces", f"{W}/runs/{a['id']}/invocations", f"{W}/runs/{a['id']}/compare/{b['id']}"):
        r = await api.get(url + "?as=author")
        assert r.status_code == 200 and not [x for x in met.values() if x in r.text], url
    data = {v["data"]: v for v in (await api.get(f"{W}/runs/{a['id']}/data?as=author")).json()["versions"]}
    assert data["latency"]["value"] == 72 and data["goal"]["value"] == 70
    assert all(data[k]["value"] == HIDDEN and data[k]["reduced"] for k in ("note", "met"))
    rp = (await api.get(f"{W}/runs/{a['id']}/replay?as=author")).json()["nodes"]["compare"]
    assert rp["inputs"]["left"]["value"] == HIDDEN and rp["outputs"]["value"]["value"] == HIDDEN
    assert rp["inputs"]["right"]["value"] == 70
    # the transition log names versions only: no digest and no "note lte goal" result of the Decision
    run = (await api.get(f"{W}/runs/{a['id']}?as=author")).json()
    cmp_ = [t for t in run["transitions"] if t.get("node") == "compare"]
    assert cmp_ and all(not t["note"] and "sha256" not in t["decision"]["outputs"]["value"] for t in cmp_)
    # comparing two runs: a difference only in hidden content (the case taken) is not reported to the author
    by = {x["data"]: x for x in (await api.get(f"{W}/runs/{a['id']}/compare/{b['id']}?as=author")).json()["data"]}
    assert by["latency"]["same"] is False and by["note"]["same"] is True and by["met"]["same"] is True
    # the reviewer sees all of it
    full = {v["data"]: v for v in (await api.get(f"{W}/runs/{a['id']}/data?as=reviewer")).json()["versions"]}
    assert full["note"]["value"] == 72 and full["met"]["value"] is False and full["met"]["sha256"] == met[a["id"]]
    rv = {x["data"]: x for x in (await api.get(f"{W}/runs/{a['id']}/compare/{b['id']}?as=reviewer")).json()["data"]}
    assert rv["note"]["same"] is False and rv["met"]["same"] is False


async def test_can11_mapping_and_value_previews_keep_a_reviewer_field_from_the_author(running_app):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    wf = f"{W}/{profile.WORKFLOW}"
    v = (await api.post(f"{wf}/values", json={"name": "profile", "fixture": "profile-initial"})).json()
    secret = ("fixture/trace-7", "test-trace-7")
    assert v["value"]["trace"] == HIDDEN and not [x for x in secret if x in json.dumps(v)]
    m = await api.get(f"{wf}/mapping")
    c = {x["consumer"]: x for x in m.json()["consumers"]}["analyze.profile"]
    assert {f["id"]: f["visibility"] for f in c["fields"]}["trace"] == "reviewer" and not [x for x in secret if x in m.text]
    for who in ("author", "reviewer"):
        vals = await api.get(f"{wf}/values?as={who}")
        assert (secret[0] in vals.text) is (who == "reviewer"), who
        pv = await api.post(f"{wf}/preview?as={who}", json={"consumer": "analyze.profile", "valueId": v["id"]})
        assert pv.json()["ok"] and "trace" not in pv.json()["value"] and not [x for x in secret if x in pv.text], who
        leak = await api.post(f"{wf}/preview?as={who}", json={"consumer": "analyze.profile", "include": ["latencyUs", "trace"],
                                                             "valueId": v["id"]})
        assert not leak.json()["ok"] and leak.json()["value"] is None and not [x for x in secret if x in leak.text], who


# =========================================================================== E15 independent revocation
async def test_e15_execution_revocation_leaves_source_and_audit_readable(running_app, monkeypatch):
    h = await running_app()
    api = h.api
    rid, runs = await optimize_run(api, monkeypatch)
    cand = next(x["id"] for x in runs if x["workflow"] == "candidate")
    routes.engine(h.ctx).revoked["demo.analyst"] = {"*"}  # in-process host policy only: no API sets it
    r = (await api.post(f"{W}/optimize/runs?wait=true", json={"fixture": "optimize-default"})).json()
    assert (r["status"], r["exitReason"]) == ("failed", "access_denied"), r
    src = await api.get(f"{SP}/bound/file?host=local&workflow=candidate&revision=1&path=analyze&file=SKILL.md")
    assert src.status_code == 200 and composition.MARKER in src.text
    assert (await api.get(f"{W}/runs/{cand}/traces")).json()["traces"]
    b = (await api.get(f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze")).json()["binding"]
    assert b["sourceAccess"] == "readable"


async def test_e15_source_execution_and_audit_are_revoked_independently_and_checked_on_every_operation(
        running_app, monkeypatch):
    h = await running_app()
    api = h.api
    rid, runs = await optimize_run(api, monkeypatch)
    cand = next(x["id"] for x in runs if x["workflow"] == "candidate")
    B = f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze"
    F = f"{SP}/bound/file?host=local&workflow=candidate&revision=1&path=analyze&file=SKILL.md"
    digest = (await api.get(B)).json()["binding"]["digest"]
    fork = {"kind": "bound", "host": "local", "workflow": "candidate", "revision": 1, "nodePath": ["analyze"],
            "digest": digest}

    async def access(privilege: str, granted: bool, principal: str = "author") -> dict:
        r = await api.post(f"{L}/access", json={"workflow": "candidate", "principal": principal,
                                                "privilege": privilege, "granted": granted})
        assert r.status_code == 200, r.text
        return r.json()["revoked"]

    async def source_ok(as_: str = "") -> bool:
        q = f"&as={as_}" if as_ else ""
        b = (await api.get(B + q)).json()
        f = await api.get(F + q)
        if b["binding"]["sourceAccess"] == "readable":
            assert b["package"] and f.status_code == 200 and composition.MARKER in f.text
            return True
        assert b["binding"]["sourceAccess"] == "denied" and b["package"] is None and b["binding"]["digest"] == digest
        assert (f.status_code, f.json()["error"]["code"]) == (403, "source_denied") and not leaks(f.text)
        d = await api.post(f"{SP}/drafts" + (f"?as={as_}" if as_ else ""), json=fork)
        assert (d.status_code, d.json()["error"]["code"]) == (403, "source_denied") and not leaks(d.text)
        return False

    async def execution_ok(as_: str = "") -> bool:
        q = f"&as={as_}" if as_ else ""
        r = await api.post(f"{W}/optimize/runs?wait=true{q}", json={"fixture": "optimize-default"})
        if r.status_code == 201:
            assert r.json()["status"] == "completed", r.text
            return True
        assert (r.status_code, r.json()["error"]["code"]) == (409, "CHILD_NOT_ACCESSIBLE"), r.text
        direct = await api.post(f"{W}/candidate/runs?wait=true{q}", json={"fixture": "candidate-default"})
        assert (direct.status_code, direct.json()["error"]["code"]) == (403, "EXECUTION_DENIED"), direct.text
        return False

    async def audit_ok(as_: str = "") -> bool:
        t = await api.get(f"{W}/runs/{cand}/traces" + (f"?as={as_}" if as_ else ""))
        assert (await api.get(f"{W}/runs/{cand}")).status_code == 200  # the run itself is not audit material
        if t.status_code == 200:
            return bool(t.json()["traces"])
        assert (t.status_code, t.json()["error"]["code"]) == (403, "AUDIT_DENIED") and not leaks(t.text)
        return False

    async def state(as_: str = "") -> tuple[bool, bool, bool]:
        return await source_ok(as_), await execution_ok(as_), await audit_ok(as_)

    assert await state() == (True, True, True)
    # each privilege alone: the other two are untouched, for the author and for the reviewer
    for i, privilege in enumerate(("source", "execution", "audit")):
        assert await access(privilege, False) == {privilege: ["author"]}
        want = tuple(j != i for j in range(3))
        assert await state() == want, privilege
        assert await state("reviewer") == (True, True, True), privilege
        assert (await api.get(f"{L}/access")).json()["revoked"] == {"candidate": {privilege: ["author"]}}
        assert await access(privilege, True) == {}
    assert await state() == (True, True, True)
    assert (await api.get(f"{L}/access")).json()["revoked"] == {}
    bad = await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "adopt",
                                              "granted": False})
    assert bad.status_code == 400


async def test_e15_an_execution_revoked_while_a_caller_waits_stops_it_at_the_next_hop(running_app):
    from test_workflows_composition import copy_child, held

    h = await running_app()
    api = h.api
    eng = routes.engine(h.ctx)
    for d in (copy_child(), held("copy-child")):
        assert (await api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
    run = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-1"},
                                                            "autopilot": False})).json()
    assert run["status"] == "waiting", run
    r = await api.post(f"{L}/access", json={"workflow": "copy-child", "principal": "author", "privilege": "execution",
                                            "granted": False})
    assert r.status_code == 200
    await eng.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, eng.load(run["id"]).channel)
    got = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert (got["status"], got["exitReason"]) == ("failed", "access_denied"), got
    # only execution was revoked: the caller's run and its traces stay readable, and granting it again lets it run
    assert (await api.get(f"{W}/runs/{run['id']}/traces")).status_code == 200
    assert (await api.get(f"{L}/access")).json()["revoked"] == {"copy-child": {"execution": ["author"]}}
    r = await api.post(f"{L}/access", json={"workflow": "copy-child", "principal": "author", "privilege": "execution",
                                            "granted": True})
    assert r.json()["revoked"] == {}
    again = (await api.post(f"{W}/copy-child/runs?wait=true", json={"inputs": {"latencyUs": 5}})).json()
    assert again["status"] == "completed", again


async def test_e15_a_revoked_source_closes_the_drafts_made_from_it_and_the_forks_of_its_workflow(
    running_app, monkeypatch, tmp_path
):
    h = await running_app()
    api = h.api
    await optimize_run(api, monkeypatch)
    b = (await api.get(f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze")).json()
    made = await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": "candidate", "revision": 1,
                                                "nodePath": ["analyze"], "digest": b["binding"]["digest"]})
    assert made.status_code == 201, made.text
    draft = made.json()
    did, token, snap = draft["id"], draft["token"], draft["tree"]["snapshot"]
    assert (await api.post(f"{L}/workflows/candidate/fork", json={"id": "cand-copy"})).status_code == 201
    pub = await api.put(f"{W}/cand-copy", json={"definition": {**(await api.get(f"{W}/cand-copy/draft")).json()["definition"]},
                                                "baseRevision": 0})
    assert pub.status_code in (200, 201), pub.text
    D = f"{SP}/drafts/{did}"
    target = tmp_path / "never.zip"
    # Make the snapshot exportable before revoking access, since /check will also be denied.
    assert (await api.post(f"{D}/check", json={"snapshot": snap})).json()["ok"]

    def ops(q: str) -> list:
        sep = "&" if q else "?"
        return [("get", f"{D}{q}", None), ("get", f"{D}/file{q}{sep}path=SKILL.md", None),
                ("get", f"{D}/archive{q}{sep}snapshot={snap}", None),
                ("post", f"{D}/working{q}", {"ops": []}), ("post", f"{D}/save{q}", {"token": token, "ops": []}),
                ("post", f"{D}/fork{q}", {"ops": []}), ("post", f"{D}/check{q}", {"snapshot": snap}),
                ("post", f"{D}/export{q}", {"snapshot": snap, "format": "zip", "target": str(target)}),
                ("get", f"{SP}/bound/file?host=local&workflow=cand-copy&revision=1&path=analyze&file=SKILL.md"
                        + (f"&as={q[4:]}" if q else ""), None)]

    async def codes(q: str) -> list:
        out = []
        for m, url, body in ops(q):
            r = await (api.get(url) if m == "get" else api.post(url, json=body))
            out.append(r.status_code if r.status_code != 403 else r.json()["error"]["code"])
            assert not leaks(r.text) or r.status_code == 200, url
        return out

    assert (await api.get(f"{D}/file?path=SKILL.md")).status_code == 200
    r = await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "source",
                                            "granted": False})
    assert r.status_code == 200
    for q in ("", "?as=author"):  # reopen, read, work on, save, fork, check, export, archive; the fork of the workflow
        assert await codes(q) == ["source_denied"] * 9, q
    assert (await api.get(f"{D}/file?path=SKILL.md&as=reviewer")).status_code == 200  # only the author's was revoked
    assert not target.exists()
    # granting it again opens the draft as it was; discarding it is always possible
    await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "source",
                                        "granted": True})
    got = await api.get(f"{D}/file?path=SKILL.md")
    assert got.status_code == 200 and composition.MARKER in got.text
    await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "source",
                                        "granted": False})
    assert (await api.delete(D)).status_code in (200, 204)
    assert did not in [x["id"] for x in (await api.get(f"{SP}/drafts")).json()["drafts"]]


async def test_e15_a_revoked_source_refuses_publishing_the_drafts_made_from_it_and_writes_nothing(running_app, monkeypatch):
    from test_skill_verification import fingerprint

    h = await running_app()
    api = h.api
    await optimize_run(api, monkeypatch)
    b = (await api.get(f"{SP}/bound?host=local&workflow=candidate&revision=1&path=analyze")).json()
    draft = (await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": "candidate", "revision": 1,
                                                  "nodePath": ["analyze"], "digest": b["binding"]["digest"]})).json()
    D = f"{SP}/drafts/{draft['id']}"
    text = (await api.get(f"{D}/file?path=SKILL.md")).json()["text"]
    edit = [{"op": "replace", "path": "SKILL.md", "content": text + "\nOne more line.\n"}]
    snap = (await api.post(f"{D}/save", json={"token": draft["token"], "ops": edit})).json()["snapshot"]
    fork = await api.post(f"{D}/fork", json={"ops": [{"op": "replace", "path": "SKILL.md", "content": text + "\nForked.\n"}]})
    assert fork.status_code == 201, fork.text
    fork = fork.json()
    for d, sid in ((draft["id"], snap), (fork["id"], fork["snapshot"])):
        assert (await api.post(f"{SP}/drafts/{d}/check", json={"snapshot": sid})).json()["ok"]
    # a publication with a request id, made while the source was readable: replaying it later is refused too
    first = await api.post(f"{L}/skills/publish", json={"draft": fork["id"], "snapshot": fork["snapshot"],
                                                         "requestId": "pub-before-revoke"})
    assert first.status_code == 201 and first.json()["created"], first.text
    lib = (await api.get(f"{L}/skills/demo.analyst")).json()

    r = await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "source",
                                            "granted": False})
    assert r.status_code == 200
    before = fingerprint(h)
    for q in ("", "?as=author"):
        for body in ({"draft": draft["id"], "snapshot": snap}, {"draft": draft["id"], "snapshot": snap, "requestId": f"publish{q[4:]}-1"},
                     {"draft": fork["id"], "snapshot": fork["snapshot"]},
                     {"draft": fork["id"], "snapshot": fork["snapshot"], "requestId": "pub-before-revoke"}):
            r = await api.post(f"{L}/skills/publish{q}", json=body)
            assert (r.status_code, r.json()["error"]["code"]) == (403, "source_denied"), (q, body, r.text)
            assert not leaks(r.text)
    # nothing written: no revision, no release, no publication record
    assert fingerprint(h) == before
    assert (await api.get(f"{L}/skills/demo.analyst")).json() == lib
    for rid in ("publish-1", "publishauthor-1"):
        assert (await api.get(f"{L}/skills/publications/{rid}")).status_code == 404
    # another principal keeps its privilege, and granting it again lets the author publish
    await api.post(f"{L}/access", json={"workflow": "candidate", "principal": "author", "privilege": "source",
                                        "granted": True})
    again = await api.post(f"{L}/skills/publish?as=author", json={"draft": draft["id"], "snapshot": snap})
    assert again.status_code == 201 and again.json()["created"], again.text
    assert again.json()["skill"] == "demo.analyst@3" and first.json()["skill"] == "demo.analyst@2"


async def test_run03_e15_an_execution_revoked_during_a_wait_is_checked_again_and_the_next_action_never_runs(running_app):
    from test_workflows_composition import copy_child, held

    h = await running_app()
    api = h.api
    for d in (copy_child(), held("copy-child")):
        assert (await api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
    run = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-1"},
                                                            "autopilot": False})).json()
    assert run["status"] == "waiting", run
    rid = run["id"]
    r = await api.post(f"{L}/access", json={"workflow": "held", "principal": "author", "privilege": "execution",
                                            "granted": False})
    assert r.status_code == 200
    # the wait ends (its timeout, through the fixture's clock control): the resume checks the policy again
    moved = await api.post(f"{W}/runs/{rid}/fixture", json={"action": "advance_clock", "seconds": 3601})
    assert moved.status_code == 200, moved.text
    assert (await api.get(f"{W}/runs/{rid}")).json()["status"] == "running"  # resumed, not yet driven (no autopilot)
    assert (await api.post(f"{W}/runs/{rid}/fixture", json={"action": "continue"})).status_code == 200
    got = (await api.get(f"{W}/runs/{rid}")).json()
    assert (got["status"], got["exitReason"]) == ("failed", "access_denied"), got
    # the revoked action (the call of copy-child after the wait) never ran: no child run, no transition into it
    assert [(t["kind"], t["node"]) for t in got["transitions"]][-2:] == [("timeout", "hold"), ("fail", "call")], got
    assert "revoked" in got["transitions"][-1]["note"]
    assert (await api.get(f"{W}/runs/list?workflow=copy-child")).json()["runs"] == []
    assert (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-2"}})).status_code == 403
