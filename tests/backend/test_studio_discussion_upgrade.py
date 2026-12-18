"""An existing store of schema 8 (made by the build before the Designer's discussions) with a wiki-reader project in
it: a reader and two checkers frozen as Agents, a workflow wiring them, a completed run. It shows *migration required* until it is
initialized (the Designer's Initialize, or `python -m backend.app.studio --server auto init`), and `initialize` then
adds migration 009 without changing a row of it: the same definitions, revisions, pins and run, the workflow still
runs, and the discussion works on it. No CLI is called."""
import copy
import shutil
import sqlite3

import pytest

from backend.app.studio import discussion, force_runner, host, service, store
from studio_support import Studio

TWO = "two checks must both pass; on a failure the problems are returned (no retry)"


def _dump(path):
    db = sqlite3.connect(path)
    have = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'copilot_*' AND name NOT GLOB 'planner_*' "
                                     "AND name NOT GLOB 'sqlite_*' AND name NOT GLOB 'force_*' AND name != 'schema_migration' "
                                      "AND name NOT IN ('workflow_machine', 'machine_call', 'definition_category', 'pending_dispatch')")]
    out = {}
    for t in have:  # without what 010_machines adds (run_meta.machine: NULL for the runs before it)
        cols = [c[1] for c in db.execute(f'PRAGMA table_info("{t}")') if (t, c[1]) != ("run_meta", "machine")]
        names = ",".join(f'"{c}"' for c in cols)
        out[t] = sorted(map(repr, db.execute(f'SELECT {names} FROM "{t}"').fetchall()))
    db.close()
    return out


def _wiki_reader(st):
    st.new_project("Wiki reader")
    draft = st.draft("workflow", "Answer from the wiki")
    out = st.w(discussion.realise, st.actor, st.project, draft["definition"], copy.deepcopy(discussion.PATTERNS[TWO]),
               service.empty_body("workflow"), None)
    assert service.errors_of(out["diagnostics"]) == []
    st.save(draft, out["body"])
    rev = st.freeze(draft)["revision"]
    return draft["definition"], rev, out["body"]


def _ask(st, rev):
    rid = st.launch(rev, {"question": st.input("question", "Text", "Who maintains the wiki?"),
                          "notes": st.input("notes", "Text", "ops/README.md: the ops team maintains it.")})
    run = st.run(rid)
    assert run["status"] == "completed", run
    return st.outputs(rid)


def test_dispatch_origin_upgrade_preserves_schema_17_reservations(tmp_path, monkeypatch):
    path = tmp_path / 'old.sqlite3'
    m17 = tmp_path / 'm17'
    m17.mkdir()
    for f in sorted(store.MIGRATIONS.glob('*.sql'))[:17]:
        shutil.copy(f, m17)
    with monkeypatch.context() as mp:
        mp.setattr(store.plan, '__defaults__', (m17,))
        mp.setattr(store.migrate, '__defaults__', (None, m17))
        assert store.initialize(path)['schema'] == 17
    rows = [('interrupted:3:lost', 'a'), ('pending', 'b')]
    db = sqlite3.connect(path)
    try:
        db.executemany('INSERT INTO pending_dispatch VALUES(?,?)', rows)
        db.commit()
    finally:
        db.close()
    assert store.initialize(path)['schema'] == 18
    db = sqlite3.connect(path)
    try:
        assert db.execute('SELECT * FROM pending_dispatch ORDER BY run_id').fetchall() == [
            (*r, None, None, None, None, None, None) for r in rows]
    finally:
        db.close()


def test_a_store_of_schema_8_upgrades_to_9_keeping_everything(tmp_path, monkeypatch):
    m8 = tmp_path / "m8"
    m8.mkdir()
    for f in sorted(store.MIGRATIONS.glob("00[1-8]_*.sql")):
        shutil.copy(f, m8)
    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(store.plan, "__defaults__", (m8,))
    monkeypatch.setattr(store.migrate, "__defaults__", (None, m8))
    # Schema 8 predated both Task Forces and dispatch reservations.
    monkeypatch.setattr(force_runner, 'check_engineering_dispatch', lambda h, root: None)
    monkeypatch.setattr(host, '_reserve_dispatch', lambda db, root, invocation, lease, op, provider, scope, attempt: None)
    old = Studio(path)
    def_id, rev, body = _wiki_reader(old)
    first = _ask(old, rev)
    project = old.project
    old.close()
    monkeypatch.undo()
    before = _dump(path)
    assert before["run_meta"] and before["revision"] and before["realised_definition"]
    db = sqlite3.connect(path)
    assert db.execute("SELECT max(version) FROM schema_migration").fetchone()[0] == 8
    assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='copilot_thread'").fetchone()
    db.close()
    # this build opens it only once it is initialized (the step an upgrade needs; nothing is lost without it)
    with pytest.raises(store.Invalid, match="migration required"):
        store.status(path)
    assert store.initialize(path)["schema"] == 18
    assert store.initialize(path)["schema"] == 18  # idempotent
    assert _dump(path) == before
    db = sqlite3.connect(path)
    assert db.execute("SELECT count(*) FROM run_meta WHERE machine IS NOT NULL").fetchone()[0] == 0
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.execute("SELECT count(*) FROM copilot_thread").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM planner_thread").fetchone()[0] == 0  # 012_project_agent
    assert db.execute("SELECT count(*) FROM pending_dispatch").fetchone()[0] == 0
    for table in ("force_catalog", "force_mission", "force_dispatch", "force_lesson"):
        assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0  # 013_task_forces
    db.close()
    new = Studio(path)
    new.project = project
    try:
        # the frozen workflow still runs as before
        assert set(_ask(new, rev)) == set(first)
        # and the discussion works on it: a conversation, a preview of a change made from the working copy
        t = new.w(discussion.create_thread, new.actor, {"workflow": def_id, "requestId": "t1"})
        assert new.r(discussion.list_threads, new.actor, def_id)["threads"][0]["thread"] == t["thread"]
        agents = new.r(discussion._agents, new.actor, project)
        shown = new.r(discussion._named, project, body, agents)
        assert shown["nodes"]["Accuracy"]["handler"] == "agent:Accuracy check"
        res = new.w(discussion.preview, new.actor, project, def_id, {"agents": [], "workflow": shown}, body, None)
        assert service.errors_of(res["diagnostics"]) == [] and res["body"] == body and res["agents"] == []
    finally:
        new.close()
