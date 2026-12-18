"""Engineering issues through Studio Task Forces (backend/app/engineering_force.py): real store, real mission driver
and workflow engine, real Git worktrees; only each worker's reply is scripted (it acts in its own worktree)."""
import asyncio
import subprocess
from pathlib import Path

import pytest

from backend.app import engineering_force as ef
from backend.app.errors import ApiError
from backend.app.studio import force_runtime, host, service

GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def git(cwd, *args) -> str:
    return subprocess.run([*GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.txt").write_text("v1\n")
    (repo / ".gitignore").write_text("build/\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


class Workers:
    """Scripted replies: `engineer(ws, n, attempt)` / `qa(ws, n, attempt)` act in the worktree and return the reply."""

    def __init__(self, monkeypatch, engineer, qa):
        self.runs: dict[str, tuple[str, dict, str]] = {}
        self.done: dict[str, dict] = {}
        self.counts = {"implement": 0, "verify": 0}
        self.seen: list[tuple[str, str, str]] = []  # (task, attempt id, HEAD when the run started)
        self.behaviour = {"implement": engineer, "verify": qa}
        launch, original = force_runtime.force_runner.launch, force_runtime.force_runner.outcome

        def record(ctx, h, m, t, a):
            got = launch(ctx, h, m, t, a)
            if t is not None and got["run"] not in self.runs:
                self.runs[got["run"]] = (t["id"], dict(a), got["workspace"])
            return got

        def outcome(h, rid):
            if rid not in self.runs:
                return original(h, rid)
            if rid not in self.done:
                real = original(h, rid)
                if real["status"] != "completed":
                    return real
                tid, a, ws = self.runs[rid]
                self.counts[tid] += 1
                self.seen.append((tid, a["id"], git(ws, "rev-parse", "HEAD")))
                self.done[rid] = self.behaviour[tid](Path(ws), self.counts[tid], a)
            return self.done[rid]

        monkeypatch.setattr(force_runtime.force_runner, "launch", record)
        monkeypatch.setattr(force_runtime.force_runner, "outcome", outcome)


def commit(ws: Path, name="fix.txt", text="fixed\n") -> str:
    (ws / name).write_text(text)
    git(ws, "add", name)
    git(ws, "commit", "-qm", f"change {name}")
    return git(ws, "rev-parse", "HEAD")


def good_engineer(ws, n, a):
    sha = commit(ws, f"fix{n}.txt")
    return {"status": "completed", "output": f"Fixed it.\nCommit: {sha}\nEvidence: unit tests pass"}


def good_qa(ws, n, a):
    sha = git(ws, "rev-parse", "HEAD")
    return {"status": "completed", "output": f"Verdict: PASS\nEvidence: ran the tests on {sha}: 3 passed"}


@pytest.fixture
async def env(running_app, tmp_path):
    app = await running_app()
    r = await app.api.post("/api/v1/studio/stores/default/init", json={"requestId": service.new_id()})
    assert r.status_code in (200, 201), r.text
    r = await app.api.post("/api/v1/studio/stores/default/projects",
                           json={"requestId": service.new_id(), "name": "Eng " + service.new_id()[:6]})
    assert r.status_code in (200, 201), r.text
    project = r.json()["project"]
    team = await ef.provision(app.app, project)
    repo = make_repo(tmp_path)
    spec = {"id": "repo-" + service.new_id()[:8], "slug": "acme/widget", "path": str(repo), "base": "main",
            "project_id": project, "team_id": team["team_id"],
            "setup": 'mkdir -p build && echo "$WAW_ENGINEERING_ROLE" > build/setup-ran && touch .setup-stamp'}
    yield app, spec, team


def item(n=1, **kw):
    return {"id": "issue-7", "title": "Widget crashes on empty input", "body": "Steps: run it with no input.",
            "number": 7, "url": "https://github.invalid/acme/widget/issues/7", "feedback": "", "attempt": n, **kw}


async def until_done(app, repo, it, limit=600):
    res = None
    for _ in range(limit):
        res = await ef.inspect_mission(app.app, repo, it)
        if res["status"] != "running":
            return res
        await asyncio.sleep(0.05)
    raise AssertionError(res)


def mission(app, repo, it):
    h = host.host_for(app.ctx.settings.state_dir / "agent-studio" / "default.sqlite3")
    mid = h.session.read(ef._lookup, ef._key(repo, it))
    return h, h.session.read(force_runtime._load, repo["project_id"], mid)


async def test_issue_goes_to_engineer_then_independent_qa(env, monkeypatch):
    app, repo, team = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    assert {"project_id": repo["project_id"], "team_id": team["team_id"]}.items() <= next(
        t for t in await ef.teams(app.app) if t["team_id"] == team["team_id"]).items()
    it = item()
    a, b = await asyncio.gather(ef.launch(app.app, repo, it), ef.launch(app.app, repo, it))
    assert a == b
    res = await until_done(app, repo, it)
    base = git(repo["path"], "rev-parse", "main")
    assert res["status"] == "verified", res
    assert res["base_sha"] == base and res["branch"] == f"waw-force/{a}/implement"
    assert git(repo["path"], "rev-parse", res["branch"]) == res["commit"] != base
    assert res["commit"] in res["evidence"] and "3 passed" in res["evidence"]
    assert await ef.launch(app.app, repo, it) == a  # a replay finds the same mission
    assert (await ef.inspect_mission(app.app, repo, it))["commit"] == res["commit"]
    h, m = mission(app, repo, it)
    eng_ws, qa_ws = ef._worktree(app.ctx, h, m, "implement"), ef._worktree(app.ctx, h, m, "verify")
    assert eng_ws != qa_ws
    assert (eng_ws / "build/setup-ran").read_text().strip() == "engineer"
    assert (qa_ws / "build/setup-ran").read_text().strip() == "qa"
    assert [(t, head) for t, _, head in w.seen] == [("implement", base), ("verify", res["commit"])]
    assert git(qa_ws, "status", "--porcelain") == "?? .setup-stamp"
    assert "Widget crashes on empty input" in m["objective"] and "#7" in m["tasks"][0]["title"]


async def test_replay_and_mismatch_fail_closed(env, monkeypatch):
    app, repo, _ = env
    Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    mid = await ef.launch(app.app, repo, it)
    with pytest.raises(ApiError) as e:
        await ef.launch(app.app, {**repo, "team_id": "another-team"}, it)
    assert e.value.status == 409
    missing = await ef.inspect_mission(app.app, repo, item(2))
    assert missing["status"] == "failed" and "No mission" in missing["detail"]
    other = await ef.inspect_mission(app.app, {**repo, "project_id": "elsewhere"}, it)
    assert other["status"] == "failed"
    h, m = mission(app, repo, it)

    def tamper(db):
        cur = force_runtime._load(db, repo["project_id"], mid)
        cur["engineering"]["item"] = "issue-8"
        force_runtime._store(db, cur)
    h.session.write(tamper)
    res = await ef.inspect_mission(app.app, repo, it)
    assert res["status"] == "failed" and "does not belong" in res["detail"]
    with pytest.raises(ApiError) as e:
        await ef.launch(app.app, repo, it)
    assert e.value.code == "engineering_replay"


async def test_uncommitted_or_misreported_work_is_sent_back(env, monkeypatch):
    def engineer(ws, n, a):
        if n == 1:
            (ws / "app.txt").write_text("v2\n")
            (ws / "new.txt").write_text("x\n")
            return {"status": "completed", "output": "Done.\nEvidence: tried it"}
        if n == 2:
            git(ws, "checkout", "--", "app.txt")
            (ws / "new.txt").unlink()
            commit(ws)
            return {"status": "completed", "output": "Done.\nCommit: " + "a" * 40 + "\nEvidence: tried it"}
        return {"status": "completed", "output": f"Done.\nCommit: {git(ws, 'rev-parse', 'HEAD')}\nEvidence: ok"}

    app, repo, _ = env
    Workers(monkeypatch, engineer, good_qa)
    it = item()
    await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "verified", res
    _, m = mission(app, repo, it)
    first, second, third = m["tasks"][0]["attempts"]
    assert "uncommitted changes to tracked files: app.txt" in first["revisionNote"]
    assert "new.txt" in first["revisionNote"] and ".setup-stamp" not in first["revisionNote"]
    assert "names commit aaaaaaa" in second["revisionNote"]
    assert len(m["tasks"][1]["attempts"]) == 1


async def test_qa_must_leave_its_checkout_at_the_commit(env, monkeypatch):
    def qa(ws, n, a):
        if n == 1:
            commit(ws, "qa-hack.txt")
        return good_qa(ws, n, a)

    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, qa)
    it = item()
    await ef.launch(app.app, repo, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "verified", res
    h, m = mission(app, repo, it)
    attempts = m["tasks"][1]["attempts"]
    assert len(attempts) == 2 and "not at the handed-over commit" in attempts[0]["revisionNote"]
    assert [head for t, _, head in w.seen if t == "verify"] == [res["commit"], res["commit"]]
    assert git(ef._worktree(app.ctx, h, m, "verify"), "rev-parse", "HEAD") == res["commit"]
    assert "qa-hack" not in git(repo["path"], "log", "--format=%s", res["branch"])


async def test_qa_rework_returns_to_engineer_and_invalidates_the_handoff(env, monkeypatch):
    states = []

    def qa(ws, n, a):
        if n == 1:
            return {"status": "completed", "output": "Empty input still crashes.\nREWORK: handle empty input"}
        return good_qa(ws, n, a)

    def engineer(ws, n, a):
        if n == 2:
            states.append(a.get("feedback") or "")
        return good_engineer(ws, n, a)

    app, repo, _ = env
    w = Workers(monkeypatch, engineer, qa)
    it = item()
    await ef.launch(app.app, repo, it)
    seen_running = []
    for _ in range(600):
        res = await ef.inspect_mission(app.app, repo, it)
        if res["status"] != "running":
            break
        seen_running.append(res)
        await asyncio.sleep(0.05)
    assert res["status"] == "verified", res
    assert all(not r["evidence"] for r in seen_running)
    assert "handle empty input" in states[0]
    heads = [head for t, _, head in w.seen if t == "verify"]
    assert len(heads) == 2 and heads[0] != heads[1] == res["commit"]
    assert git(repo["path"], "merge-base", "--is-ancestor", heads[0], res["commit"]) == ""
    _, m = mission(app, repo, it)
    handoffs = m["engineering"]["handoffs"]
    assert [x["status"] for x in handoffs] == ["superseded", "ready"] and handoffs[0]["commit"] == heads[0]
    assert heads[0] not in res["evidence"].split("QA report:")[0]


async def test_setup_failure_fails_the_attempt(env, monkeypatch):
    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    await ef.launch(app.app, {**repo, "setup": "echo cannot install >&2; exit 3"}, it)
    res = await until_done(app, repo, it)
    assert res["status"] == "failed" and "exit code 3" in res["detail"] and "cannot install" in res["detail"]
    _, m = mission(app, repo, it)
    assert m["status"] == "cancelled" and not w.seen


async def test_next_attempt_continues_from_the_previous_commit(env, monkeypatch):
    app, repo, _ = env
    w = Workers(monkeypatch, good_engineer, good_qa)
    await ef.launch(app.app, repo, item())
    one = await until_done(app, repo, item())
    assert one["status"] == "verified"
    it = item(2, feedback="Also handle whitespace-only input.", commit=one["commit"], branch=one["branch"])
    mid = await ef.launch(app.app, repo, it)
    two = await until_done(app, repo, it)
    assert two["status"] == "verified" and mid not in one["branch"]
    assert two["base_sha"] == one["base_sha"]
    starts = [head for t, _, head in w.seen if t == "implement"]
    assert starts[-1] == one["commit"]
    assert git(repo["path"], "merge-base", "--is-ancestor", one["commit"], two["commit"]) == ""
    _, m = mission(app, repo, it)
    assert "whitespace-only" in m["objective"] and one["commit"] in m["objective"]
    assert m["engineering"]["prep"]["continuedFrom"] == one["commit"]


async def test_teams_lists_only_fitting_forces(env):
    app, repo, team = env
    r = await app.api.post(f"/api/v1/studio/stores/default/projects/{repo['project_id']}/task-forces/starter",
                           json={"requestId": service.new_id(), "generation": (await app.api.get(
                               f"/api/v1/studio/stores/default/projects/{repo['project_id']}/task-forces")
                           ).json()["generation"]})
    assert r.status_code in (200, 201), r.text
    starter = next(f for f in r.json()["forces"] if f["id"] != team["team_id"])
    assert ef.problems(starter)
    ids = [t["team_id"] for t in await ef.teams(app.app) if t["project_id"] == repo["project_id"]]
    assert ids == [team["team_id"]]
    again = await ef.provision(app.app, repo["project_id"], request_id="eng-team-a")
    assert again == await ef.provision(app.app, repo["project_id"], request_id="eng-team-a")
    with pytest.raises(ApiError):
        await ef.launch(app.app, {**repo, "team_id": starter["id"]}, item())


async def test_launch_survives_a_restart_before_preparation(env, running_app, monkeypatch):
    app, repo, _ = env
    Workers(monkeypatch, good_engineer, good_qa)
    it = item()
    with monkeypatch.context() as patch:
        patch.setattr(ef, "_job", lambda *a: None)  # the process stops before its background preparation runs
        mid = await ef.launch(app.app, repo, it)
    await app.stop()
    again = await running_app()
    res = await until_done(again, repo, it)  # inspection alone resumes the preparation
    assert res["status"] == "verified" and res["branch"] == f"waw-force/{mid}/implement"
    assert await ef.launch(again.app, repo, it) == mid


async def test_live_team_is_refused_while_live_models_are_off(env):
    app, repo, _ = env
    with pytest.raises(ApiError):
        await ef.provision(app.app, repo["project_id"], live_model={"provider": "codex", "model": "gpt-5"})
