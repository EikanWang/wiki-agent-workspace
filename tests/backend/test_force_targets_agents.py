"""Pool repository targets as the manager, idea and worker agents see them (`force_manager`, `force_idea_agent`,
`force_ideas`): allowed target ids per pool (never local paths), a task's `target` required when its pool lists
several, defaulted to a sole one and refused for a pool without targets, preserved by plan / update parsing and by
saved drafts, and named in the worker's and the dependency briefs."""
import json

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_idea_agent as fia, force_ideas as fi, force_manager as fm
from backend.app.studio import force_runtime
from studio_support import Studio
from test_force_catalog import basic, force as lib_force, git_repo, pool as lib_pool, text_graph
from test_force_ideas import Agent, act, new, say
from test_force_targets import git, save as save_lib
from test_force_manager import mission, problems, task

APP = {"id": "app", "repo": "/srv/secret/checkouts/app", "revision": "main", "commit": "abc123def"}
DOCS = {"id": "docs", "repo": "/srv/secret/checkouts/docs-site"}
LIB = {"id": "lib", "repo": "/srv/secret/checkouts/lib", "revision": "v2"}


def targeted(tasks=None):
    """The manager test mission with two targets on `writers` and one on `analysts`."""
    m = mission(tasks=tasks)
    pools = m["snapshot"]["force"]["pools"]
    pools[0]["targets"] = [dict(LIB)]
    pools[1]["targets"] = [dict(APP), dict(DOCS)]
    return m


def spec(tid, pool, **kw):
    return {"id": tid, "title": f"Do {tid}", "pool": pool, "criteria": "done", **kw}


# ====================================================================== manager parsing
def test_specs_default_a_sole_target_require_one_of_several_and_keep_it():
    m = targeted()
    got = fm.specs(m, [spec("a", "analysts"), spec("w", "writers", target="docs"),
                       spec("x", "analysts", target=" lib ")], "plan")
    assert [s.get("target") for s in got] == ["lib", "docs", "lib"]


@pytest.mark.parametrize("item, needle", [
    (spec("w", "writers"), "is required for pool `writers`; use one of `app`, `docs`"),
    (spec("w", "writers", target="/srv/secret/checkouts/app"), "is not a target of pool `writers`"),
    (spec("w", "writers", target=3), "is not a target of pool `writers`"),
    (spec("a", "analysts", target="app"), "is not a target of pool `analysts`; use one of `lib`"),
])
def test_specs_reject_missing_or_unknown_targets(item, needle):
    with pytest.raises(ApiError) as e:
        fm.specs(targeted(), [item], "plan")
    assert any(needle in p for p in problems(e)), problems(e)


def test_a_target_is_refused_for_a_pool_without_targets():
    with pytest.raises(ApiError) as e:
        fm.specs(mission(), [spec("a", "analysts", target="lib")], "plan")
    assert any("has no repository targets; omit `target`" in p for p in problems(e))
    assert "target" not in fm.specs(mission(), [spec("a", "analysts", target="")], "plan")[0]


def test_plan_and_update_replies_keep_the_target_through_the_scheduler():
    m = targeted()
    fm.apply(m, "plan", json.dumps({"tasks": [spec("w", "writers", target="app"), spec("a", "analysts")]}))
    assert [(t["id"], t.get("target")) for t in m["tasks"]] == [("w", "app"), ("a", "lib")]
    fm.apply(m, "update", json.dumps({"tasks": [spec("d", "writers", target="docs", dependsOn=["w"])]}))
    assert m["tasks"][-1]["target"] == "docs"
    before = json.dumps(m, sort_keys=True)
    with pytest.raises(ApiError):
        fm.apply(m, "update", json.dumps({"tasks": [spec("e", "writers")]}))
    assert json.dumps(m, sort_keys=True) == before


def test_a_targeted_task_is_not_retried_in_another_pool():
    attempts = [{"id": "a1", "worker": "writers:1", "status": "failed", "error": "boom"}]
    m = targeted([task("w", "failed", pool="writers", target="app", attempts=attempts),
                  task("p", "failed", pool="analysts", target="lib", attempts=list(attempts))])
    with pytest.raises(ApiError) as e:
        fm.actions(m, [{"action": "retry", "task": "w", "worker": "analysts:1"}], "update")
    assert any("stays in pool `writers`" in p for p in problems(e))
    assert fm.actions(m, [{"action": "retry", "task": "w", "worker": "writers:3"}], "update")[0]["worker"] == "writers:3"
    assert fm.actions(m, [{"action": "retry", "task": "w", "worker": ""}], "update")[0]["worker"] == ""
    plain = mission(tasks=[task("q", "failed", pool="analysts", attempts=list(attempts))])
    plain["snapshot"]["force"]["pools"][1]["targets"] = [dict(APP)]
    with pytest.raises(ApiError):  # nor moved into a pool whose tasks name targets
        fm.actions(plain, [{"action": "retry", "task": "q", "worker": "writers:1"}], "update")


# ====================================================================== manager and worker prompts
def test_manager_prompt_lists_target_ids_per_pool_but_no_paths():
    m = targeted([task("w", "submitted", pool="writers", target="docs")])
    for phase in ("plan", "update"):
        text = fm.prompt(m, phase)
        assert "pool `writers`" in text and "target required, one of `app`, `docs`" in text
        assert "target `lib` (the default)" in text
        assert "target `app` repository `app` at `main` (commit `abc123def`)" in text
        assert "/srv/secret" not in text
    assert "`target` is a target id of" in fm.prompt(m, "plan")
    assert "pool `writers` target `docs`" in fm.prompt(m, "update")


def test_worker_and_dependency_briefs_name_the_selected_target():
    dep = task("w", "accepted", pool="writers", target="docs",
               attempts=[{"id": "a0", "worker": "writers:1", "status": "completed", "output": "DOCS DONE"}])
    lib = task("l", "accepted", pool="analysts", target="lib",
               attempts=[{"id": "a0", "worker": "analysts:1", "status": "completed", "output": "LIB DONE"}])
    mine = task("r", "running", ["w", "l"], pool="analysts", target="lib")
    m = targeted([dep, lib, mine])
    m["snapshot"]["force"]["pools"][1]["name"] = "W" * 3000  # a long position must not push the target out
    m["snapshot"]["force"]["pools"][0]["name"] = "A" * 3000
    # the analysts' template works in a shared folder: a targeted task still works in its target's worktree
    text = fm.work_prompt(m, mine, {"id": "a1", "worker": "analysts:1", "template": "res"})
    assert ("Your working directory is a dedicated Git worktree of the repository target `lib` repository `lib` "
            "at `v2` on this task's own branch") in text
    assert "shared by all workers" not in text
    # each dependency names its own pool's target, with repository and commit, in its (bounded) detail
    assert "- `w` [accepted] pool `writers` target `docs` repository `docs-site`: Do w" in text
    assert "- `l` [accepted] pool `analysts` target `lib` repository `lib` at `v2`: Do l" in text
    assert "DOCS DONE" in text and "/srv/secret" not in text
    long = targeted([dict(dep, target="app"), task("r", "running", ["w"], pool="writers", target="app")])
    long["snapshot"]["force"]["pools"][1]["targets"][0].update(revision="r" * 5000, commit="c" * 5000)
    brief = fm.work_prompt(long, long["tasks"][1], {"id": "a1", "worker": "writers:1", "template": "wri"})
    assert "r" * 81 not in brief and "c" * 65 not in brief and "target `app` repository `app` at `" in brief
    untargeted = mission(tasks=[task("a", "running")])
    plain = fm.work_prompt(untargeted, untargeted["tasks"][0], {"id": "a1", "worker": "analysts:1", "template": "res"})
    assert "repository target" not in plain and "shared by all workers" in plain


def test_full_board_keeps_each_target_reference():
    ids = ['t' * 63 + suffix for suffix in 'ab']
    tasks = [task(f'd{i:063}', 'accepted', pool='writers', target=ids[i % 2], criteria='x' * 4000,
                  attempts=[dict(id=f'a{i}', status='completed', output='data' * 500)]) for i in range(128)]
    m = targeted(tasks)
    m['snapshot']['force']['pools'][1]['targets'] = [dict(id=i, repo='/tmp/app') for i in ids]
    m.update(notes=['note' * 1000] * 12, objective='x' * 16000)
    for phase in ('update', 'summary'):
        text = fm.prompt(m, phase)
        assert f"`{ids[0]}`, `{ids[1]}` [R2, R3]" in text
        assert all(f"`{t['id']}` [accepted] [R{2 + i % 2}]" in text for i, t in enumerate(tasks))
        assert text.endswith(fm._job(m, phase))


def test_full_board_with_maximum_pools_and_resources_keeps_references():
    pools = [dict(id=f'p{i:063}', name='n' * 100, template='res', max=1, concurrency=1,
                  targets=[dict(id=f'r{i:063}', repo='/tmp/app')],
                  slotResources={'1': {'add': [dict(id=f's{i}-{j}', kind='docs', name=f'{i}-{j}' + 'x' * 80)
                                                for j in range(2)]}})
             for i in range(64)]
    for i, pool in enumerate(pools):
        if i % 6:
            pool['reportsTo'] = pools[i - 1]['id']
    tasks = [task(f'd{i:063}', 'accepted', pool=pools[i % 64]['id'], target=f'r{i % 64:063}',
                  attempts=[dict(id=f'a{i}', status='completed', output='data' * 500)]) for i in range(128)]
    m = targeted(tasks)
    m['snapshot']['force']['pools'] = pools
    for t in m['snapshot']['templates']:
        t.update(instructions='i' * 8000, name='x' * 100, workflow='w' * 40)
    m.update(notes=['note' * 1000] * 12, objective='x' * 16000, events=[dict(message='e' * 300)] * 15)
    m['manager'] = [dict(phase=phase, status='rejected', error='X' * 5000) for phase in ('update', 'summary')]
    for phase in ('update', 'summary'):
        text = fm.prompt(m, phase)
        assert all(f"`{t['id']}` [accepted] [R{1 + i % 64}]" in text for i, t in enumerate(tasks))
        assert all(f'`r{i:063}` (the default) [R{i + 1}]' in text for i in range(64))
        assert text.endswith(fm._job(m, phase))


def test_large_dependency_brief_keeps_each_pool_and_target():
    pid = 'p' * 64
    targets = [dict(id=f't{i:063}', repo='/tmp/app') for i in range(16)]
    deps = [task(f'd{i:063}', 'accepted', pool=pid, target=targets[i % 16]['id'], criteria='x' * 4000,
                 attempts=[dict(id=f'a{i}', status='completed', output='data' * 500)]) for i in range(127)]
    mine = task('verify', 'running', [d['id'] for d in deps], pool='analysts', target='lib')
    m = targeted([*deps, mine])
    m['snapshot']['force']['pools'][1].update(id=pid, targets=targets)
    m.update(notes=['note' * 1000] * 100, objective='x' * 16000)
    text = fm.work_prompt(m, mine, dict(id='last', worker='analysts:1', template='res'))
    assert len(text) <= fm.PROMPT_LIMIT
    assert all(f"`{d['id']}` [accepted] pool `{pid}` target `{d['target']}`" in text for d in deps)


# ====================================================================== idea agent
def idea_force():
    f = json.loads(json.dumps(fia_force()))
    f["pools"][0]["targets"] = [dict(APP), dict(DOCS)]
    f["pools"][1]["targets"] = [dict(LIB)]
    return f


def fia_force():
    from test_force_idea_agent import force
    return force()


def test_validate_draft_requires_defaults_and_keeps_targets():
    f = idea_force()
    got = fia.validate_draft(f, "Ship it", [spec("b", "engineers", target="docs"), spec("v", "qa")])
    assert [t.get("target") for t in got["tasks"]] == ["docs", "lib"]
    with pytest.raises(ApiError) as e:
        fia.validate_draft(f, "Ship it", [spec("b", "engineers")])
    assert "target" in e.value.message and "`app`, `docs`" in e.value.message
    with pytest.raises(ApiError):
        fia.validate_draft(fia_force(), "Ship it", [spec("b", "engineers", target="app")])


def test_idea_prompt_lists_target_ids_and_draft_targets_without_paths():
    from test_force_idea_agent import catalog, thread
    c = catalog()
    c["forces"] = [idea_force()]
    th = thread(drafts=[{"id": "d1", "objective": "Ship", "tasks": [spec("b", "engineers", target="docs")]}])
    text = fia.build_prompt(th, c, c["forces"][0], "plan", "Go")
    assert "target required, one of `app`, `docs`" in text and "target `lib` (the default)" in text
    assert "`b` pool `engineers` target `docs`" in text and "`target` is a target id" in text
    assert "/srv/secret" not in text


def test_idea_prompt_puts_every_slot_of_a_targeted_pool_in_its_target_worktree():
    from test_force_idea_agent import catalog
    c = catalog()  # every template works in a scratch folder
    c["forces"] = [idea_force()]
    places, legend = fia._workspaces(fia._snapshot(c, c["forces"][0]))
    assert places.splitlines() == ["- `engineers`: 1-3 worktree of the task's target",
                                   "- `qa`: 1 worktree of the task's target"]
    assert "worktree" in legend and "scratch" not in legend
    c["forces"][0]["pools"][1].pop("targets")
    places, legend = fia._workspaces(fia._snapshot(c, c["forces"][0]))
    assert places.splitlines()[1] == "- `qa`: 1 scratch" and "scratch" in legend


# ====================================================================== saved drafts
@pytest.fixture
def agent(monkeypatch):
    return Agent(monkeypatch)


@pytest.fixture
def lab():
    s = Studio()
    s.new_project("Targets")
    s.role = s.component("role", "Reviewer", {"title": "Code reviewer", "tools": []})
    s.wf = s.component("workflow", "Worker", text_graph())
    yield s
    s.close()


def test_a_saved_draft_keeps_its_target_and_launches_on_the_frozen_commit(lab, agent, tmp_path):
    app, docs = git_repo(tmp_path / "app"), git_repo(tmp_path / "docs")
    git(docs, "tag", "v1")
    save_lib(lab, [lib_force(pools=[lib_pool("devs", "dev", targets=[
        {"id": "app", "repo": str(app)}, {"id": "docs", "repo": str(docs), "revision": "v1"}])])], basic(lab))
    t = new(lab)
    agent.replies.append({"text": "One.", "drafts": [{"objective": "Fix it",
                                                      "tasks": [spec("fix", "devs", target="app")]}]})
    t = say(lab, t, "plan", "Plan it")
    assert t["drafts"][0]["tasks"][0]["target"] == "app"
    d = t["drafts"][0]["id"]
    with pytest.raises(ApiError) as e:
        act(lab, t, "save", draft=d, objective="Fix", tasks=[spec("fix", "devs")])
    assert e.value.status == 422 and "target" in e.value.message
    t = act(lab, t, "save", draft=d, objective="Fix the docs",
            tasks=[spec("fix", "devs", target="docs"), spec("app", "devs", target="app", dependsOn=["fix"])])
    assert [x["target"] for x in t["drafts"][0]["tasks"]] == ["docs", "app"]
    assert lab.r(fi.thread, lab.actor, lab.project, t["id"]) == t
    frozen = {"app": git(app, "rev-parse", "HEAD"), "docs": git(docs, "rev-parse", "v1")}
    git(docs, "commit", "-q", "--allow-empty", "-m", "after the tag")
    t = act(lab, t, "launch", draft=d)
    git(app, "commit", "-q", "--allow-empty", "-m", "after the launch")
    m = lab.r(force_runtime.read, lab.actor, lab.project, t["mission"])
    assert [(x["id"], x["target"]) for x in m["tasks"]] == [("fix", "docs"), ("app", "app")]
    targets = {x["id"]: x for x in m["snapshot"]["force"]["pools"][0]["targets"]}
    assert {k: x["commit"] for k, x in targets.items()} == frozen
    brief = fm.work_prompt(m, m["tasks"][1], {"id": "a1", "worker": "devs:1", "template": "dev"})
    assert f"repository target `app` repository `app` (commit `{frozen['app']}`)" in brief
    assert f"pool `devs` target `docs` repository `docs` at `v1` (commit `{frozen['docs']}`)" in brief
    assert str(tmp_path) not in brief
