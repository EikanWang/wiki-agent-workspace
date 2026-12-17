"""Task Forces pool targets (`studio/force_catalog.py`): local Git checkouts a pool works on, checked when saved,
their commit resolved only in a launch snapshot, and never on a machine."""
import subprocess

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_catalog as fc, force_idea_agent, force_manager, force_runtime, force_schedule, service
from studio_support import Studio
from test_force_catalog import basic, force, git_repo, pool, template, text_graph


@pytest.fixture
def st():
    s = Studio()
    s.new_project("Targets")
    s.role = s.component("role", "Reviewer", {"title": "Code reviewer", "tools": []})
    s.wf = s.component("workflow", "Worker", text_graph())
    s.remote = s.component("workflow", "Remote", text_graph())
    yield s
    s.close()


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@e", *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    path = git_repo(tmp_path / "repo")
    git(path, "tag", "v1")
    git(path, "branch", "side")
    return path


def save(st, forces, templates=None, generation=None):
    if generation is None:
        generation = st.r(fc.catalog, st.actor, st.project)["generation"]
    return st.w(fc.save, st.actor, st.project, {"generation": generation, "templates": templates or basic(st),
                                                 "forces": forces, "requestId": st.key("ft")})


def refused(st, forces, code, templates=None):
    with pytest.raises(ApiError) as e:
        save(st, forces, templates)
    assert e.value.code == code, e.value.message
    return e.value


def targeted(*targets, **extra):
    return force(pools=[pool("devs", "dev", targets=list(targets), **extra)])


def test_targets_are_saved_portable_and_versioned(st, repo):
    got = save(st, [targeted({"id": "api", "repo": str(repo)}, {"id": "web", "repo": str(repo), "revision": "v1"})])
    assert got["forces"][0]["pools"][0]["targets"] == [{"id": "api", "repo": str(repo)},
                                                       {"id": "web", "repo": str(repo), "revision": "v1"}]
    assert got["forces"][0]["version"] == 1
    # an empty list is left out, like other empty pool settings, and changing targets bumps the version
    again = save(st, [targeted()])
    assert "targets" not in again["forces"][0]["pools"][0] and again["forces"][0]["version"] == 2
    assert save(st, [targeted()])["forces"][0]["version"] == 2


@pytest.mark.parametrize("target, code", [
    ("api", "bad_request"),
    ({"id": "bad id", "repo": "/x"}, "invalid_id"),
    ({"id": "api"}, "invalid_repo"),
    ({"id": "api", "repo": "rel/path"}, "invalid_repo"),
    ({"id": "api", "repo": "/a/../b"}, "invalid_repo"),
    ({"id": "api", "repo": "{repo}", "revision": "-x"}, "invalid_revision"),
    ({"id": "api", "repo": "{repo}", "revision": "a..b"}, "invalid_revision"),
    ({"id": "api", "repo": "{repo}", "revision": ""}, "invalid_revision"),
    ({"id": "api", "repo": "{repo}", "revision": 3}, "invalid_revision"),
    ({"id": "api", "repo": "{repo}", "revision": "nope"}, "revision_unknown"),
    ({"id": "api", "repo": "{repo}", "commit": "0" * 40}, "bad_request"),  # no commit authority for a client
    ({"id": "api", "repo": "{plain}"}, "repo_not_git"),
    ({"id": "api", "repo": "{repo}/sub"}, "repo_not_git"),
])
def test_invalid_targets_are_refused(st, repo, tmp_path, target, code):
    (tmp_path / "plain").mkdir()
    (repo / "sub").mkdir()
    if isinstance(target, dict) and isinstance(target.get("repo"), str):
        target = {**target, "repo": target["repo"].format(repo=repo, plain=tmp_path / "plain")}
    refused(st, [targeted(target)], code)


def test_target_list_bounds_and_unique_ids(st, repo):
    many = [{"id": f"t{i}", "repo": str(repo)} for i in range(fc.MAX_TARGETS + 1)]
    refused(st, [targeted(*many)], "bad_request")
    assert len(save(st, [targeted(*many[:-1])])["forces"][0]["pools"][0]["targets"]) == fc.MAX_TARGETS
    refused(st, [targeted({"id": "a", "repo": str(repo)}, {"id": "a", "repo": str(repo)})], "duplicate_id")
    two = force(pools=[pool("devs", "dev", targets=[{"id": "a", "repo": str(repo)}]),
                       pool("qa", "dev", targets=[{"id": "a", "repo": str(repo)}])])
    assert len(save(st, [two])["forces"][0]["pools"]) == 2  # each pool has its own choices


def test_maximum_target_ids_fit_the_manager_brief(st, repo):
    pools = [pool(f"p{i:063}", "dev", max=1, targets=[dict(id=f"t{i:063}", repo=str(repo))])
             for i in range(fc.MAX_FORCE_TARGETS)]
    got = save(st, [force(pools=pools)])
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    m = force_schedule.create("m1", st.project, "x" * 16000, snap)
    idea = force_idea_agent.build_prompt({}, got, got["forces"][0], "plan", "x" * 16000)
    for prompt in (idea, m["manager"][0]["prompt"]):
        assert len(prompt) <= force_manager.PROMPT_LIMIT
        assert all(p["id"] in prompt and p["targets"][0]["id"] in prompt for p in pools)
    pools[0]["targets"].append(dict(id="extra", repo=str(repo)))
    refused(st, [force(pools=pools)], "too_many_targets")


def test_target_uses_explicit_revision_and_does_not_need_template_checkout(st, repo, tmp_path):
    fallback = git_repo(tmp_path / "fallback")
    templates = basic(st)
    next(t for t in templates if t["id"] == "dev").update(workspace="worktree", repo=str(fallback))
    git(repo, "switch", "--orphan", "unborn")
    got = save(st, [targeted({"id": "api", "repo": str(repo), "revision": "v1"})], templates)
    fallback.rename(tmp_path / "moved")
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert snap["force"]["pools"][0]["targets"][0]["commit"] == git(repo, "rev-parse", "v1")
    got["forces"][0]["pools"].append(pool("also", "dev"))
    mixed = save(st, got["forces"], templates)
    with pytest.raises(ApiError) as exc:
        st.r(fc.snapshot, st.actor, st.project, "f1", mixed["generation"])
    assert exc.value.code == "repo_not_git"


def test_snapshot_freezes_the_commit_and_leaves_the_library_alone(st, repo):
    head = git(repo, "rev-parse", "HEAD")
    got = save(st, [targeted({"id": "api", "repo": str(repo)}, {"id": "old", "repo": str(repo), "revision": "v1"},
                             {"id": "side", "repo": str(repo), "revision": "side"})])
    git(repo, "commit", "-q", "--allow-empty", "-m", "next")
    new = git(repo, "rev-parse", "HEAD")
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert snap["force"]["pools"][0]["targets"] == [
        {"id": "api", "repo": str(repo), "commit": new},
        {"id": "old", "repo": str(repo), "revision": "v1", "commit": head},
        {"id": "side", "repo": str(repo), "revision": "side", "commit": head}]
    assert "commit" not in str(st.r(fc.catalog, st.actor, st.project)["forces"])
    # a revision gone since the save refuses the launch
    git(repo, "branch", "-D", "side")
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert e.value.code == "revision_unknown"


def test_snapshot_freezes_the_canonical_checkout_behind_a_symlink(st, repo, tmp_path):
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(repo), str(clone)], check=True)
    head = git(repo, "rev-parse", "HEAD")
    assert git(clone, "rev-parse", "HEAD") == head
    link = tmp_path / "current"
    link.symlink_to(repo)
    got = save(st, [targeted({"id": "api", "repo": str(link)})])
    first = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])["force"]["pools"][0]["targets"]
    assert first == [{"id": "api", "repo": str(repo.resolve()), "commit": head}]
    # the link moves to another clone at the same commit: the snapshot names the new checkout, not the link
    link.unlink()
    link.symlink_to(clone)
    second = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])["force"]["pools"][0]["targets"]
    assert second == [{"id": "api", "repo": str(clone.resolve()), "commit": head}]
    # the library keeps the path as given
    assert st.r(fc.catalog, st.actor, st.project)["forces"][0]["pools"][0]["targets"] == [
        {"id": "api", "repo": str(link)}]


def test_targets_refuse_machine_slots(st, repo):
    target = {"id": "api", "repo": str(repo)}
    lab = {"id": "lab", "kind": "machine", "name": "Lab", "machine": "lab"}
    refused(st, [targeted(target, slotResources={"2": {"add": [lab]}})], "target_remote")
    on_lab = [template("boss", st), template("dev", st, resources={"add": [lab]})]
    refused(st, [targeted(target)], "target_remote", on_lab)
    remote = [template("boss", st), template("dev", st), template("far", st, workflow=st.remote["revision"])]
    st.w(lambda db: db.execute("INSERT INTO workflow_machine(def_id,machine,timeout_seconds,set_by,set_seq) "
                               "VALUES(?,?,?,?,?)", (st.remote["definition"], "box", 60, st.actor, 1)))
    refused(st, [targeted(target, overrides={"1": "far"})], "target_remote", remote)
    # machine slots stay fine in a pool without targets
    assert save(st, [targeted(overrides={"1": "far"}, slotResources={"2": {"add": [lab]}})], remote)
    # a workflow assigned to a machine after the save refuses the launch
    got = save(st, [targeted(target)])
    st.w(lambda db: db.execute("INSERT INTO workflow_machine(def_id,machine,timeout_seconds,set_by,set_seq) "
                               "VALUES(?,?,?,?,?)", (st.wf["definition"], "box", 60, st.actor, 2)))
    with pytest.raises(ApiError) as e:
        st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert e.value.code == "target_remote"


def test_only_the_owner_sets_targets(st, repo, monkeypatch):
    target = {"id": "api", "repo": str(repo)}
    got = save(st, [targeted(target)])
    monkeypatch.setattr(service, "OWNER", "someone-else")
    monkeypatch.setattr(service, "require_cap", lambda *a: None)
    # an unchanged target is kept; a new one needs the owner
    assert save(st, [targeted(target)], generation=got["generation"])["forces"][0]["version"] == 1
    with pytest.raises(ApiError) as e:
        save(st, [targeted(target, {"id": "web", "repo": str(repo)})])
    assert e.value.status == 403


def test_launch_and_idea_drafts_accept_targets(st, repo):
    got = save(st, [targeted({"id": "api", "repo": str(repo)})])
    lib_force = got["forces"][0]
    draft = force_idea_agent.validate_draft(lib_force, "Fix the API", [{"id": "t1", "title": "Fix", "pool": "devs",
                                                                        "brief": "Fix the API"}])
    assert draft["tasks"] and draft["tasks"][0]["id"] == "t1"
    ideas = force_idea_agent._snapshot(st.r(fc.catalog, st.actor, st.project), lib_force)
    assert ideas["snapshot"]["force"]["pools"][0]["targets"] == [{"id": "api", "repo": str(repo)}]
    snap = st.r(fc.snapshot, st.actor, st.project, "f1", got["generation"])
    assert force_schedule.create("m1", st.project, "Fix the API", snap)["snapshot"] == snap
    mission = st.w(force_runtime.change, st.actor, st.project, None,
                   {"forceId": "f1", "generation": got["generation"], "objective": "Fix the API",
                    "requestId": "launch"})
    assert mission["id"]
