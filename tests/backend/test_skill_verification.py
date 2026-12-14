"""Candidate execution on a host that offers no candidate-release host tests (requirements V7, modules/03-Skills.md
§8.1 "Candidate execution"; acceptance E14, E22): what applies on this host. The absent prerequisite is shown to the
author and asking for it writes nothing (E22); opening a package is told apart from verifying an invocation (E14).

Not run here, because this host has no candidate release runner (skill_verification.py): E14 "then with one" (a host
test runs the draft through an approved candidate release and the invocation records the candidate's package
identity) and E22's host-test step itself (the order test → publication with a passing test)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import func, select

from backend.app.models import WfAdoption, WfDefinition, WfDraft, WfInvocation, WfRun
from test_workflow_library import L, SITE, SP, W, bound, loaders, two_callers


def fingerprint(h) -> dict:
    """Every production record: the rows of runs, invocations, revisions, drafts and adoptions, and every file of
    the state directory but the database and logs (the Skill library, package drafts, checks, exports)."""
    root = Path(h.ctx.settings.state_dir)
    files = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*"))
             if p.is_file() and not p.name.endswith((".db", ".db-wal", ".db-shm", ".log", ".sqlite", ".sqlite-wal", ".sqlite-shm"))}
    with h.ctx.db.read() as s:
        rows = {m.__name__: s.scalar(select(func.count()).select_from(m)) for m in (WfRun, WfInvocation, WfDefinition, WfDraft, WfAdoption)}
    return {"files": files, "rows": rows}


async def bound_draft(api) -> dict:
    await two_callers(api)
    b = (await bound(api, "skill-editor-probe", 1))["binding"]
    r = await api.post(f"{SP}/drafts", json={"kind": "bound", "host": "local", "workflow": "skill-editor-probe", "revision": 1,
                                             "nodePath": SITE, "digest": b["digest"]})
    assert r.status_code == 201, r.text
    return r.json()


async def test_e22_the_host_order_of_test_and_publication_and_an_absent_prerequisite_are_shown_with_zero_writes(running_app):
    h = await running_app()
    api = h.api
    draft = await bound_draft(api)
    V = f"{SP}/drafts/{draft['id']}/verification"
    text = (await api.get(f"{SP}/drafts/{draft['id']}/file?path=SKILL.md")).json()["text"]
    saved = (await api.post(f"{SP}/drafts/{draft['id']}/save", json={
        "token": draft["token"], "ops": [{"op": "replace", "path": "SKILL.md", "content": text + "\nOne more line.\n"}]})).json()
    snap = saved["snapshot"]

    # the order this host supports, with the host-test step marked absent and why
    v = (await api.get(V)).json()
    assert [(o["step"], o["offered"], o["done"]) for o in v["order"]] == [
        ("check", True, False), ("host test", False, False), ("publish", True, False), ("approve", True, False),
        ("adopt", True, False)]
    assert v["available"] is False and v["snapshot"] == snap and len(v["missing"]) == 2
    assert "approved candidate release" in v["missing"][0] and "isolated runner" in v["missing"][1]
    assert v["order"][1]["reason"] == v["reason"] and "no candidate-release host tests" in v["reason"]

    # asking for the host test is refused, naming what is missing, and writes nothing
    before = fingerprint(h)
    r = await api.post(V)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "VERIFICATION_UNAVAILABLE")
    assert r.json()["error"]["details"]["missing"] == v["missing"]
    # the prerequisite the host does enforce, the check, is absent: publishing is refused, nothing written either
    early = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": snap})
    assert (early.status_code, early.json()["error"]["code"]) == (409, "not_checked")
    assert (await api.get(V)).json() == v
    assert fingerprint(h) == before

    # checked: the step is done, the host test is still absent and still writes nothing; publication then follows
    assert (await api.post(f"{SP}/drafts/{draft['id']}/check", json={"snapshot": snap})).json()["ok"]
    v2 = (await api.get(V)).json()
    assert [(o["step"], o["done"]) for o in v2["order"]][:2] == [("check", True), ("host test", False)]
    before = fingerprint(h)
    assert (await api.post(V)).status_code == 409
    assert fingerprint(h) == before
    pub = await api.post(f"{L}/skills/publish", json={"draft": draft["id"], "snapshot": snap})
    assert pub.status_code == 201 and pub.json()["created"], pub.text
    # publication changed no caller (the next steps, approve and adopt, are separate)
    assert [r["revision"] for r in (await api.get(f"{W}/skill-editor-probe")).json()["revisions"]] == [1]


async def test_e14_opening_a_package_is_not_verifying_an_invocation_on_a_host_without_a_candidate_release(running_app):
    h = await running_app()
    api = h.api
    draft = await bound_draft(api)
    before = fingerprint(h)
    # opening: the bound package is read and its bytes checked against the pinned identity; nothing runs
    b = await bound(api, "skill-editor-probe", 1)
    assert b["binding"]["digest"] and "invocations" not in b and "loader" not in b
    f = await api.get(f"{SP}/bound/file?host=local&workflow=skill-editor-probe&revision=1&path=tune/measure&file=SKILL.md")
    assert f.status_code == 200
    v = (await api.get(f"{SP}/drafts/{draft['id']}/verification")).json()
    assert v["available"] is False and "does not run it" in v["opening"]
    after = fingerprint(h)
    assert after["rows"] == before["rows"]  # no run, no invocation: an opened package verifies no invocation
    # without a candidate release the draft cannot be verified as an invocation at all
    assert (await api.post(f"{SP}/drafts/{draft['id']}/verification")).json()["error"]["code"] == "VERIFICATION_UNAVAILABLE"
    assert fingerprint(h)["rows"] == before["rows"]
    # verifying an invocation is what a run records: the package its leaf loaded, the one the binding pins
    run = (await api.post(f"{W}/skill-editor-probe/runs?wait=true", json={})).json()
    assert run["status"] == "completed", run
    got = await loaders(api, run["id"])
    assert got and {d for _, d in got} == {b["binding"]["digest"]}
    assert fingerprint(h)["rows"]["WfInvocation"] > before["rows"]["WfInvocation"]
