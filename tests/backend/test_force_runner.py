"""Task force attempts as Studio runs (`studio/force_runner.py`): each attempt freezes its prompt into the pinned
workflow's Text input, is reserved with its workspace (`force_dispatch`) and its live agent turns, also those of a
nested workflow, start in that workspace: an empty scratch folder per attempt (always for the manager), one shared
folder per mission, or a Git worktree per task that leaves the user's checkout untouched. The CLI is the fake
opencode of tests/fakes: no live call, no credential."""
import asyncio
import datetime as dt
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_runner, force_runtime, routes, runs, service
from backend.app.workflows.engine import Fail
from conftest import make_workspace
from test_studio_routes import Http, init

LIVE = {"provider": "opencode", "model": "fake/alpha"}
WORKER = {"inputs": {"task": "Text"}, "outputs": {"answer": "Text"}, "outcomes": {"done": ["answer"]}}


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _queue(*answers: str) -> None:
    (_state() / "opencode_replies.json").write_text(json.dumps([
        "```json\n" + json.dumps({"outcome": "done", "data": {"answer": a}}) + "\n```" for a in answers]))


def _turns() -> list[dict]:
    f = _state() / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def flat(handler):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Work", "returns": ["completed"],
            "data": {"task": {"type": "Text", "input": "task"}, "answer": {"type": "Text"}, "text": {"type": "Text"}},
            "nodes": {"Work": {"kind": "agent", "handler": handler, "in": {"task": "task"}, "out": {"answer": "answer"},
                               "next": {"done": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "answer"},
                              "out": {"text": "text"}}}}


def caller(child):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Call", "returns": ["completed"],
            "data": {"task": {"type": "Text", "input": "task"}, "c": {"type": "Text"}, "text": {"type": "Text"}},
            "nodes": {"Call": {"kind": "workflowAgent", "workflow": {"id": child["definition"], "revision": child["number"]},
                               "in": {"task": "task"}, "out": {"text": "c"}, "next": {"completed": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "c"}, "out": {"text": "text"}}}}


def template(tid, workflow, workspace="scratch", repo=None):
    return {"id": tid, "name": tid, "role": "role-rev", "workflow": workflow, "instructions": "Do it.",
            "workspace": workspace, **({"repo": repo} if repo else {})}


def mission(project, templates, mid="m1"):
    return {"id": mid, "project": project, "objective": "Ship it",
            "snapshot": {"force": {"id": "f", "name": "Force", "manager": "boss", "budget": 20, "pools": []},
                         "templates": templates, "roleNames": {}}, "tasks": [], "manager": []}


def attempt(aid, tid, prompt=None):
    return {"id": aid, "worker": "pool:1", "template": tid, "status": "running", "started": 1,
            **({"prompt": prompt} if prompt else {})}


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def stubs(monkeypatch):
    monkeypatch.setattr(force_runner, "_work_prompt", lambda m, task, a: f"Work on {task['id']}: {task['title']}")


async def _app(running_app, settings):
    settings.workflows = {"live_models": True}
    handle = await running_app()
    api = handle.api
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Forces", "requestId": "p1"}))["project"]
    a = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n1", "name": "Worker"})
    r = await api.post(f"{h.base}/agents/{a['definition']}/apply",
                       json={"requestId": "a1", "baseRevision": a["revision"], "liveModel": LIVE, "interface": WORKER})
    assert r.status_code == 201, r.text
    child = await h.component(p, "workflow", "Work", flat(r.json()["handler"]))
    nested = await h.component(p, "workflow", "Nested", caller(child))
    return handle.ctx, routes._host(handle.ctx, "author-a"), p, child["revision"], nested["revision"]


async def _run(ctx, host, m, task, a):
    got = await asyncio.to_thread(force_runner.launch, ctx, host, m, task, a)
    await asyncio.to_thread(runs.start_reserved, host, got["run"])
    await runs.drive(host, got["run"])
    return got, await asyncio.to_thread(force_runner.outcome, host, got["run"])


async def test_each_attempt_works_in_its_own_workspace_and_replays_to_the_same_run(running_app, settings, tmp_path,
                                                                                    stubs):
    ctx, host, p, work, nested = await _app(running_app, settings)
    repo = tmp_path / "checkout"
    make_workspace(repo)
    before = (git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "status", "--porcelain"))
    m = mission(p, [template("boss", work), template("solo", work), template("team", nested, "shared"),
                    template("coder", work, "worktree", str(repo))])
    t1, t2 = {"id": "t1", "title": "first"}, {"id": "t2", "title": "second"}
    _queue("plan", "one", "two", "three", "four", "five", "six")
    boss, out = await _run(ctx, host, m, None, attempt("a0", "boss", "Plan the mission"))
    assert out == {"status": "completed", "output": "plan"}
    s1, _ = await _run(ctx, host, m, t1, attempt("a1", "solo"))
    s2, _ = await _run(ctx, host, m, t1, attempt("a2", "solo"))
    sh1, out = await _run(ctx, host, m, t1, attempt("a3", "team"))
    assert out == {"status": "completed", "output": "three"}  # through the nested workflow
    sh2, _ = await _run(ctx, host, m, t2, attempt("a4", "team"))
    # The CLI reloads the persisted assignment before entering a worktree on each turn.
    attempts = [attempt("a5", "coder"), attempt("a6", "coder")]
    m.update(status="running", created=service.now(), tasks=[dict(t1, attempts=attempts)])
    host.session.write(force_runtime._store, m)
    w1, _ = await _run(ctx, host, m, t1, attempts[0])
    w2, _ = await _run(ctx, host, m, t1, attempts[1])  # a retry continues in the task's worktree

    root = settings.state_dir / "task-forces" / "author-a" / "m1"
    assert boss["workspace"] == str(root / "scratch" / "a0")
    assert len({boss["workspace"], s1["workspace"], s2["workspace"], sh1["workspace"], w1["workspace"]}) == 5
    assert sh1["workspace"] == sh2["workspace"] == str(root / "shared")
    assert w1["workspace"] == w2["workspace"] and Path(w1["workspace"]).parent == root / "worktrees"
    turns = _turns()
    assert [t["cwd"] for t in turns] == [boss["workspace"], s1["workspace"], s2["workspace"], sh1["workspace"],
                                         sh2["workspace"], w1["workspace"], w2["workspace"]]
    assert "Plan the mission" in turns[0]["prompt"] and "Work on t1: first" in turns[1]["prompt"]
    assert f"Workspace: {w1['workspace']}" in turns[5]["prompt"]
    # the worktree is the checkout's, on the task's own branch; the checkout itself is untouched
    assert git(w1["workspace"], "rev-parse", "--abbrev-ref", "HEAD") == "waw-force/m1/t1"
    assert (Path(w1["workspace"]) / "README.md").is_file()
    assert (git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "status", "--porcelain")) == before
    # a replay after a crash: the same run and workspace, nothing launched again
    again = await asyncio.to_thread(force_runner.launch, ctx, host, m, t1, attempt("a1", "solo"))
    assert again == s1
    rows = host.session.read(lambda db: db.execute(
        "SELECT attempt_id, run_id, workspace FROM force_dispatch ORDER BY attempt_id").fetchall())
    assert [(r[0], r[1]) for r in rows] == [(x, g["run"]) for x, g in
                                            zip(["a0", "a1", "a2", "a3", "a4", "a5", "a6"],
                                                [boss, s1, s2, sh1, sh2, w1, w2])]
    host.session.write(lambda db: db.execute("DELETE FROM force_mission WHERE mission_id=?", (m["id"],)))
    with pytest.raises(Fail, match="Mission not found"):
        force_runner.cwd_of(host, w1["run"])


async def test_outcomes_lookup_and_normal_runs(running_app, settings, stubs):
    ctx, host, p, work, _ = await _app(running_app, settings)
    m = mission(p, [template("solo", work)])
    got = await asyncio.to_thread(force_runner.launch, ctx, host, m, {"id": "t1", "title": "x"}, attempt("a1", "solo"))
    await asyncio.to_thread(runs.start_reserved, host, got["run"])
    assert force_runner.outcome(host, got["run"])["status"] == "running"
    runs.cancel(host, service.OWNER, got["run"])
    assert force_runner.outcome(host, got["run"])["status"] == "cancelled"
    assert force_runner.cwd_of(host, got["run"]) == got["workspace"]
    os.rmdir(got["workspace"])
    with pytest.raises(Fail):  # a gone workspace never falls back to another folder
        force_runner.cwd_of(host, got["run"])
    # a normal Studio run is no force run: its CLI keeps its own scratch folder
    iv = host.session.write(lambda db: service.freeze_input(
        db, service.OWNER, {"project": p, "port": "task", "type": "Text", "value": "hi", "requestId": "plain-in"}))
    plain = await asyncio.to_thread(runs.launch, host, service.OWNER, {"project": p, "revision": work,
                                                                 "inputs": {"task": iv["inputVersion"]},
                                                                 "requestId": "plain"})
    assert force_runner.cwd_of(host, plain["run"]) is None
    runs.cancel(host, service.OWNER, plain["run"])


class Clock:
    """The runs' clock: a test says how long each agent call takes on it."""

    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)

    def advance(self, seconds):  # a retry's delay passes on this clock, never on the wall clock
        self.t += seconds


async def test_a_live_agent_step_may_take_as_long_as_its_calls_and_a_failed_run_says_why(running_app, settings, stubs,
                                                                                         monkeypatch):
    """Issue #8: a step of a live Agent may take as long as its calls may (an answer and one re-ask, each within the
    Model's 300 s and a 30 s margin: 660 s), not the run policy's 60 s. A slower step is retried, and when its retries
    are spent the attempt's error is the run's own message, not only its exit reason."""
    from backend.app.studio.impls import hostcli

    ctx, host, p, work, _ = await _app(running_app, settings)
    host.clock = clock = Clock()
    real, took = hostcli.HostCliProvider.answer, []

    def slow(self, *args, **kwargs):
        got = real(self, *args, **kwargs)
        clock.t += took[-1]
        return got

    monkeypatch.setattr(hostcli.HostCliProvider, "answer", slow)
    m, task = mission(p, [template("solo", work)]), {"id": "t1", "title": "slow"}
    _queue("in time", "late", "late again", "too late")
    took.append(200)
    _, out = await _run(ctx, host, m, task, attempt("a1", "solo"))
    assert out == {"status": "completed", "output": "in time"} and len(_turns()) == 1
    took.append(661)
    _, out = await _run(ctx, host, m, task, attempt("a2", "solo"))
    assert out == {"status": "failed",
                   "error": "the run ended failed: Work: the attempt took 661 s (limit 660 s) (after 2 retries)"}
    assert len(_turns()) == 4  # each late answer was discarded and the step asked again


def _stub(tmp_path):
    return SimpleNamespace(settings=SimpleNamespace(state_dir=tmp_path / "state")), SimpleNamespace(path=Path("s.sqlite3"))


def test_machine_runs_take_only_scratch_and_worktrees_need_a_checkout_top(tmp_path):
    ctx, h = _stub(tmp_path)
    repo = tmp_path / "repo"
    make_workspace(repo)
    m = mission("p", [template("solo", "w"), template("team", "w", "shared"),
                      template("coder", "w", "worktree", str(repo)),
                      template("inner", "w", "worktree", str(repo / "docs")),
                      template("plain", "w", "worktree", str(tmp_path))])
    task = {"id": "t1"}
    assert force_runner.workspace(ctx, h, m, task, attempt("a1", "solo"), remote=True) == ""
    assert force_runner.workspace(ctx, h, m, None, attempt("a2", "coder"), remote=True) == ""  # the manager: scratch
    for tid in ("team", "coder"):
        with pytest.raises(ApiError) as exc:
            force_runner.workspace(ctx, h, m, task, attempt("a3", tid), remote=True)
        assert exc.value.code == "workspace_unsupported"
    for tid in ("inner", "plain"):
        with pytest.raises(ApiError) as exc:
            force_runner.workspace(ctx, h, m, task, attempt("a4", tid))
        assert exc.value.code == "workspace_repo"
    # a folder in the worktree's place that is not a worktree of the checkout is never taken over
    path = Path(force_runner.workspace(ctx, h, m, task, attempt("a5", "coder")))
    git(repo, "worktree", "remove", str(path))
    path.mkdir()
    (path / "mine.txt").write_text("keep")
    with pytest.raises(ApiError) as exc:
        force_runner.workspace(ctx, h, m, task, attempt("a6", "coder"))
    assert exc.value.code == "workspace_failed" and (path / "mine.txt").read_text() == "keep"
    # an unsafe id becomes a stable digest segment, never a path
    odd = Path(force_runner.workspace(ctx, h, mission("p", [template("solo", "w")], mid="../x"), task,
                                      attempt("a:1/..", "solo")))
    assert odd.is_relative_to(tmp_path / "state" / "task-forces") and ".." not in odd.parts


def test_repository_target_checks_launch_commit_on_recovery_and_retry(tmp_path):
    ctx, h = _stub(tmp_path)
    repo = tmp_path / "repo"
    make_workspace(repo)
    git(repo, "commit", "--allow-empty", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    m = mission("p", [template("coder", "w")])
    target = {"id": "core", "repo": str(repo), "commit": base}
    m["snapshot"]["force"]["pools"] = [{"id": "pool", "targets": [target]}]
    t = {"id": "t1", "pool": "pool", "target": "core"}
    a = attempt("a1", "coder")
    with pytest.raises(ApiError, match="scratch"):
        force_runner.workspace(ctx, h, m, t, a, remote=True)
    a["workspace"] = force_runner.workspace(ctx, h, m, t, a)
    folder = Path(a["workspace"])
    git(folder, "commit", "--allow-empty", "-m", "worker fix")
    force_runner.validate_reserved(m, t, a)
    git(folder, "reset", "--soft", "HEAD~2")
    with pytest.raises(ApiError, match="launch commit"):
        force_runner.validate_reserved(m, t, a)
    with pytest.raises(ApiError, match="launch commit"):
        force_runner.workspace(ctx, h, m, t, attempt("a2", "coder"))
    assert git(folder, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD~1")


def test_a_reused_worktree_must_still_be_on_its_task_branch(tmp_path):
    ctx, h = _stub(tmp_path)
    repo = tmp_path / "repo"
    make_workspace(repo)
    m = mission("p", [template("coder", "w", "worktree", str(repo))])
    task = {"id": "t1"}
    path = Path(force_runner.workspace(ctx, h, m, task, attempt("a1", "coder")))
    assert force_runner.workspace(ctx, h, m, task, attempt("a2", "coder")) == str(path)  # on its branch: reused
    (path / "work.txt").write_text("in progress")
    for move, why in ((["switch", "-c", "elsewhere"], "on elsewhere"), (["switch", "--detach"], "detached")):
        git(path, *move)
        with pytest.raises(ApiError) as exc:
            force_runner.workspace(ctx, h, m, task, attempt("a3", "coder"))
        assert exc.value.code == "workspace_failed" and why in exc.value.message
        # nothing is checked out or cleaned: the worktree stays where it was moved, its work kept
        assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == ("elsewhere" if why != "detached" else "HEAD")
        assert (path / "work.txt").read_text() == "in progress"


def test_cwd_lookup_treats_only_a_missing_table_as_no_force_run():
    import sqlite3

    def host(error):
        def read(fn, *args):
            raise sqlite3.OperationalError(error)
        return SimpleNamespace(session=SimpleNamespace(read=read))

    assert force_runner.cwd_of(host("no such table: force_dispatch"), "run-1") is None
    for error in ("database is locked", "no such table: run_meta", "disk I/O error"):
        with pytest.raises(sqlite3.OperationalError, match=error):
            force_runner.cwd_of(host(error), "run-1")


def test_a_reserved_attempt_is_checked_against_its_recorded_workspace_without_changes(tmp_path):
    ctx, h = _stub(tmp_path)
    repo = tmp_path / "repo"
    make_workspace(repo)
    before = (git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "status", "--porcelain"))
    other = tmp_path / "other"
    make_workspace(other)
    m = mission("p", [template("solo", "w"), template("coder", "w", "worktree", str(repo))])
    task = {"id": "t1"}
    a = attempt("a1", "coder")
    a["workspace"] = force_runner.workspace(ctx, h, m, task, a)
    path = Path(a["workspace"])
    force_runner.validate_reserved(m, task, a)  # on its branch: fine
    force_runner.validate_reserved(m, task, {**attempt("a2", "solo"), "workspace": ""})  # on a machine: nothing
    s = attempt("a3", "solo")
    s["workspace"] = force_runner.workspace(ctx, h, m, task, s)
    force_runner.validate_reserved(m, task, s)
    force_runner.validate_reserved(m, None, {**attempt("a4", "coder"), "workspace": s["workspace"]})  # manager
    (path / "work.txt").write_text("in progress")
    for move, why in ((["switch", "-c", "elsewhere"], "on elsewhere"), (["switch", "--detach"], "detached")):
        git(path, *move)
        with pytest.raises(ApiError) as exc:
            force_runner.validate_reserved(m, task, a)
        assert exc.value.code == "workspace_failed" and why in exc.value.message
        assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == ("elsewhere" if why != "detached" else "HEAD")
        assert (path / "work.txt").read_text() == "in progress"
    git(path, "switch", "waw-force/m1/t1")
    force_runner.validate_reserved(m, task, a)
    # the template now names another checkout, or another task's folder is recorded: refused
    moved = mission("p", [template("coder", "w", "worktree", str(other))])
    for mm, tt in ((moved, task), (m, {"id": "t2"})):
        with pytest.raises(ApiError) as exc:
            force_runner.validate_reserved(mm, tt, a)
        assert exc.value.code == "workspace_failed"
    # a plain folder in the recorded place, or none at all
    git(repo, "worktree", "remove", "--force", str(path))
    path.mkdir()
    with pytest.raises(ApiError) as exc:
        force_runner.validate_reserved(m, task, a)
    assert exc.value.code == "workspace_failed" and "not a worktree" in exc.value.message
    path.rmdir()
    for x in (a, s):
        if x is s:
            Path(s["workspace"]).rmdir()
        with pytest.raises(ApiError) as exc:
            force_runner.validate_reserved(m, task, x)
        assert exc.value.code == "workspace_unavailable"
    assert (git(repo, "rev-parse", "--abbrev-ref", "HEAD"), git(repo, "status", "--porcelain")) == before


def pair(write_handler, read_handler):
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Write", "returns": ["completed"],
            "data": {"task": {"type": "Text", "input": "task"}, "w": {"type": "Text"}, "r": {"type": "Text"},
                     "text": {"type": "Text"}},
            "nodes": {"Write": {"kind": "agent", "handler": write_handler, "in": {"task": "task"}, "out": {"answer": "w"},
                                "next": {"done": {"node": "Read"}}},
                      "Read": {"kind": "agent", "handler": read_handler, "in": {"task": "w"}, "out": {"answer": "r"},
                               "next": {"done": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "r"}, "out": {"text": "text"}}}}


async def test_only_an_agent_that_edits_files_writes_and_only_in_its_force_workspace(running_app, settings, tmp_path,
                                                                                    stubs):
    from backend.app.models import Job

    from backend.app.studio import quickagent

    ctx, host, p, _, _ = await _app(running_app, settings)

    def agent(name, **extra):
        return host.session.write(lambda db: quickagent.create_agent(db, service.OWNER, p, {
            "name": name, "interface": WORKER, "instructions": f"{name.upper()} instructions.", "liveModel": LIVE,
            **extra}))

    writer = agent("Writer", workspace="write")
    reader = agent("Reader")
    body = host.session.read(lambda db: service.get_revision(db, service.OWNER, writer["revision"]))["body"]
    assert body["workspace"] == "write"
    assert "workspace" not in host.session.read(lambda db: service.get_revision(db, service.OWNER,
                                                                                reader["revision"]))["body"]
    wf = host.session.write(lambda db: _freeze_workflow(db, p, pair(writer["handler"], reader["handler"])))
    repo = tmp_path / "checkout"
    make_workspace(repo)
    m = mission(p, [template("coder", wf, "worktree", str(repo)), template("solo", wf)])
    t1 = {"id": "t1", "title": "first"}
    attempts = [attempt("a1", "coder"), attempt("a2", "solo")]
    m.update(status="running", created=service.now(), tasks=[dict(t1, attempts=attempts)])
    host.session.write(force_runtime._store, m)
    _queue("w1", "r1", "w2", "r2", "w3", "r3")
    wt, out = await _run(ctx, host, m, t1, attempts[0])
    assert out == {"status": "completed", "output": "r1"}
    scratch, _ = await _run(ctx, host, m, t1, attempts[1])
    iv = host.session.write(lambda db: service.freeze_input(
        db, service.OWNER, {"project": p, "port": "task", "type": "Text", "value": "hi", "requestId": "plain-in"}))
    plain = await asyncio.to_thread(runs.launch, host, service.OWNER, {"project": p, "revision": wf,
                                                                 "inputs": {"task": iv["inputVersion"]},
                                                                 "requestId": "plain"})
    await runs.drive(host, plain["run"])
    with ctx.db.read() as s:
        jobs = [(j.prompt, json.loads(j.context_json)) for j in
                s.query(Job).filter(Job.kind == "agentsys").order_by(Job.created_at).all()]
    assert len(jobs) == 6
    who = ["WRITER" if "WRITER instructions." in pr else "READER" for pr, _ in jobs]
    assert who == ["WRITER", "READER"] * 3
    common = git(wt["workspace"], "rev-parse", "--path-format=absolute", "--git-common-dir")
    # in the worktree the writer may change the worktree and commit in the checkout's Git folder; the reader reads
    assert "_read_only" not in jobs[0][1] and jobs[0][1]["_cwd"] == wt["workspace"]
    assert jobs[0][1]["_writable"] == [wt["workspace"], str(Path(common).resolve())]
    assert jobs[1][1]["_read_only"] is True and "_writable" not in jobs[1][1]
    # a scratch attempt: the writer may change its own folder only
    assert "_read_only" not in jobs[2][1] and jobs[2][1]["_writable"] == [scratch["workspace"]]
    assert jobs[3][1]["_read_only"] is True
    # outside a task force it reads like every Agent
    assert all(c["_read_only"] is True and "_writable" not in c for _, c in jobs[4:])


def _freeze_workflow(db, project, body):
    d = service.create_draft(db, service.OWNER, {"project": project, "kind": "workflow", "name": "Pair", "body": body,
                                                 "layout": {}, "requestId": "pair-d"})
    return service.freeze(db, service.OWNER, d["draft"], {"generation": d["generation"],
                                                          "requestId": "pair-f"})["revision"]
