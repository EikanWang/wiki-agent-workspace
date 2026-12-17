"""AGENTS.md components of Agent Studio (`studio/agentsmd.py`): a versioned Markdown instruction file, project-wide or
per Agent, that an Agent is given in order (the project's first when it inherits them, then its own), pinned at exact
revisions when the Agent is frozen, delivered in the system message of every model call with the CLI's own AGENTS.md
discovery turned off, previewed with what the CLI still loads, and carried through export / import. An Agent without
a choice is unchanged: same release, same request. Isolated store, fake providers only."""
import json

import pytest

from backend.app import instructions
from backend.app.errors import ApiError
from backend.app.studio import agentsmd, compose, quickagent as qa, release, service, store
from backend.app.studio.store import packages_root
from backend.app.workflows.native import runtime
from studio_support import Studio


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Blank")
    yield s
    s.close()


def md(st, name, text, scope="agent"):
    return st.component("agentsmd", name, {"text": text, "scope": scope})


def new(st, **body):
    return st.w(qa.create_agent, st.actor, st.project, dict(body, requestId=st.key("na")))


def apply(st, a, **body):
    return st.w(qa.apply_agent, st.actor, a["definition"], dict(body, requestId=st.key("ap"), baseRevision=a["revision"]))


def errors(st, kind, body):
    return [d for d in st.r(service.validate_component, st.project, kind, body) if d.get("severity", "error") == "error"]


def handler(st, a):
    """The realised handler of an Agent revision."""
    with store.connection(st.path) as db:
        row = release._rev(db, a["revision"])
        cl = release.collect(db, "agent", json.loads(row["body"]), release._pins(db, a["revision"]), a["revision"])
        reg = release.build(cl, packages_root(st.path), service.reader(db))
    return cl, reg.handlers[release.agent_handler_name(a["revision"])]


def request(h):
    return runtime.build_request(h, {}, "skill text", {"package": "p", "digest": "d"}, [])


def test_the_component_is_validated_and_versioned(st):
    assert errors(st, "agentsmd", {"text": "", "scope": "agent"})[0]["code"] == "empty_agents_md"
    assert errors(st, "agentsmd", {"text": "x" * (instructions.MAX_FILE + 1)})[0]["code"] == "agents_md_too_large"
    assert errors(st, "agentsmd", {"text": "Be brief.", "scope": "team"})[0]["path"] == "scope"
    one = md(st, "Style", "# Style\nBe brief.")
    two = st.edit(one["revision"], lambda b: b.update(text="# Style\nBe very brief."))
    assert (one["number"], two["number"]) == (1, 2)
    assert [i["kind"] for i in st.r(service.catalog, st.actor, st.project)] == ["agentsmd"]
    assert service.empty_body("agentsmd") == {"text": "", "scope": "agent"}


def test_an_agent_without_a_choice_is_unchanged(st):
    a = new(st)
    cl, h = handler(st, a)
    assert "agentsmd" not in cl.identity() and "agentsMdOrder" not in cl.identity()
    assert h.role.agents_md == () and h.role.isolate is False
    req = request(h)
    assert "agentsMd" not in req and "AGENTS.md" not in req["messages"][0]["content"]


def test_the_files_are_given_in_order_project_wide_first(st):
    team = md(st, "Team", "Team rules.", "project")
    other = md(st, "Alpha project", "Alpha rules.", "project")
    own = md(st, "Own", "Own rules.")
    a = new(st)
    b = apply(st, a, agentsMd={"inherit": True, "files": [own["revision"], team["revision"]]})
    # the inherited project files (by name, without those picked) are pinned in the body when frozen
    assert b["body"]["agentsMd"]["inherited"] == [other["revision"]]
    pins = st.r(lambda db: release._pins(db, b["revision"]))
    assert agentsmd.order(pins) == [other["revision"], own["revision"], team["revision"]]
    cl, h = handler(st, b)
    assert [n for n, _ in h.role.agents_md] == ["Alpha project r1", "Own r1", "Team r1"] and h.role.isolate
    req = request(h)
    sysmsg = req["messages"][0]["content"]
    assert sysmsg.index("Alpha rules.") < sysmsg.index("Own rules.") < sysmsg.index("Team rules.")
    assert "Project instructions (AGENTS.md)" in sysmsg
    assert req["agentsMd"]["isolate"] is True and [f["name"] for f in req["agentsMd"]["files"]] == [
        "Alpha project r1", "Own r1", "Team r1"]
    assert "agentsmd" in cl.identity()
    # isolation can be turned off; the files stay
    c = apply(st, b, agentsMd={"inherit": False, "files": [own["revision"]], "isolate": False})
    assert "inherited" not in c["body"]["agentsMd"]
    _, h = handler(st, c)
    assert h.role.isolate is False and [n for n, _ in h.role.agents_md] == ["Own r1"]


def test_pins_are_exact_and_a_project_change_is_a_new_revision_on_the_next_freeze(st):
    team = md(st, "Team", "Rules v1.", "project")
    a = apply(st, new(st), agentsMd={"inherit": True, "files": []})
    assert a["body"]["agentsMd"]["inherited"] == [team["revision"]]
    team2 = st.edit(team["revision"], lambda b: b.update(text="Rules v2."))
    _, h = handler(st, a)
    assert h.role.agents_md == (("Team r1", "Rules v1."),)  # the frozen Agent keeps the revision it pinned
    pv = st.r(agentsmd.preview, st.actor, st.project, {"revision": a["revision"]})
    assert pv["stale"] and any(d["code"] == "stale_agents_md" for d in pv["diagnostics"])
    b = apply(st, a, instructions=a["body"]["instructions"])
    assert b["number"] == a["number"] + 1 and b["body"]["agentsMd"]["inherited"] == [team2["revision"]]
    assert not st.r(agentsmd.preview, st.actor, st.project, {"revision": b["revision"]})["stale"]
    # a project file turned per-Agent (or archived) is no longer inherited
    st.edit(team2["revision"], lambda x: x.update(scope="agent"))
    assert st.r(service.project_agentsmd, st.project) == []


def test_the_choice_is_checked(st):
    own = md(st, "Own", "Own rules.")
    a = new(st)
    for bad, code in [({"files": "x"}, "invalid_agents_md"), ({"inherit": "yes"}, "invalid_agents_md"),
                      ({"files": [own["revision"], own["revision"]]}, "duplicate_agents_md"),
                      ({"files": [], "extra": 1}, "invalid_agents_md"), ("on", "invalid_agents_md")]:
        with pytest.raises(ApiError) as e:
            apply(st, a, agentsMd=bad)
        assert e.value.details["diagnostics"][0]["code"] == code, bad
    with pytest.raises(ApiError) as e:
        apply(st, a, agentsMd={"files": [a["body"]["model"]]})  # not an AGENTS.md revision
    assert e.value.details["diagnostics"][0]["code"] == "missing_pin"
    body = dict(a["body"], agentsMd={"files": [own["revision"]] * 2})
    assert errors(st, "agent", body)[0]["path"] == "agentsMd.files"


def test_the_preview_shows_the_effective_files_and_what_the_cli_still_loads(st, monkeypatch):
    team = md(st, "Team", "Team rules.", "project")
    own = md(st, "Own", "Own rules.")
    pv = st.r(agentsmd.preview, st.actor, st.project, {"agentsMd": {"inherit": True, "files": [own["revision"]]}})
    assert [(f["name"], f["inherited"]) for f in pv["files"]] == [("Team", True), ("Own", False)]
    assert pv["prompt"].index("Team rules.") < pv["prompt"].index("Own rules.")
    assert pv["isolate"] and pv["bytes"] == len("Team rules.") + len("Own rules.")
    assert st.r(agentsmd.project_files, st.actor, st.project)[0]["revision"] == team["revision"]
    assert agentsmd.warnings("antigravity", True)[0]["code"] == "isolation_limited"
    assert agentsmd.warnings("opencode", True, mode="server")[0]["code"] == "isolation_limited"
    assert [d["code"] for d in agentsmd.warnings("opencode", True)] == ["isolation_remote"]  # a launch may be remote
    assert agentsmd.warnings("opencode", True, remote=True)[0]["code"] == "isolation_limited"
    assert agentsmd.warnings("opencode", False)[0]["code"] == "not_isolated"
    assert agentsmd.warnings(None, True) == []
    # a live Model chosen but not applied yet: its CLI decides
    pv = st.r(agentsmd.preview, st.actor, st.project, {"agentsMd": {"files": []}, "liveModel": {"provider": "codex"}})
    assert pv["cli"] == "codex"
    monkeypatch.setattr(instructions, "MAX_TOTAL", 15)
    pv = st.r(agentsmd.preview, st.actor, st.project, {"agentsMd": {"inherit": True, "files": [own["revision"]]}})
    assert pv["diagnostics"][0]["code"] == "agents_md_too_large"


def test_export_and_import_keep_the_files_and_their_pins(st):
    team = md(st, "Team", "Rules v1.", "project")
    own = md(st, "Own", "Own rules.")
    a = apply(st, new(st), agentsMd={"inherit": True, "files": [own["revision"]]})
    st.edit(team["revision"], lambda b: b.update(text="Rules v2."))  # after the Agent froze: it keeps r1
    doc = st.r(compose.export_project, st.actor, st.project)
    got = st.w(compose.import_project, st.actor, {"document": doc, "name": "Copy", "requestId": st.key("im")})
    new_rev = got["revisions"][a["revision"]]
    with store.connection(st.path) as db:
        body = json.loads(release._rev(db, new_rev)["body"])
        order = agentsmd.order(release._pins(db, new_rev))
    assert body["agentsMd"]["inherited"] == [got["revisions"][team["revision"]]]
    assert order == [got["revisions"][team["revision"]], got["revisions"][own["revision"]]]
    _, h = handler(st, {"revision": new_rev})
    assert h.role.agents_md == (("Team r1", "Rules v1."), ("Own r1", "Own rules."))


async def test_routes_and_a_live_call_turn_off_the_clis_own_discovery(api, settings, tmp_path):
    from test_studio_live_agent import LIVE, _finish, _queue, _reply, _turns
    from test_studio_new_agent import CHECKER, READER, flat_graph
    from test_studio_routes import Http, init

    settings.workflows = {"live_models": True}
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Wiki", "requestId": "p1"}))["project"]
    f = tmp_path / "AGENTS.md"
    f.write_text("# Imported\nCite the file you answer from.\n")
    imp = await h.ok("post", "/agents-md/import", {"path": str(f)})
    assert imp["origin"]["path"] == str(f) and imp["text"].startswith("# Imported")
    bad = await h.api.post(f"{h.base}/agents-md/import", json={"path": str(tmp_path / "notes.txt")})
    assert bad.status_code == 400
    m = await h.component(p, "agentsmd", "Wiki rules", {"text": imp["text"], "scope": "project", "origin": imp["origin"]})
    r = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n1", "name": "Reader"})
    c = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n2", "name": "Checker"})
    r = await h.ok("post", f"/agents/{r['definition']}/apply", {"requestId": "a1", "baseRevision": r["revision"],
                   "liveModel": LIVE, "interface": READER, "agentsMd": {"inherit": True, "files": []}})
    c = await h.ok("post", f"/agents/{c['definition']}/apply", {"requestId": "a2", "baseRevision": c["revision"],
                   "liveModel": LIVE, "interface": CHECKER})
    pv = await h.ok("post", f"/projects/{p}/agents-md/preview", {"revision": r["revision"]})
    assert pv["cli"] == "opencode" and [x["revision"] for x in pv["files"]] == [m["revision"]]
    assert (await h.ok("get", f"/projects/{p}/agents-md"))["files"][0]["name"] == "Wiki rules"
    w = await h.component(p, "workflow", "Wiki reader", flat_graph(r, c))
    ins = {"question": await h.input(p, "question", "Text", "Who maintains it?"),
           "evidence": await h.input(p, "evidence", "Text", "ops/README.md: ops.")}
    _queue(_reply("done", {"answer": "Ops (ops/README.md)."}), _reply("done", {"verdict": "Supported.", "ok": True}))
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    got = await _finish(h, run["run"])
    assert got["status"] == "completed", got
    reader, checker = _turns()
    assert "Cite the file you answer from." in reader["prompt"] and "Wiki rules r1" in reader["prompt"]
    assert reader["standalone"] and reader["env"].get("OPENCODE_DISABLE_PROJECT_CONFIG") == "1"
    # the Checker chose nothing: no AGENTS.md text and no isolation, as before
    assert "Cite the file you answer from." not in checker["prompt"]
    assert "OPENCODE_DISABLE_PROJECT_CONFIG" not in checker["env"]


def test_every_refresh_of_the_inherited_pins_is_validated_as_it_is_published(st, monkeypatch):
    team = md(st, "Team", "Team rules.", "project")
    a = apply(st, new(st), agentsMd={"inherit": True, "files": []})
    assert a["body"]["agentsMd"]["inherited"] == [team["revision"]]
    md(st, "Zeta", "z" * 40, "project")  # a new project-wide file makes the refreshed list too large
    monkeypatch.setattr(instructions, "MAX_TOTAL", 30)
    with pytest.raises(ApiError) as e:  # Apply: the files of now are checked, not the revision's old pins
        apply(st, a, instructions="Again.")
    assert e.value.details["diagnostics"][0]["code"] == "agents_md_too_large"
    with store.connection(st.path) as db:  # any other path that publishes with a refresh is refused the same way
        d = service.definition(db, a["definition"])
        with pytest.raises(ApiError) as e:
            service.publish_revision(db, st.actor, d, dict(a["body"], instructions="Other."), {})
        assert e.value.details["diagnostics"][0]["code"] == "agents_md_too_large"
        # an import keeps the pins it carries
        kept = service.publish_revision(db, st.actor, d, dict(a["body"], instructions="Other."), {}, refresh=False)
        assert json.loads(release._rev(db, kept["revision"])["body"])["agentsMd"]["inherited"] == [team["revision"]]
    monkeypatch.setattr(instructions, "MAX_TOTAL", 256 * 1024)
    # a project-wide file that is no longer project-wide drops out of the next revision instead of failing it
    st.edit(team["revision"], lambda b: b.update(scope="agent"))
    b = apply(st, dict(a, revision=kept["revision"]), instructions="Again.")
    assert b["body"]["agentsMd"]["inherited"] == [st.r(service.project_agentsmd, st.project)[0][1]]


def test_a_host_file_is_read_bounded_and_a_read_error_is_a_diagnostic(tmp_path, monkeypatch):
    import os

    big = tmp_path / "AGENTS.md"
    big.write_text("x" * 100)
    monkeypatch.setattr(instructions, "MAX_FILE", 10)
    with pytest.raises(ApiError) as e:
        agentsmd.read_host_file(str(big))
    assert e.value.code == "agents_md_too_large" and e.value.details["diagnostics"][0]["path"] == "path"
    monkeypatch.setattr(instructions, "MAX_FILE", 1000)
    assert agentsmd.read_host_file(str(big))["text"] == "x" * 100
    if os.geteuid() != 0:
        big.chmod(0)
        try:
            with pytest.raises(ApiError) as e:
                agentsmd.read_host_file(str(big))
            assert e.value.status == 400 and e.value.code == "agents_md_unreadable"
        finally:
            big.chmod(0o644)


def test_a_store_at_the_task_forces_schema_upgrades_to_agentsmd_keeping_its_rows(tmp_path, monkeypatch):
    import shutil
    import sqlite3

    old = tmp_path / "migrations"
    old.mkdir()
    for f in sorted(store.MIGRATIONS.glob("*.sql"))[:13]:  # main before AGENTS.md: 001…013_task_forces
        shutil.copy(f, old / f.name)
    assert sorted(store.MIGRATIONS.glob("*.sql"))[12].name == "013_task_forces.sql"
    assert sorted(store.MIGRATIONS.glob("*.sql"))[13].name == "014_agentsmd.sql"
    path = tmp_path / "studio.db"
    plan = store.plan
    monkeypatch.setattr(store, "plan", lambda folder=old: plan(folder))  # a store made by main's build
    store.migrate(path, old)
    store.seed(path)
    monkeypatch.undo()
    with pytest.raises(store.Invalid, match="migration required"):
        store.status(path)
    db = sqlite3.connect(path)
    db.execute("INSERT INTO project(project_id,name) VALUES('p1','P')")
    db.execute("INSERT INTO definition(def_id,project_id,kind,name,archived,created_by,created_seq) "
               "VALUES('ag_1','p1','agent','A',0,'me',1)")
    db.execute("INSERT INTO force_catalog(project_id,generation,body) VALUES('p1',1,'{}')")
    with pytest.raises(sqlite3.IntegrityError):  # the Task Forces schema has no AGENTS.md kind yet
        db.execute("INSERT INTO definition(def_id,project_id,kind,name,archived,created_by,created_seq) "
                   "VALUES('ag_2','p1','agentsmd','M',0,'me',2)")
    db.commit()
    db.close()
    assert store.initialize(path)["schema"] == 16
    db = sqlite3.connect(path)
    assert db.execute("SELECT max(version) FROM schema_migration").fetchone()[0] == 16
    assert db.execute("SELECT kind,name FROM definition WHERE def_id='ag_1'").fetchone() == ("agent", "A")
    assert db.execute("SELECT body FROM force_catalog WHERE project_id='p1'").fetchone() == ("{}",)
    db.execute("INSERT INTO definition(def_id,project_id,kind,name,archived,created_by,created_seq) "
               "VALUES('ag_2','p1','agentsmd','M',0,'me',2)")
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    db.close()
