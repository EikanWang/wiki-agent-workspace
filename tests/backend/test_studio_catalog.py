"""Agent Studio catalog views (backend/app/studio/catalogview.py): the component library's view of a project, the
exact pins of a run, archive, and a pinned Skill whose bytes are gone (LIB-03, NATIVE/CATALOG).

Every graph is built here from an empty project."""
import json
import shutil

import pytest

from backend.app.errors import ApiError
from backend.app.studio import access, catalogview, runs, service
from backend.app.studio.store import packages_root

from studio_support import TAKE_SKILL, Studio, s1_graph


@pytest.fixture
def st():
    s = Studio()
    s.new_project()
    yield s
    s.close()


def _flow(st, name="Flow"):
    a = st.take_agent()
    wf = st.freeze(st.draft("workflow", name, s1_graph(a["agent"]["revision"])))
    return a, wf


def _inputs(st):
    return {"count": st.input("count", "Integer", 7), "small": st.input("small", "Integer", 2),
            "large": st.input("large", "Integer", 5)}


def _pin(view, kind):
    return next(p for p in view["pins"] if p["kind"] == kind)


def _handlers(palette):
    return {h["name"] for h in palette["handlers"]}


def _drop_bytes(st, rev):
    """Make a Skill revision's bytes unavailable: its blobs and its materialised package directory are removed (the
    bytes are returned)."""
    body = st.r(lambda db: json.loads(db.execute("SELECT body FROM revision WHERE rev_id=?", (rev,)).fetchone()[0]))
    kept = st.r(lambda db: [service.get_blob(db, e["sha256"]) for e in body["entries"].values()])

    def drop(db):  # a damaged store: blobs refuse DELETE, so the trigger is lifted for this and restored verbatim
        trigger = db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='blob_no_delete'").fetchone()[0]
        db.execute("DROP TRIGGER blob_no_delete")
        for e in body["entries"].values():
            db.execute("DELETE FROM blob WHERE digest=?", (e["sha256"],))
        db.execute(trigger)
    st.w(drop)
    shutil.rmtree(packages_root(st.path) / rev, ignore_errors=True)
    return kept


def test_lib03_an_archived_pin_reopens_exactly_then_missing_bytes_give_missing_pin_and_no_fallback(st):
    a, wf = _flow(st)
    sk1 = a["skill"]["revision"]
    rid = st.launch(wf["revision"], _inputs(st))
    before = st.run(rid)
    assert before["status"] == "completed"
    first = st.r(catalogview.run_pins, service.OWNER, rid)
    p = _pin(first, "skill")
    assert (p["revision"], p["resolution"], p["archived"], p["available"]) == (sk1, "exact", False, True)
    # a newer revision of the same Skill exists: it is never offered in place of the pinned one
    sk2 = st.edit(sk1, lambda b: b.update(files={"SKILL.md": {"text": TAKE_SKILL.replace("# Take width", "# Take")}}))
    assert sk2["revision"] != sk1 and sk2["number"] == 2

    st.w(catalogview.archive, service.OWNER, st.project, {"ref": sk1, "archived": True})
    reopened = st.r(catalogview.run_pins, service.OWNER, rid)
    q = _pin(reopened, "skill")
    assert (q["revision"], q["digest"], q["resolution"], q["archived"]) == (sk1, p["digest"], "exact", True)
    assert reopened["sourceAccess"] == "available" and reopened["diagnostics"] == []
    assert st.run(rid)["outputs"] == before["outputs"]

    kept = _drop_bytes(st, sk1)
    gone = st.r(catalogview.run_pins, service.OWNER, rid)
    g = _pin(gone, "skill")
    assert (g["revision"], g["number"], g["digest"]) == (sk1, 1, p["digest"])  # the exact pin, not r2, not the head
    assert (g["available"], g["resolution"]) == (False, "missing_pin")
    assert [d["code"] for d in g["diagnostics"]] == ["missing_pin"] and g["diagnostics"][0]["revision"] == sk1
    assert gone["sourceAccess"] == "unavailable" and [d["code"] for d in gone["diagnostics"]] == ["missing_pin"]
    assert sk2["revision"] not in json.dumps(gone)
    assert st.run(rid)["outputs"] == before["outputs"]  # the history stays readable
    pal = st.r(service.palette, service.OWNER, st.project)  # the Designer still opens; the Agent is not offered
    assert pal["unavailable"] == [sk1] and f'agent.{a["agent"]["revision"]}' not in _handlers(pal)

    with pytest.raises(ApiError) as e:
        st.launch(wf["revision"], _inputs(st))
    assert e.value.code == "missing_pin"
    assert [(d["code"], d["revision"]) for d in e.value.details["diagnostics"]] == [("missing_pin", sk1)]
    lib = st.r(catalogview.skill, service.OWNER, st.project, a["skill"]["definition"])
    r1 = next(r for r in lib["revisions"] if r["ref"] == sk1)
    assert (r1["available"], [d["code"] for d in r1["diagnostics"]]) == (False, ["missing_pin"])

    st.restart()  # a new process on the same store opens; the pin still says missing_pin
    again = st.r(catalogview.run_pins, service.OWNER, rid)
    assert _pin(again, "skill")["resolution"] == "missing_pin" and _pin(again, "skill")["revision"] == sk1
    assert st.run(rid)["outputs"] == before["outputs"]
    with pytest.raises(ApiError) as e:
        runs.launch(st.host, service.OWNER, {"project": st.project, "revision": wf["revision"], "inputs": _inputs(st),
                                             "mode": "normal", "requestId": st.key("run")})
    assert e.value.code == "missing_pin"
    for data in kept:  # the same bytes come back: the exact pin resolves again and a new run starts on it
        st.w(service.put_blob, data)
    assert _pin(st.r(catalogview.run_pins, service.OWNER, rid), "skill")["resolution"] == "exact"
    assert st.run(st.launch(wf["revision"], _inputs(st)))["status"] == "completed"


def test_catalog_archive_reverse_dependencies_and_a_hidden_caller_leave_no_name_or_count(st):
    a, wf = _flow(st)
    sk = a["skill"]["revision"]
    other = st.component("agent", "Second taker", {**json.loads(json.dumps(
        st.r(service.get_revision, service.OWNER, a["agent"]["revision"])["body"]))})
    R = service.REVIEWER
    lib = st.r(catalogview.skill, R, st.project, a["skill"]["definition"])
    assert sorted(c["workflow"] for c in lib["revisions"][0]["callers"]) == ["Second taker", "Take"]
    item = next(i for i in st.r(catalogview.library, R, st.project)["items"] if i["id"] == a["skill"]["definition"])
    assert (item["status"], item["callers"]) == ("revision", 2)

    st.w(access.set_visibility, service.OWNER, st.project, R, other["definition"], False)
    seen = json.dumps([st.r(catalogview.skill, R, st.project, a["skill"]["definition"]),
                       st.r(catalogview.library, R, st.project)])
    assert "Second taker" not in seen and other["revision"] not in seen and other["definition"] not in seen
    item = next(i for i in st.r(catalogview.library, R, st.project)["items"] if i["id"] == a["skill"]["definition"])
    assert item["callers"] == 1
    pal = st.r(service.palette, R, st.project)  # nor is the hidden Agent offered on the canvas
    assert other["revision"] not in json.dumps(pal) and f'agent.{a["agent"]["revision"]}' in _handlers(pal)
    assert f'agent.{other["revision"]}' in _handlers(st.r(service.palette, service.OWNER, st.project))
    assert len(st.r(catalogview.skill, service.OWNER, st.project, a["skill"]["definition"])["revisions"][0]["callers"]) == 2

    st.w(catalogview.archive, service.OWNER, st.project, {"ref": sk, "archived": True})
    assert a["skill"]["definition"] not in json.dumps(st.r(catalogview.library, R, st.project))
    arch = st.r(catalogview.library, R, st.project, None, "skill", "archived", True)["items"]
    assert [i["id"] for i in arch] == [a["skill"]["definition"]]
    assert st.r(catalogview.skill, R, st.project, a["skill"]["definition"])["revisions"][0]["status"] == "archived"
    # an archived Skill still realises where it is pinned: the frozen workflow runs on it
    rid = st.launch(wf["revision"], _inputs(st))
    assert st.run(rid)["status"] == "completed"
    assert _pin(st.r(catalogview.run_pins, R, rid), "skill")["archived"] is True


def _endpoints(router, prefix=""):
    """(method, path, endpoint) of every route of a router, through its included routers."""
    for r in router.routes:
        if hasattr(r, "original_router"):  # an included router: its routes under the include's prefix
            yield from _endpoints(r.original_router, getattr(r.include_context, "prefix", "") or "")
        else:
            for m in sorted(getattr(r, "methods", None) or ()):
                yield m, prefix + r.path, f"{r.endpoint.__module__}.{r.name}"


def test_catalog_routes_do_not_shadow_another_studio_route():
    from backend.app.studio import routes
    seen: dict[tuple[str, str], str] = {}
    for m, path, name in _endpoints(routes.router):
        assert (m, path) not in seen, f"{m} {path}: {seen[(m, path)]} and {name}"
        seen[(m, path)] = name
    for p in ("/stores/{name}/projects/{project}/components/library",
              "/stores/{name}/projects/{project}/components/library/skills/{definition}",
              "/stores/{name}/projects/{project}/components/library/skills/archive", "/stores/{name}/runs/{rid}/pins"):
        assert any(path == "/studio" + p and name.startswith("backend.app.studio.catalogview.") for (_, path), name in seen.items()), p
