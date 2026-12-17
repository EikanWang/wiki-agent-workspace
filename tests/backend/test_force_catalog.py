"""Task Forces library (`studio/force_catalog.py`): the pinnable roles and workflows, saving templates and forces with
generation checks and versions, and independent launch snapshots whose pins are checked again."""
import copy
import shutil
import subprocess

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_catalog as fc, planner, service, store
from studio_support import Studio


def test_upgrade_preserves_project_agent_and_frozen_components(tmp_path, monkeypatch):
    """Open a real v12 store, then let the owner add task forces to the same project."""
    migrations = tmp_path / "v12"
    migrations.mkdir()
    for script in sorted(store.MIGRATIONS.glob("*.sql"))[:12]:
        shutil.copy(script, migrations)
    path = tmp_path / "prior.sqlite3"
    with monkeypatch.context() as patch:
        patch.setattr(store.plan, "__defaults__", (migrations,))
        patch.setattr(store.migrate, "__defaults__", (None, migrations))
        patch.setattr(planner, "_refusal", lambda provider: [])
        prior = Studio(path)
        try:
            project = prior.new_project("Existing project")
            role = prior.component("role", "Reviewer", {"title": "Code reviewer", "tools": []})
            workflow = prior.component("workflow", "Worker", text_graph())
            thread = prior.w(planner.create_thread, prior.actor, {"provider": "opencode", "requestId": "prior"})
        finally:
            prior.close()
    with pytest.raises(store.Invalid, match="migration required"):
        store.status(path)
    assert store.initialize(path)["schema"] == 16
    upgraded = Studio(path)
    try:
        assert upgraded.r(planner.thread_view, upgraded.actor, thread["thread"]) == thread
        upgraded.project, upgraded.role, upgraded.wf = project, role, workflow
        assert save(upgraded, basic(upgraded), [force()], generation=0)["generation"] == 1
        assert upgraded.r(lambda db: db.execute("PRAGMA foreign_key_check").fetchall()) == []
    finally:
        upgraded.close()


def test_upgrade_keeps_existing_task_force_and_mission(tmp_path, monkeypatch):
    from backend.app.studio import force_ideas, force_runtime, force_starter

    migrations = tmp_path / "v14"
    migrations.mkdir()
    for script in sorted(store.MIGRATIONS.glob("*.sql"))[:14]:
        shutil.copy(script, migrations)
    path = tmp_path / "missions.sqlite3"
    with monkeypatch.context() as patch:
        patch.setattr(store.plan, "__defaults__", (migrations,))
        patch.setattr(store.migrate, "__defaults__", (None, migrations))
        before = Studio(path)
        try:
            project = before.new_project("Reports")
            catalog = before.w(force_starter.create, before.actor, project, {"generation": 0, "requestId": "example"})
            launch = {"forceId": catalog["forces"][0]["id"], "generation": catalog["generation"],
                      "objective": "Review reports", "requestId": "first"}
            mission = before.w(force_runtime.change, before.actor, project, None, launch)
        finally:
            before.close()
    assert store.initialize(path)["schema"] == 16
    after = Studio(path)
    try:
        assert after.r(fc.catalog, after.actor, project)["forces"] == catalog["forces"]
        assert after.w(force_runtime.change, after.actor, project, None, launch) == mission
        assert after.r(force_ideas.overview, after.actor, project)["threads"] == []
        assert after.r(lambda db: db.execute("PRAGMA foreign_key_check").fetchall()) == []
    finally:
        after.close()


def git_repo(path, commit=True):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if commit:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q", "--allow-empty", "-m", "c"],
                       cwd=path, check=True)
    return path


def text_graph(port="task", evidence=False, end="core.text-end@1"):
    data = {port: {"type": "Text", "input": port}, "out": {"type": "Text"}}
    if evidence:
        data["evidence"] = {"type": "Text", "input": "evidence"}
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "End", "returns": ["completed"], "data": data,
            "nodes": {"End": {"kind": "end", "handler": end, "in": {"text": port}, "out": {"text": "out"}}}}


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Forces")
    s.role = s.component("role", "Reviewer", {"title": "Code reviewer", "tools": []})
    s.untitled = s.component("role", "Planner", {"title": "", "tools": []})
    s.wf = s.component("workflow", "Worker", text_graph())
    s.qa = s.component("workflow", "Asker", text_graph("question", evidence=True))
    yield s
    s.close()


def template(tid, st, **extra):
    return {"id": tid, "name": tid.title(), "role": st.role["revision"], "workflow": st.wf["revision"],
            "instructions": "Do it well.", "workspace": "scratch", **extra}


def pool(pid, tpl, **extra):
    return {"id": pid, "name": pid.title(), "template": tpl, "min": 0, "max": 2, "concurrency": 1, **extra}


def force(fid="f1", pools=None, **extra):
    return {"id": fid, "name": "Team", "version": 0, "manager": "boss", "pools": pools or [pool("devs", "dev")],
            "concurrency": 2, "budget": 50, "maxTasks": 10, "maxAttempts": 2, "review": True, "failFast": False,
            **extra}


def save(st, templates, forces, generation=None, key=None):
    if generation is None:
        generation = st.r(fc.catalog, st.actor, st.project)["generation"]
    return st.w(fc.save, st.actor, st.project, {"generation": generation, "templates": templates, "forces": forces,
                                                 "requestId": key or st.key("fc")})


def refused(st, templates, forces, code):
    with pytest.raises(ApiError) as e:
        save(st, templates, forces)
    assert e.value.code == code, e.value.message
    return e.value


def basic(st):
    return [template("boss", st), template("dev", st)]


def test_catalog_lists_roles_and_text_workflows_only(st):
    st.component("workflow", "Counter", {**text_graph("msg"), "data": {
        "n": {"type": "Integer", "input": "n"}, "msg": {"type": "Text", "literal": "hi"}, "out": {"type": "Text"}}})
    st.component("workflow", "Two", {**text_graph(), "data": {"task": {"type": "Text", "input": "task"},
                                                              "question": {"type": "Text", "input": "question"},
                                                              "out": {"type": "Text"}}})
    v2 = st.edit(st.wf["revision"], lambda b: b["data"].update(evidence={"type": "Text", "input": "evidence"}))
    got = st.r(fc.catalog, st.actor, st.project)
    assert got["generation"] == 0 and got["templates"] == [] and got["forces"] == []
    assert [(c["name"], c["number"]) for c in got["roles"]] == [("Reviewer", 1), ("Planner", 1)]
    assert [(c["name"], c["number"]) for c in got["workflows"]] == [("Worker", 1), ("Worker", 2), ("Asker", 1)]
    assert got["workflows"][1]["revision"] == v2["revision"]
    assert st.r(fc.ports, st.actor, st.project, st.wf["revision"]) == ["task"]
    assert st.r(fc.ports, st.actor, st.project, v2["revision"]) == ["task", "evidence"]
    assert st.r(fc.ports, st.actor, st.project, st.qa["revision"]) == ["question", "evidence"]
    with pytest.raises(ApiError) as e:
        st.r(fc.ports, st.actor, st.project, st.role["revision"])
    assert e.value.status == 404


def test_save_versions_and_generation(st):
    got = save(st, basic(st), [force()])
    assert got["generation"] == 1 and got["forces"][0]["version"] == 1
    assert got["templates"][1] == template("dev", st)
    # unchanged force keeps its version; a changed one gets the next
    same = save(st, got["templates"], got["forces"])
    assert same["generation"] == 2 and same["forces"][0]["version"] == 1
    changed = save(st, got["templates"], [force(budget=60, version=1), force("f2")])
    assert [f["version"] for f in changed["forces"]] == [2, 1]
    # a stale generation is a conflict and changes nothing
    with pytest.raises(ApiError) as e:
        save(st, basic(st), [], generation=1)
    assert e.value.status == 409 and e.value.code == "stale_generation"
    assert st.r(fc.catalog, st.actor, st.project)["generation"] == 3


def test_template_changes_bump_only_forces_using_them(st):
    templates = basic(st) + [template("other", st)]
    forces = [force(), force("f2", pools=[pool("o", "other")]),
              force("f3", pools=[pool("d", "dev", overrides={"2": "other"})])]
    got = save(st, templates, forces)
    assert [f["version"] for f in got["forces"]] == [1, 1, 1]
    templates[2]["instructions"] = "Changed."
    got = save(st, templates, got["forces"])
    assert [f["version"] for f in got["forces"]] == [1, 2, 2]
    templates[0]["name"] = "Chief"  # the manager of every force
    got = save(st, templates, got["forces"])
    assert [f["version"] for f in got["forces"]] == [2, 3, 3]
    templates.append(template("spare", st))  # used by no force
    got = save(st, templates, got["forces"])
    assert [f["version"] for f in got["forces"]] == [2, 3, 3]


def test_override_order_does_not_change_versions(st):
    templates = basic(st) + [template("other", st), template("extra", st)]
    devs = pool("devs", "dev", max=10, overrides={"2": "other", "10": "extra"})
    got = save(st, templates, [force(pools=[devs])])
    assert got["forces"][0]["version"] == 1
    for _ in range(2):  # saved again as read back (overrides in their stored order)
        got = save(st, got["templates"], got["forces"])
        assert got["forces"][0]["version"] == 1
    assert got["forces"][0]["pools"][0]["overrides"] == {"2": "other", "10": "extra"}


def test_save_refuses_malformed_top_level(st):
    for body in ({"generation": 0, "templates": {}, "forces": []}, {"generation": 0, "templates": [], "forces": "x"},
                 {"generation": "0", "templates": [], "forces": []}):
        with pytest.raises(ApiError) as e:
            st.w(fc.save, st.actor, st.project, body)
        assert e.value.status == 400


def test_save_replays_request(st):
    body = {"generation": 0, "templates": basic(st), "forces": [force()], "requestId": "same"}
    first = st.w(fc.save, st.actor, st.project, dict(body))
    again = st.w(fc.save, st.actor, st.project, dict(body))
    assert again.get("replayed") and again["generation"] == first["generation"] == 1
    with pytest.raises(ApiError) as e:
        st.w(fc.save, st.actor, st.project, {**body, "forces": []})
    assert e.value.code == "request_conflict"


@pytest.mark.parametrize("change, code", [
    (lambda t, f: f[0].update(manager="nobody"), "unknown_template"),
    (lambda t, f: f[0]["pools"][0].update(template="nobody"), "unknown_template"),
    (lambda t, f: f[0]["pools"][0].update(min=3), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(concurrency=3), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(max=33), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides={"3": "boss"}), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides={"1": "ghost"}), "unknown_template"),
    (lambda t, f: f[0].update(pools=[]), "no_pools"),
    (lambda t, f: f[0].update(pools=[pool(f"p{i}", "dev", max=32) for i in range(3)]), "too_many_slots"),
    (lambda t, f: f[0].update(pools=[pool("a", "dev", reportsTo="b"), pool("b", "dev", reportsTo="a")]),
     "reporting_cycle"),
    (lambda t, f: f[0].update(pools=[pool("a", "dev", reportsTo="zz")]), "unknown_pool"),
    (lambda t, f: f[0].update(pools=[pool("a", "dev"), pool("a", "dev")]), "duplicate_id"),
    (lambda t, f: f[0].update(budget=513), "bad_request"),
    (lambda t, f: f[0].update(maxAttempts=6), "bad_request"),
    (lambda t, f: f[0].update(maxTasks=0), "bad_request"),
    (lambda t, f: f[0].update(concurrency=33), "bad_request"),
    (lambda t, f: f[0].update(review="yes"), "bad_request"),
    (lambda t, f: f[0].update(id="a:b"), "invalid_id"),
    (lambda t, f: f.append(copy.deepcopy(f[0])), "duplicate_id"),
    (lambda t, f: t[1].update(id="dev.x"), "invalid_id"),
    (lambda t, f: t[1].update(name=" "), "bad_request"),
    (lambda t, f: t[1].update(name="x" * 101), "bad_request"),
    (lambda t, f: t[1].update(instructions="x" * 8001), "bad_request"),
    (lambda t, f: t[1].update(workspace="home"), "bad_request"),
    (lambda t, f: t[0].update(workspace="shared"), "manager_workspace"),
    (lambda t, f: t.append(dict(t[1])), "duplicate_id"),
    (lambda t, f: f[0].update(manager=["boss"]), "invalid_id"),
    (lambda t, f: f[0].update(manager={"a": 1}), "invalid_id"),
    (lambda t, f: f[0]["pools"][0].update(template=["dev"]), "invalid_id"),
    (lambda t, f: f[0]["pools"][0].update(reportsTo=["x"]), "invalid_id"),
    (lambda t, f: f[0]["pools"][0].update(overrides={"1": ["boss"]}), "invalid_id"),
    (lambda t, f: f[0]["pools"][0].update(overrides=[]), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides=None), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides=""), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides=0), "bad_request"),
    (lambda t, f: f[0]["pools"][0].update(overrides=False), "bad_request"),
    (lambda t, f: f[0].update(pools={"a": 1}), "bad_request"),
    (lambda t, f: f[0].update(pools=["x"]), "bad_request"),
    (lambda t, f: t[1].update(workspace=["scratch"]), "bad_request"),
    (lambda t, f: t.append(["x"]), "bad_request"),
    (lambda t, f: f.append("x"), "bad_request"),
])
def test_save_refuses_invalid_library(st, change, code):
    templates, forces = basic(st), [force()]
    change(templates, forces)
    refused(st, templates, forces, code)
    assert st.r(fc.catalog, st.actor, st.project)["generation"] == 0


def test_hierarchy_depth_and_overrides(st):
    chain = [pool("p1", "dev")] + [pool(f"p{i}", "dev", reportsTo=f"p{i - 1}") for i in range(2, 7)]
    got = save(st, basic(st), [force(pools=chain)])
    assert got["forces"][0]["pools"][5]["reportsTo"] == "p5"
    refused(st, got["templates"], [force(pools=chain + [pool("p7", "dev", reportsTo="p6")])], "too_deep")
    p = pool("devs", "dev", overrides={"2": "boss", "1": "dev"})
    got = save(st, got["templates"], [force(pools=[p])])
    assert got["forces"][0]["pools"][0]["overrides"] == {"2": "boss"}


def test_pins_must_be_project_roles_and_text_workflows(st):
    counter = st.component("workflow", "Counter", {**text_graph("msg"), "data": {
        "n": {"type": "Integer", "input": "n"}, "msg": {"type": "Text", "literal": "hi"}, "out": {"type": "Text"}}})
    refused(st, [template("boss", st, workflow=counter["revision"])], [], "workflow_unavailable")
    refused(st, [template("boss", st, role=st.wf["revision"])], [], "role_unavailable")
    refused(st, [template("boss", st, workflow=st.role["revision"])], [], "workflow_unavailable")
    other = st.project
    st.new_project("Other")
    foreign = st.component("role", "Foreign", {"title": "X", "tools": []})
    st.project = other
    refused(st, [template("boss", st, role=foreign["revision"])], [], "role_unavailable")


def test_worktree_repo_and_machine_combinations(st, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    repo = git_repo(tmp_path / "repo")
    refused(st, basic(st) + [template("wt", st, workspace="worktree")], [], "invalid_repo")
    refused(st, basic(st) + [template("wt", st, workspace="worktree", repo="rel/path")], [], "invalid_repo")
    refused(st, basic(st) + [template("wt", st, workspace="worktree", repo=str(plain))], [], "repo_not_git")
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / ".git").write_text("not a git dir\n")
    refused(st, basic(st) + [template("wt", st, workspace="worktree", repo=str(fake))], [], "repo_not_git")
    empty = git_repo(tmp_path / "empty", commit=False)
    refused(st, basic(st) + [template("wt", st, workspace="worktree", repo=str(empty))], [], "repo_not_git")
    (repo / "sub").mkdir()
    refused(st, basic(st) + [template("wt", st, workspace="worktree", repo=str(repo / "sub"))], [], "repo_not_git")
    got = save(st, basic(st) + [template("wt", st, workspace="worktree", repo=str(repo)),
                                template("sh", st, workspace="shared", repo="/ignored")], [])
    assert got["templates"][2]["repo"] == str(repo) and "repo" not in got["templates"][3]
    st.w(lambda db: db.execute("INSERT INTO workflow_machine(def_id,machine,timeout_seconds,set_by,set_seq) "
                               "VALUES(?,?,?,?,?)", (st.qa["definition"], "box", 60, st.actor, 1)))
    refused(st, got["templates"] + [template("rm", st, workflow=st.qa["revision"], workspace="shared")], [],
            "machine_workspace")
    got = save(st, got["templates"] + [template("rm", st, workflow=st.qa["revision"])], [])
    assert got["templates"][-1]["workflow"] == st.qa["revision"]


def test_snapshot_is_independent_and_revalidated(st):
    templates = basic(st) + [template("odd", st, role=st.untitled["revision"]), template("unused", st)]
    forces = [force(pools=[pool("devs", "dev", overrides={"2": "odd"})])]
    got = save(st, templates, forces)
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert snap["force"] == got["forces"][0]
    assert [t["id"] for t in snap["templates"]] == ["boss", "dev", "odd"]
    assert snap["roleNames"] == {st.role["revision"]: "Code reviewer", st.untitled["revision"]: "Planner"}
    snap["force"]["pools"].clear()
    snap["templates"][0]["name"] = "changed"
    again = st.r(fc.catalog, st.actor, st.project)
    assert again["forces"][0]["pools"] and again["templates"][0]["name"] == "Boss"
    later = save(st, got["templates"], [force(budget=9, pools=forces[0]["pools"])])
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert e.value.code == "stale_generation"
    assert st.r(fc.snapshot, st.actor, st.project, "f1", later["generation"])["force"]["budget"] == 9
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "nope", later["generation"])
    assert e.value.status == 404
    # an archived workflow is no longer pinnable: the launch is refused
    st.w(service.archive, st.actor, st.wf["definition"])
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "f1", later["generation"])
    assert e.value.code == "workflow_unavailable"


def test_snapshot_rechecks_repository(st, tmp_path):
    repo = git_repo(tmp_path / "repo")
    templates = basic(st) + [template("wt", st, workspace="worktree", repo=str(repo))]
    got = save(st, templates, [force(pools=[pool("devs", "wt")])])
    assert st.r(fc.snapshot, st.actor, st.project, "f1", 1)["templates"][1]["repo"] == str(repo)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/none\n")  # HEAD without a commit
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert e.value.code == "repo_not_git"
