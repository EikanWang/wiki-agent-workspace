"""Acceptance evidence for requirements V7 (acceptance/Skills.md E01, E10, E11, E18, E29, E30): the package round trip
keeps comments byte for byte, binding resolution refuses what the release does not bind, schema 1 refuses ambiguous
bindings, an adoption binds only a release that differs in that one binding, a layout change keeps a reviewed preview
and an executable one does not, and a rollback keeps unrelated edits and refuses a revoked or incompatible target."""

from __future__ import annotations

import base64
import copy
import dataclasses
import io
import json
import os
import zipfile
from pathlib import Path

from backend.app.db import new_id
from backend.app.models import WfDefinition, WfRun
from backend.app.workflows import fixtures as fx
from backend.app.workflows.library import SkillLibrary
from backend.app.workflows.native.registry import Port
from backend.app.workflows.routes import engine

from test_workflow_library import L, SITE, SKILL, SP, W, adopt, bound, head, loaders, publish, two_callers

BOUND = f"{SP}/bound"
WIKI = "wiki-evidence-review"
RESEARCH = "review_loop/research"


def q(wf: str, rev: int, path: str, run: str | None = None) -> str:
    return f"{BOUND}?host=local&workflow={wf}&revision={rev}&path={path}" + (f"&run={run}" if run else "")


def errors(got: dict) -> list[str]:
    return [d["code"] for d in got["diagnostics"] if d["severity"] == "error"]


def store_revision(h, d: dict) -> None:
    """A stored revision the editor would refuse (the resolver must not trust what the validator checked)."""
    with h.ctx.db.write() as s:
        s.add(WfDefinition(id=new_id(), wf_id=d["id"], revision=d["revision"], title=d.get("title"),
                           definition_json=json.dumps(d), source="import"))


def research(d: dict) -> dict:
    return d["nodes"]["review_loop"]["nodes"]["research"]


# =========================================================================== E10
async def test_e10_save_refuses_a_wrong_role_handler_or_extra_skill_naming_the_node(running_app):
    api = (await running_app()).api
    d = (await api.post(f"{W}/templates/{WIKI}")).json()["definition"]
    cases = {"role": ({"role": "wiki.write"}, ".role"),
             "handler": ({"handler": "wiki.write"}, ".role"),  # wiki.write binds another role and Skill
             "skill": ({"skill": "wiki.write@2"}, ".skill"),  # a Skill the role does not bind
             "pin": ({"skill": "wiki.research@9"}, ".skill")}  # a revision no release has
    for name, (change, suffix) in cases.items():
        x = copy.deepcopy(d)
        x["id"] = f"e10-{name}"
        research(x).update(change)
        r = await api.post(f"{W}/import", json={"text": json.dumps(x)})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_DEFINITION", (name, r.text)
        probs = r.json()["error"]["details"]["problems"]
        assert any(p["node"] == "review_loop.research" and p["path"] == f"nodes.review_loop.nodes.research{suffix}"
                   for p in probs), (name, probs)
        assert (await api.get(f"{W}/e10-{name}")).status_code == 404  # nothing was stored


async def test_e10_resolution_rejects_a_wrong_role_handler_or_extra_skill_and_substitutes_nothing(running_app):
    h = await running_app()
    api = h.api
    d = (await api.post(f"{W}/templates/{WIKI}")).json()["definition"]
    good = (await api.get(q(WIKI, 4, RESEARCH))).json()
    assert good["binding"]["skillRef"] == "wiki.research@1" and errors(good) == [] and good["package"]
    cases = {5: ({"role": "wiki.write"}, "binding_mismatch"),
             6: ({"handler": "wiki.write"}, "binding_mismatch"),  # a real handler of another role
             7: ({"skill": "wiki.write@2"}, "binding_mismatch"),  # an extra Skill: another role's
             8: ({"skill": "wiki.research@9"}, "binding_mismatch"),  # a revision the role does not bind
             9: ({"handler": "wiki.nope"}, "release_missing")}
    for rev, (change, code) in cases.items():
        x = dict(copy.deepcopy(d), revision=rev)
        research(x).update(change)
        store_revision(h, x)
        got = (await api.get(q(WIKI, rev, RESEARCH))).json()
        assert errors(got) == [code], (rev, got["diagnostics"])
        assert got["package"] is None and got["binding"]["digest"] is None and got["binding"]["sourceAccess"] == "unavailable"
        f = await api.get(q(WIKI, rev, RESEARCH).replace("/bound?", "/bound/file?") + "&file=SKILL.md")
        assert f.status_code == 409 and f.json()["error"]["code"] == "source_unavailable", rev
        fork = await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": WIKI, "revision": rev,
                                                    "nodePath": RESEARCH.split("/"), "digest": good["binding"]["digest"]})
        assert fork.status_code == 409 and fork.json()["error"]["code"] == "digest_mismatch", rev
    assert (await api.get(f"{SP}/drafts")).json()["drafts"] == []
    assert (await api.get(q(WIKI, 4, RESEARCH))).json() == good  # the valid revision resolves as before


async def test_e10_an_unverifiable_run_pin_is_reported_and_never_opened(running_app):
    h = await running_app()
    api = h.api
    await api.post(f"{W}/templates/{WIKI}")
    await two_callers(api)
    legacy = (await api.post(f"{W}/{WIKI}/runs?wait=true", json={"mode": "fixture", "fixture": "wiki4", "autopilot": True})).json()
    native = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    cur_l = (await api.get(q(WIKI, 4, RESEARCH, legacy["id"]))).json()
    cur_n = (await bound(api, "skill-editor-probe", 1, native["id"]))
    assert errors(cur_l) == [] == errors(cur_n) and cur_l["package"] and cur_n["package"]
    forged = "0" * 64
    with h.ctx.db.write() as s:
        r = s.get(WfRun, legacy["id"])
        pins = json.loads(r.resolved_json)
        pins["wiki.research"]["skill_sha256"] = forged
        r.resolved_json = json.dumps(pins)
        r = s.get(WfRun, native["id"])
        pins = json.loads(r.resolved_json)
        pins["_packages"][f"{SKILL}@1"]["digest"] = "sha256:" + forged
        r.resolved_json = json.dumps(pins)
    for wf, rev, path, rid, cur in ((WIKI, 4, RESEARCH, legacy["id"], cur_l),
                                    ("skill-editor-probe", 1, "tune/measure", native["id"], cur_n)):
        got = (await api.get(q(wf, rev, path, rid))).json()
        assert errors(got) == ["pin_mismatch"] and got["package"] is None, got["diagnostics"]
        assert got["binding"]["digest"] == "sha256:" + forged  # the pin is named; the current bytes are not substituted
        body = {"kind": "bound", "host": "local", "workflow": wf, "revision": rev, "run": rid, "nodePath": path.split("/")}
        bad = await api.post(f"{SP}/drafts", json=dict(body, digest=cur["binding"]["digest"]))
        assert bad.status_code == 409 and bad.json()["error"]["code"] == "digest_mismatch"
        bad = await api.post(f"{SP}/drafts", json=dict(body, digest="sha256:" + forged))
        assert bad.status_code == 409 and bad.json()["error"]["code"] == "source_unavailable"
        # the revision itself (no run) still resolves to the verified current bytes
        assert (await api.get(q(wf, rev, path))).json()["binding"]["digest"] == cur["binding"]["digest"]
    assert (await api.get(f"{SP}/drafts")).json()["drafts"] == []


# =========================================================================== E11
async def test_e11_an_ambiguous_schema1_binding_is_refused_and_a_resolvable_one_is_upgraded(running_app):
    api = (await running_app()).api
    legacy = fx.template(WIKI, legacy=True)
    assert legacy["schemaVersion"] == 1
    cases = {"role": ({"role": "wiki.researcher"}, ".role", "unknown field 'role' in schema 1"),
             "skill": ({"skill": "wiki-research@1"}, ".skill", "unknown field 'skill' in schema 1"),
             "handler": ({"handler": "wiki.nope"}, ".handler", "no binding for handler 'wiki.nope'"),
             "roleless": ({"handler": "wiki.source_gate"}, ".role", "wiki.source_gate has no role binding")}
    for name, (change, suffix, text) in cases.items():
        x = copy.deepcopy(legacy)
        research(x).update(change)
        r = await api.post(f"{W}/import", json={"bundle": x})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_DEFINITION", (name, r.text)
        probs = r.json()["error"]["details"]["problems"]
        hit = [p for p in probs if p["path"] == f"nodes.review_loop.nodes.research{suffix}"]
        assert hit and hit[0]["node"] == "review_loop.research" and text in hit[0]["message"], (name, probs)
        assert (await api.get(f"{W}/{WIKI}")).status_code == 404  # nothing was stored
    r = await api.post(f"{W}/import", json={"bundle": legacy})
    assert r.status_code in (200, 201), r.text
    d = r.json()["definition"]
    assert (d["schemaVersion"], d["registry"], d["revision"]) == (2, "reference@1", 1)
    assert (research(d)["role"], research(d)["skill"]) == ("wiki.researcher", "wiki-research@1")
    exp = (await api.get(f"{W}/{WIKI}/export")).json()
    assert exp["definition"] == d and exp["definition"]["schemaVersion"] == 2  # exported as schema 2


# =========================================================================== E18
def _rogue(eng, name: str, skill: str, pkg, change) -> object:
    """A release that binds `skill` for the measure agent like the reviewed one, and also changes fixture.finish."""
    reg = SkillLibrary.derive(eng.releases["skill-probe@1"], name, "fixture.measure_agent", skill=skill, pkg=pkg)
    reg.handlers["fixture.finish"] = change(reg.handlers["fixture.finish"])
    return reg


async def test_e18_an_adoption_is_refused_when_the_release_also_changes_another_handlers_maps_or_access(running_app):
    h = await running_app()
    api = h.api
    a, _ = await two_callers(api)
    pub = await publish(api)
    eng = engine(h.ctx)
    reviewed = eng.releases[pub["release"]["release"]]
    pkg = reviewed.packages.packages[pub["skill"]]
    U = f"{L}/workflows/skill-editor-probe/adoptions"
    body = {"sites": [SITE], "skill": pub["skill"]}
    pv_ok = (await api.post(f"{U}/preview", json=body)).json()
    assert pv_ok["runnable"] and pv_ok["to"]["registry"] == pub["release"]["release"]

    wider = {
        "maps": lambda x: dataclasses.replace(x, inputs={**x.inputs, "note": Port("LatencyUs", required=False)}),
        "access": lambda x: dataclasses.replace(x, trusted=True),  # may read restricted fields
    }
    del eng.releases[pub["release"]["release"]]  # only the wider release permits the Skill now
    try:
        # control: the same construction with no other change is the exact-difference release and is adopted
        eng.releases["skill-probe@6"] = _rogue(eng, "skill-probe@6", pub["skill"], pkg, lambda x: x)
        ctl = (await api.post(f"{U}/preview", json=body)).json()
        assert ctl["runnable"] and ctl["to"]["registry"] == "skill-probe@6", ctl["diagnostics"]
        del eng.releases["skill-probe@6"]
        for i, (what, change) in enumerate(wider.items()):
            name = f"skill-probe@{7 + i}"
            eng.releases[name] = _rogue(eng, name, pub["skill"], pkg, change)
            got = (await api.post(f"{U}/preview", json=body)).json()
            assert not got["runnable"] and [(x["code"], x["path"]) for x in got["diagnostics"]] == [("no_release", "registry")], what
            assert got["to"] is None and got["diff"] == [] and got["affected"] == []
            r = await api.post(U, json={**body, "revision": 1, "token": got["token"]})
            assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE", what
            assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == ["no_release"]
            # the preview reviewed on the exact-difference release no longer matches what would be bound
            r = await api.post(U, json={**body, "revision": 1, "token": pv_ok["token"], "requestId": f"e18-{what}"})
            assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_PREVIEW", what
            del eng.releases[name]
            assert (await head(api, "skill-editor-probe"))["definition"] == a
            assert [x["revision"] for x in (await head(api, "skill-editor-probe"))["revisions"]] == [1]
            assert (await api.get(U)).json()["adoptions"] == []
    finally:
        eng.releases[pub["release"]["release"]] = reviewed
    # the release that differs only in that binding is adopted
    pv, r = await adopt(api, "skill-editor-probe", pub["skill"], 1)
    assert r.status_code == 201 and pv["token"] == pv_ok["token"], r.text
    assert (await head(api, "skill-editor-probe"))["definition"]["registry"] == pub["release"]["release"]


# =========================================================================== E29
async def test_e29_a_layout_change_after_preview_commits_and_keeps_the_new_layout(running_app):
    api = (await running_app()).api
    await two_callers(api)
    pub = await publish(api)
    U = f"{L}/workflows/skill-editor-probe/adoptions"
    pv = (await api.post(f"{U}/preview", json={"sites": [SITE], "skill": pub["skill"]})).json()
    assert pv["runnable"]
    lay = {"nodes": {"tune": {"x": 40, "y": 60}, "tune/measure": {"x": 312, "y": 148}}}
    r = await api.put(f"{W}/skill-editor-probe/layout", json={"layout": lay})
    assert r.status_code == 200, r.text
    got = await head(api, "skill-editor-probe")
    assert [x["revision"] for x in got["revisions"]] == [1] and got["layout"]["nodes"] == lay["nodes"]
    again = (await api.post(f"{U}/preview", json={"sites": [SITE], "skill": pub["skill"]})).json()
    assert again["token"] == pv["token"]  # the layout is not part of what was reviewed
    r = await api.post(U, json={"sites": [SITE], "skill": pub["skill"], "revision": 1, "token": pv["token"]})
    assert r.status_code == 201 and (r.json()["fromRevision"], r.json()["toRevision"]) == (1, 2), r.text
    got = await head(api, "skill-editor-probe")
    assert got["layout"]["nodes"] == lay["nodes"]  # the new layout is kept, not the one of the preview
    assert got["definition"]["nodes"]["tune"]["nodes"]["measure"]["skill"] == pub["skill"]
    exp = (await api.get(f"{W}/skill-editor-probe/export")).json()
    assert exp["definition"]["revision"] == 2 and exp["layout"]["nodes"] == lay["nodes"]


async def test_e29_an_executable_change_or_revoked_evidence_after_preview_makes_it_stale(running_app):
    api = (await running_app()).api
    await two_callers(api)
    pub = await publish(api)
    U = f"{L}/workflows/skill-editor-probe/adoptions"
    body = {"sites": [SITE], "skill": pub["skill"]}
    pv = (await api.post(f"{U}/preview", json=body)).json()
    assert pv["runnable"] and pv["head"] == 1
    # an executable edit of the head between preview and commit
    d = copy.deepcopy((await head(api, "skill-editor-probe"))["definition"])
    d["nodes"]["tune"]["maxIterations"] = 3
    r = await api.put(f"{W}/skill-editor-probe", json={"definition": d, "baseRevision": 1})
    assert r.status_code in (200, 201) and r.json()["definition"]["revision"] == 2, r.text
    r = await api.post(U, json={**body, "revision": 1, "token": pv["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_PREVIEW"
    assert r.json()["error"]["details"] == {"head": 2, "base": 1}
    r = await api.post(U, json={**body, "revision": 2, "token": pv["token"]})  # the token names the old head
    assert r.status_code == 409 and r.json()["error"]["code"] == "STALE_PREVIEW"
    assert [x["revision"] for x in (await head(api, "skill-editor-probe"))["revisions"]] == [1, 2]
    # the required evidence changes between preview and commit: the reviewed revision is archived
    pv2 = (await api.post(f"{U}/preview", json=body)).json()
    assert pv2["runnable"] and pv2["head"] == 2 and pv2["token"] != pv["token"]
    assert (await api.post(f"{L}/skills/archive", json={"ref": pub["skill"]})).status_code == 200
    r = await api.post(U, json={**body, "revision": 2, "token": pv2["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE"
    assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == ["archived"]
    got = await head(api, "skill-editor-probe")
    assert [x["revision"] for x in got["revisions"]] == [1, 2] and got["definition"] == dict(d, revision=2)
    assert (await api.get(U)).json()["adoptions"] == []


# =========================================================================== E30
async def test_e30_rollback_after_an_unrelated_edit_keeps_it_and_refuses_revoked_or_incompatible_targets(running_app):
    api = (await running_app()).api
    a, _ = await two_callers(api)
    old = (await bound(api, "skill-editor-probe", 1))["binding"]["digest"]
    pub = await publish(api)
    _, r = await adopt(api, "skill-editor-probe", pub["skill"], 1)
    assert r.status_code == 201 and r.json()["toRevision"] == 2
    # an unrelated graph edit on the adopted head
    d = copy.deepcopy((await head(api, "skill-editor-probe"))["definition"])
    d["nodes"]["tune"]["maxIterations"] = 3
    r = await api.put(f"{W}/skill-editor-probe", json={"definition": d, "baseRevision": 2})
    assert r.status_code in (200, 201) and r.json()["definition"]["revision"] == 3, r.text
    edited = r.json()["definition"]
    # roll the binding back: only the Skill and its release change; the edit stays
    pv, r = await adopt(api, "skill-editor-probe", f"{SKILL}@1", 3)
    assert r.status_code == 201 and (r.json()["fromRevision"], r.json()["toRevision"]) == (3, 4), r.text
    assert pv["diff"] == [{"path": "/nodes/tune/nodes/measure/skill", "from": pub["skill"], "to": f"{SKILL}@1"},
                          {"path": "/registry", "from": pub["release"]["release"], "to": "skill-probe@1"}]
    back = (await head(api, "skill-editor-probe"))["definition"]
    want = copy.deepcopy(edited)
    want["nodes"]["tune"]["nodes"]["measure"]["skill"] = f"{SKILL}@1"
    assert back == dict(want, revision=4, registry="skill-probe@1")
    assert back["nodes"]["tune"]["maxIterations"] == 3 and back != dict(a, revision=4)
    assert (await bound(api, "skill-editor-probe", 4))["binding"]["digest"] == old
    run = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert run["revision"] == 4 and await loaders(api, run["id"]) == {(f"{SKILL}@1", old)}

    U = f"{L}/workflows/skill-editor-probe/adoptions"

    async def refused(skill: str, code: str) -> None:
        got = (await api.post(f"{U}/preview", json={"sites": [SITE], "skill": skill})).json()
        assert not got["runnable"] and [x["code"] for x in got["diagnostics"]] == [code], (skill, got["diagnostics"])
        r = await api.post(U, json={"sites": [SITE], "skill": skill, "revision": 4, "token": got["token"]})
        assert r.status_code == 409 and r.json()["error"]["code"] == "NOT_ADOPTABLE", skill
        assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == [code]

    # a revoked revision is not restored
    assert (await api.post(f"{L}/skills/archive", json={"ref": pub["skill"]})).status_code == 200
    await refused(pub["skill"], "archived")
    # incompatible restorations: another Skill, a revision no release binds
    await refused("profile.analyst@1", "no_release")
    await refused(f"{SKILL}@9", "no_release")
    got = await head(api, "skill-editor-probe")
    assert [x["revision"] for x in got["revisions"]] == [1, 2, 3, 4] and got["definition"] == back
    hist = (await api.get(U)).json()["adoptions"]
    assert [(x["fromRevision"], x["toRevision"], x["skill"]) for x in hist] == [(1, 2, pub["skill"]), (3, 4, f"{SKILL}@1")]


# =========================================================================== E01
MD = ("---\r\n"
      "# a YAML comment before the keys\r\n"
      "name: commented  # a trailing YAML comment\r\n"
      "description: Keeps every comment.   # why it exists\r\n"
      "#   an indented comment, then a blank line\r\n"
      "\r\n"
      "---\r\n"
      "<!-- an HTML comment before the title -->\r\n"
      "# Commented skill\r\n"
      "\r\n"
      "Café 🟢 measure first. Then report the gap.\r\n"
      "\r\n"
      "[//]: # (a Markdown reference comment)\r\n"
      "<!--\r\n"
      "  a multi-line comment\r\n"
      "  -- with dashes\r\n"
      "-->\r\n"
      "Last line without a newline").encode("utf-8")
BIN = b"\x00\xff\r\n\x1a"
SCRIPT = b"#!/bin/sh\n# a shell comment\necho ok\n"


def _listing(root: Path) -> list[tuple[str, bytes, bool]]:
    return sorted((p.relative_to(root).as_posix(), p.read_bytes(), bool(p.stat().st_mode & 0o111))
                  for p in root.rglob("*") if p.is_file())


def _zip_listing(data: bytes) -> tuple[set[str], list[tuple[str, bytes, bool]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
        return ({i.filename.split("/", 1)[0] for i in infos},
                sorted((i.filename.split("/", 1)[1], zf.read(i), bool((i.external_attr >> 16) & 0o111)) for i in infos))


async def test_e01_yaml_and_markdown_comments_survive_the_round_trip_byte_for_byte(running_app, tmp_path):
    api = (await running_app()).api
    src = tmp_path / "src" / "commented"
    (src / "assets").mkdir(parents=True)
    (src / "scripts").mkdir()
    (src / "SKILL.md").write_bytes(MD)
    (src / "assets" / "x.bin").write_bytes(BIN)
    (src / "scripts" / "run.sh").write_bytes(SCRIPT)
    os.chmod(src / "SKILL.md", 0o644)
    os.chmod(src / "assets" / "x.bin", 0o644)
    os.chmod(src / "scripts" / "run.sh", 0o755)
    original = _listing(src)
    assert ("scripts/run.sh", SCRIPT, True) in original

    r = await api.post(f"{SP}/drafts", json={"kind": "import", "path": str(src)})
    assert r.status_code == 201, r.text
    d = r.json()
    base = f"{SP}/drafts/{d['id']}"
    assert d["name"] == "commented" and d["changed"] is False
    f = (await api.get(f"{base}/file", params={"path": "SKILL.md"})).json()
    assert f["text"] == MD.decode("utf-8")  # the editor shows the comments and CRLF as they are
    chk = (await api.post(f"{base}/check", json={"snapshot": d["snapshot"]})).json()
    assert chk["ok"], chk
    # no-edit round trip: a directory, a download and a re-import of it
    out = tmp_path / "out"
    out.mkdir()
    r = await api.post(f"{base}/export", json={"snapshot": d["snapshot"], "format": "directory", "target": str(out)})
    assert r.status_code == 200, r.text
    assert _listing(out / "commented") == original
    r = await api.get(f"{base}/archive", params={"snapshot": d["snapshot"]})
    assert r.status_code == 200
    assert _zip_listing(r.content) == ({"commented"}, original)

    again = await api.post(f"{SP}/drafts", json={"kind": "archive", "name": "commented.zip",
                                                 "base64": base64.b64encode(r.content).decode()})
    assert again.status_code == 201 and again.json()["snapshot"] == d["snapshot"]
    assert _listing(src) == original  # the origin is untouched

    # one-sentence edit: only that byte range changes; every comment, CRLF and the other files stay
    old, new = "Then report the gap.".encode(), "Then report the gap in µs.".encode()
    start = MD.index(old)
    edit = {"op": "edit", "path": "SKILL.md", "edits": [{"start": start, "end": start + len(old),
                                                         "expected": old.decode(), "replacement": new.decode()}]}
    saved = await api.post(f"{base}/save", json={"token": d["token"], "ops": [edit]})
    assert saved.status_code == 200, saved.text
    snap = saved.json()["snapshot"]
    chk = (await api.post(f"{base}/check", json={"snapshot": snap})).json()
    assert chk["ok"], chk
    out2 = tmp_path / "out2"
    out2.mkdir()
    r = await api.post(f"{base}/export", json={"snapshot": snap, "format": "directory", "target": str(out2)})
    assert r.status_code == 200, r.text
    edited = MD[:start] + new + MD[start + len(old):]
    got = _listing(out2 / "commented")
    assert got == sorted([("SKILL.md", edited, False)] + [x for x in original if x[0] != "SKILL.md"])
    md = dict((p, b) for p, b, _ in got)["SKILL.md"]
    for part in (b"# a YAML comment before the keys\r\n", b"name: commented  # a trailing YAML comment\r\n",
                 b"#   an indented comment, then a blank line\r\n\r\n---\r\n",
                 b"<!-- an HTML comment before the title -->\r\n", b"[//]: # (a Markdown reference comment)\r\n",
                 b"<!--\r\n  a multi-line comment\r\n  -- with dashes\r\n-->\r\n"):
        assert part in md
    assert md[:start] == MD[:start] and md[start + len(new):] == MD[start + len(old):]
    r = await api.get(f"{base}/archive", params={"snapshot": snap})
    assert _zip_listing(r.content) == ({"commented"}, got)
