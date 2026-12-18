"""Categories of a project's definitions (migration 016, `studio/categories.py`): any kind is filed under one
category, moved to another or cleared; the catalog lists it, export / import carry it, and no draft or revision
changes. Stores and export documents from before 016 read as uncategorized."""
import json
import shutil
import sqlite3

import pytest

from backend.app.errors import ApiError
from backend.app.studio import categories, compose, service, store
from studio_support import Studio

S = "/api/v1/studio"


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Organised")
    yield s
    s.close()


def cats(st, project=None, actor=None):
    return {i["name"]: i["category"] for i in st.r(service.catalog, actor or st.actor, project or st.project)}


def file(st, def_id, value, actor=None):
    return st.w(categories.set_category, actor or st.actor, def_id, value)


def snapshot(st):
    q = lambda db: (db.execute("SELECT * FROM draft ORDER BY draft_id").fetchall(),
                    db.execute("SELECT * FROM revision ORDER BY rev_id").fetchall(),
                    db.execute("SELECT * FROM definition ORDER BY def_id").fetchall())
    return [[tuple(r) for r in rows] for rows in st.r(q)]


def test_every_kind_is_filed_moved_and_cleared_without_touching_drafts_or_revisions(st):
    frozen = st.component("model", "Fast", {"provider": "provider.expr@1", "settings": {}})
    flow = st.draft("workflow", "Main")
    note = st.draft("agentsmd", "Rules")
    assert set(cats(st).values()) == {None}
    before = snapshot(st)
    assert file(st, flow["definition"], "  Research   flows ") == {"definition": flow["definition"],
                                                                     "category": "Research flows"}
    assert file(st, frozen["definition"], "research FLOWS")["category"] == "Research flows"  # the project's spelling
    assert file(st, note["definition"], "Docs")["category"] == "Docs"
    assert cats(st) == {"Fast": "Research flows", "Main": "Research flows", "Rules": "Docs"}
    assert file(st, flow["definition"], "Docs")["category"] == "Docs"  # reassigned
    assert file(st, note["definition"], None) == {"definition": note["definition"], "category": None}
    assert file(st, frozen["definition"], "   ")["category"] is None  # blank clears too
    assert cats(st) == {"Fast": None, "Main": "Docs", "Rules": None}
    assert snapshot(st) == before


def test_categories_are_scoped_to_their_project_and_checked(st):
    a = st.draft("agent", "Helper")
    first = st.project
    file(st, a["definition"], "Shared name")
    st.new_project("Other")
    b = st.draft("agent", "Helper")
    assert cats(st) == {"Helper": None}
    file(st, b["definition"], "shared NAME")  # another project's spelling is not reused
    assert cats(st) == {"Helper": "shared NAME"} and cats(st, first) == {"Helper": "Shared name"}
    for value, code in (("x" * 65, "invalid_category"), ("two\tlines\n", None), (7, "invalid_category")):
        if code is None:
            assert file(st, b["definition"], value)["category"] == "two lines"
            continue
        with pytest.raises(ApiError) as e:
            file(st, b["definition"], value)
        assert (e.value.status, e.value.code) == (400, code)
    with pytest.raises(ApiError) as e:  # a reviewer reads, but does not organise
        file(st, b["definition"], "Mine", service.REVIEWER)
    assert e.value.status == 403
    with pytest.raises(ApiError) as e:
        file(st, "nope", "X")
    assert e.value.status == 404


def test_export_and_import_keep_categories_and_read_older_documents(st):
    filed = st.draft("tool", "Grep")
    st.draft("tool", "Plain")
    file(st, filed["definition"], "Search")
    doc = st.r(compose.export_project, st.actor, st.project)
    entry = {d["name"]: d for d in doc["definitions"]}
    assert entry["Grep"]["category"] == "Search" and "category" not in entry["Plain"]
    copy = st.w(compose.import_project, st.actor, {"requestId": st.key("imp"), "document": doc, "name": "Copy"})
    assert cats(st, copy["project"]) == {"Grep": "Search", "Plain": None}
    # a document exported before categories (no key at all) imports as before: uncategorized
    old = json.loads(json.dumps(doc))
    del old["definitions"][0]["category"]
    old.pop("digest")
    again = st.w(compose.import_project, st.actor, {"requestId": st.key("imp"), "document": old, "name": "Old"})
    assert set(cats(st, again["project"]).values()) == {None}


def test_a_store_of_schema_15_upgrades_with_every_definition_uncategorized(tmp_path, monkeypatch):
    m15 = tmp_path / "m15"
    m15.mkdir()
    for f in sorted(store.MIGRATIONS.glob("0[01][0-9]_*.sql")):
        if f.name < "016":
            shutil.copy(f, m15)
    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(store.plan, "__defaults__", (m15,))
    monkeypatch.setattr(store.migrate, "__defaults__", (None, m15))
    old = Studio(path)
    old.new_project("Before")
    d = old.draft("workflow", "Kept")
    project = old.project
    old.close()
    monkeypatch.undo()
    db = sqlite3.connect(path)
    assert db.execute("SELECT max(version) FROM schema_migration").fetchone()[0] == 15
    db.close()
    assert store.initialize(path)["schema"] == 18
    new = Studio(path)
    try:
        assert {i["name"]: i["category"] for i in new.r(service.catalog, new.actor, project)} == {"Kept": None}
        assert new.w(categories.set_category, new.actor, d["definition"], "Later")["category"] == "Later"
    finally:
        new.close()


async def test_the_category_route_files_and_clears(api):
    r = await api.post(f"{S}/stores/cat-a/init")
    assert r.status_code == 200, r.text
    base = f"{S}/stores/cat-a"
    p = (await api.post(f"{base}/projects", json={"name": "Routes", "withRoot": True, "requestId": "p-1"})).json()
    r = await api.put(f"{base}/definitions/{p['root']}/category", json={"category": "Pipelines"})
    assert r.status_code == 200 and r.json() == {"definition": p["root"], "category": "Pipelines"}
    items = (await api.get(f"{base}/projects/{p['project']}/catalog")).json()["definitions"]
    assert [i["category"] for i in items] == ["Pipelines"]
    r = await api.put(f"{base}/definitions/{p['root']}/category", json={"category": None})
    assert r.status_code == 200 and r.json()["category"] is None
    r = await api.put(f"{base}/definitions/{p['root']}/category", json={"category": ["x"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_category"


async def test_the_category_route_never_reads_a_missing_category_as_a_clear(api):
    assert (await api.post(f"{S}/stores/cat-b/init")).status_code == 200
    base = f"{S}/stores/cat-b"
    p = (await api.post(f"{base}/projects", json={"name": "Kept", "withRoot": True, "requestId": "p-1"})).json()
    url = f"{base}/definitions/{p['root']}/category"
    assert (await api.put(url, json={"category": "Pipelines"})).json()["category"] == "Pipelines"
    for kw in ({}, {"json": {}}, {"json": {"name": "Pipelines"}}):  # no body, an empty one, another key
        r = await api.put(url, **kw)
        assert r.status_code == 400, r.text
        assert r.json()["error"]["code"] == "invalid_category" and r.json()["error"]["location"] == "category"
    items = (await api.get(f"{base}/projects/{p['project']}/catalog")).json()["definitions"]
    assert [i["category"] for i in items] == ["Pipelines"]
    for clear in (None, "  "):  # an explicit null or blank still clears
        assert (await api.put(url, json={"category": "Pipelines"})).status_code == 200
        r = await api.put(url, json={"category": clear})
        assert r.status_code == 200 and r.json()["category"] is None
