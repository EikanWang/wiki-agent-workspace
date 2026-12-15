"""Immutable and append-only Studio tables refuse UPDATE and DELETE by trigger (docs/SCHEMA.md lists every
trigger), and the code that appends to them never needs either: a new source revision adds a row and becomes the
current one without changing the earlier row."""
import re
import sqlite3

import pytest

from backend.app.studio import service, store
from conftest import ROOT
from studio_support import Studio

TABLES = {"blob": "blob is immutable", "dispatch_record": "a dispatch record is immutable",
          "boundary": "a boundary is immutable", "check_result": "a verdict is immutable",
          "branch_origin": "a branch origin is immutable", "source_doc": "a source revision is append-only",
          "observation": "an observation is append-only", "local_artifact": "a local artifact is immutable",
          "merge_receipt": "a delivery receipt is immutable", "revision": "revision is immutable",
          "input_version": "run input is immutable", "usage_observation": "usage is append-only",
          "capability": "descriptor interface is frozen"}


def _row(db, table):
    """Insert one placeholder row (foreign keys are off on this raw connection); an enumerated column (`CHECK(c IN
    ('a', …))`) gets its first allowed value."""
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0]
    enums = dict(re.findall(r"CHECK\((\w+) IN \('([^']*)'", sql))
    cols = db.execute(f"PRAGMA table_info({table})").fetchall()
    vals = [enums.get(c[1], {"INTEGER": 1, "REAL": 1.0, "BLOB": b"x"}.get(c[2], "{}")) for c in cols]
    db.execute(f"INSERT INTO {table}({','.join(c[1] for c in cols)}) VALUES({','.join('?' * len(cols))})", vals)
    return cols[0][1]


@pytest.mark.parametrize("table", sorted(TABLES))
def test_each_immutable_table_refuses_update_and_delete(tmp_path, table):
    path = tmp_path / "s.sqlite3"
    store.initialize(path)
    db = sqlite3.connect(path)
    try:
        db.execute("PRAGMA foreign_keys=OFF")
        first = _row(db, table)
        db.commit()
        count = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for stmt in (f"UPDATE {table} SET {first}={first}", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.IntegrityError, match=re.escape(TABLES[table])):
                db.execute(stmt)
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == count
    finally:
        db.close()


def test_every_trigger_of_the_ledger_is_documented_and_every_refusing_table_is_tested():
    scripts = "".join(p.read_text() for p in sorted((store.ROOT / "migrations").glob("*.sql")))
    triggers = re.findall(r"CREATE TRIGGER (\w+) BEFORE (?:UPDATE|DELETE) ON (\w+)", scripts)
    text = (ROOT / "docs" / "SCHEMA.md").read_text("utf-8")
    assert [t for t, _ in triggers if f"`{t}`" not in text] == []
    deletes = {table for t, table in triggers if re.search(rf"CREATE TRIGGER {t} BEFORE DELETE", scripts)}
    assert deletes == set(TABLES)  # release_build alone refuses only UPDATE (its build is replaced by a new id)


def test_a_new_source_revision_appends_and_becomes_current_without_touching_the_earlier_row():
    st = Studio()
    try:
        project = st.new_project("Blank")
        row = {"path": "notes/a", "scope": "s", "text": "one"}

        def add(*rows):
            return st.w(service.add_sources, st.actor, project, {"rows": list(rows), "requestId": st.key("s")})

        add(dict(row, revision=1))
        before = st.r(lambda db: [tuple(r) for r in db.execute("SELECT * FROM source_doc")])
        add(dict(row, revision=2, text="two"))
        assert st.r(lambda db: [tuple(r) for r in db.execute("SELECT * FROM source_doc WHERE version=1")]) == before
        listed = st.r(service.sources, st.actor, project)["sources"]
        assert [(s["revision"], s["current"]) for s in listed] == [(1, False), (2, True)]
        assert st.r(service.source_doc, project, "notes/a")["text"] == "two"
        assert st.r(service.source_doc, project, "notes/a", 1)["text"] == "one"
        # an older revision added later does not become current
        add(dict(row, path="notes/b", revision=3))
        add(dict(row, path="notes/b", revision=1, text="old"))
        assert st.r(service.source_doc, project, "notes/b")["revision"] == 3
        assert [s["current"] for s in st.r(service.sources, st.actor, project)["sources"]] == [False, True, False, True]
    finally:
        st.close()
