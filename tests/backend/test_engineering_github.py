"""Engineering GitHub adapter: issues in, verified commits out as PRs, status, ready, merge, remote base.

GitHub is tests/fakes/fake-gh-engineering (a JSON file) and a local bare repository the checkout's
`https://github.com/acme/widgets.git` remote is rewritten to (url.insteadOf), so nothing leaves this machine. Git may
use the file transport only (GIT_ALLOW_PROTOCOL=file), and the effective-URL check accepts that one stand-in."""

from __future__ import annotations

import json
import asyncio
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from backend.app import engineering_github as eg
from backend.app import gh_limits
from backend.app.errors import ApiError

FAKE = Path(__file__).resolve().parents[1] / "fakes" / "fake-gh-engineering"
SLUG = "acme/widgets"
URL = f"https://github.com/{SLUG}.git"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd: Path, name: str, text: str, msg: str) -> str:
    (cwd / name).write_text(text, encoding="utf-8")
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", msg)
    return git(cwd, "rev-parse", "HEAD")


class World:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.remote = tmp / "remote.git"
        self.path = tmp / "checkout"
        self.state = tmp / "gh-state.json"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.path.mkdir()
        git(self.path, "init", "-q", "-b", "main")
        git(self.path, "config", "user.email", "dev@example.com")
        git(self.path, "config", "user.name", "Dev")
        git(self.path, "remote", "add", "origin", URL)
        git(self.path, "config", f"url.{self.remote}.insteadOf", URL)
        self.base = commit(self.path, "app.py", "print('a')\n", "init")
        git(self.path, "push", "-q", "origin", "main")
        git(self.path, "checkout", "-q", "-b", "work")
        self.commit = commit(self.path, "fix.py", "fixed = True\n", "Fix the widget")
        git(self.path, "checkout", "-q", "main")
        self.write({"remote": str(self.remote), "slug": SLUG, "issues": [], "comments": {}, "prs": []})

    @property
    def repo(self) -> dict:
        return {"slug": SLUG, "path": str(self.path), "base": "main"}

    def item(self, **kw) -> dict:
        return {"id": "it-1", "title": "Fix the widget", "body": "The widget was broken.", "number": 7,
                "url": f"https://github.com/{SLUG}/issues/7", "commit": self.commit, "branch": "waw/it-1",
                "base_sha": self.base, "evidence": "pytest: 12 passed", **kw}

    def revise(self, text: str, msg: str = "Address review") -> str:
        git(self.path, "checkout", "-q", "work")
        sha = commit(self.path, "fix.py", text, msg)
        git(self.path, "checkout", "-q", "main")
        return sha

    def read(self) -> dict:
        return json.loads(self.state.read_text())

    def write(self, st: dict) -> None:
        self.state.write_text(json.dumps(st))

    def update(self, fn) -> None:
        st = self.read()
        fn(st)
        self.write(st)

    def pr(self, **kw) -> None:
        for key in ('comments', 'threads'):
            for index, node in enumerate(kw.get(key, [])):
                node.setdefault('id', f'{key}:{index}')
                if key == 'threads':
                    for i, reply in enumerate(node['comments']['nodes']):
                        reply.setdefault('id', f'{index}:{i}')
                        reply.setdefault('originalCommit', {'oid': self.commit})
        current = self.read()['prs'][0]
        if current['state'] == 'OPEN' and kw.get('state') in ('CLOSED', 'MERGED') and current.get('headRepo', SLUG) == SLUG:
            kw.setdefault('headRefOid', self.remote_head(current['headRefName']) or current['headRefOid'])
        if "checks" in kw:
            kw.setdefault("checks_for", self.remote_head(self.read()["prs"][0]["headRefName"]))
        self.update(lambda st: st["prs"][0].update(**kw))

    def remote_head(self, branch: str) -> str | None:
        p = subprocess.run(["git", "--git-dir", str(self.remote), "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                           capture_output=True, text=True)
        return p.stdout.strip() or None

    def calls(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.read().get("calls", []) if c[:len(prefix)] == list(prefix)]


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    w = World(tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").symlink_to(FAKE)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_STATE", str(w.state))
    monkeypatch.setattr(gh_limits.LIMITER.cfg, "mutation_gap", 0.0)
    monkeypatch.setattr(gh_limits.LIMITER, "sleep", lambda s: None, raising=False)
    real = eg._effective_ok
    monkeypatch.setattr(eg, "_effective_ok", lambda url, r: url == str(w.remote) or real(url, r))
    assert shutil.which("gh") == str(bin_dir / "gh")
    return w


def _issue(n: int, **kw) -> dict:
    return {"number": n, "title": f"Issue {n}", "body": f"body {n}", "labels": [{"name": "bug"}], "comments": 0,
            "html_url": f"https://github.com/{SLUG}/issues/{n}", "state": "open", **kw}


def _run(name: str, conclusion: str | None = "SUCCESS", status: str = "COMPLETED", **kw) -> dict:
    return {"__typename": "CheckRun", 'id': name, 'detailsUrl': None, "name": name, "status": status, "conclusion": conclusion, **kw}


def _status(context: str, state: str = "SUCCESS") -> dict:
    return {"__typename": "StatusContext", 'id': context, 'targetUrl': None, "context": context, "state": state}


def _review(state: str, oid: str, login: str = "rev", body: str = "") -> dict:
    return {'id': login, "author": {"login": login}, "state": state, "body": body, "commit": {"oid": oid}}


# ---------------------------------------------------------------------- issues

async def test_sync_issues_reads_every_page_skips_prs_and_appends_comments(world, monkeypatch):
    monkeypatch.setattr(eg, "ISSUE_PAGE", 2)
    issues = [_issue(n) for n in range(1, 6)] + [_issue(6, pull_request={"url": "x"}), _issue(7, state="closed")]
    issues[2] = _issue(3, comments=3, labels=[{"name": "bug"}, {"name": "ui"}], body=None)
    comments = {"3": [{"user": {"login": f"u{i}"}, "body": f"comment {i}", "created_at": f"2026-01-0{i}T00:00:00Z"}
                      for i in range(1, 4)]}
    comments["3"][1]["user"] = None
    world.update(lambda st: st.update(issues=issues, comments=comments))

    out = await eg.sync_issues(world.repo)

    assert [i["number"] for i in out] == [1, 2, 3, 4, 5]
    three = out[2]
    assert three["labels"] == ["bug", "ui"] and three["url"].endswith("/issues/3") and three["title"] == "Issue 3"
    assert [f"comment {i}" in three["body"] for i in (1, 2, 3)] == [True] * 3 and "@u3" in three["body"] and "@ghost" in three["body"]
    assert three["body"].startswith("---\n\n**Comment by @u1** (2026-01-01T00:00:00Z):\n\ncomment 1\n\n---\n\n")
    assert out[0] == {"number": 1, "title": "Issue 1", "body": "body 1", "labels": ["bug"], "url": issues[0]["html_url"]}
    calls = [c for c in world.calls("api", "-i") if c[2] != "rate_limit"]  # (the limiter's own refreshes)
    assert len(calls) == 3 and all(c[2] == "graphql" for c in calls)  # 5 open issues at 2 a page, comments included


async def test_sync_issues_of_a_large_repository_costs_a_request_per_page(world, monkeypatch):
    monkeypatch.setattr(eg, "PER_PAGE", 50)
    issues = [_issue(n, comments=1) for n in range(1, 121)] + [_issue(121, comments=105)]
    comments = {str(n): [{"user": {"login": "u"}, "body": f"on {n}", "created_at": "2026-01-01T00:00:00Z"}] for n in range(1, 121)}
    comments["121"] = [{"user": {"login": "u"}, "body": f"long {i}", "created_at": "2026-01-01T00:00:00Z"} for i in range(105)]
    world.update(lambda st: st.update(issues=issues, comments=comments))

    out = await eg.sync_issues(world.repo)

    assert [i["number"] for i in out] == list(range(1, 122))
    assert all(out[n - 1]["body"].endswith(f"on {n}") for n in range(1, 121))
    assert all(f"long {i}\n" in out[-1]["body"] + "\n" for i in range(105))
    # 3 pages of 50 issues, then the one discussion longer than a page inlines: 3 REST pages of its comments
    assert [c[2] == "graphql" for c in world.calls("api", "-i") if c[2] != "rate_limit"] == [True] * 3 + [False] * 3


async def test_eligible_checks_the_issue_is_still_open_here_and_passes_the_filters(world):
    world.update(lambda st: st.update(issues=[
        _issue(7, labels=[{"name": "bug"}, {"name": "Agent"}]), _issue(8, state="closed"), _issue(9, pull_request={"url": "x"}),
        _issue(10, repository_url="https://api.github.com/repos/acme/elsewhere"), _issue(11, locked=True)]))
    repo = {**world.repo, "filters": {"labels": ["agent"], "exclude_labels": ["wontfix"]}}

    assert await eg.eligible(repo, world.item()) is True
    assert await eg.eligible({**world.repo, "labels": ["BUG", "missing"]}, world.item())
    assert not await eg.eligible({**world.repo, "labels": ["missing"]}, world.item())
    assert await eg.eligible({**repo, "filters": {"labels": ["agent", "triaged"]}}, world.item()) is False
    assert await eg.eligible({**repo, "filters": {"exclude_labels": ["BUG"]}}, world.item()) is False
    assert await eg.eligible(repo, world.item(url=f"https://github.com/{SLUG}/issues/70")) is False
    for n in (8, 9, 10, 11, 404):
        assert await eg.eligible(world.repo, world.item(number=n, url=None)) is False, n
    assert await eg.eligible(world.repo, world.item(number=None)) is False
    with pytest.raises(ApiError) as e:
        await eg.eligible({**world.repo, "filters": {"milestone": "v1"}}, world.item())
    assert e.value.code == "ENG_GH_INPUT"
    assert all(c[0] == "api" for c in world.calls())


async def test_inputs_are_validated(world):
    with pytest.raises(ApiError) as e:
        await eg.sync_issues({**world.repo, "slug": "not a slug"})
    assert e.value.code == "ENG_GH_INPUT"
    for bad in ({"commit": world.commit[:8]}, {"branch": "--force"}, {"branch": "a/../b"}, {"published_sha": "abc"}):
        with pytest.raises(ApiError) as e:
            await eg.publish(world.repo, world.item(**bad))
        assert e.value.code == "ENG_GH_INPUT", bad
    with pytest.raises(ApiError) as e:  # the base is not under the commit
        await eg.publish(world.repo, world.item(base_sha=world.commit, commit=world.base))
    assert e.value.code == "ENG_GH_COMMIT"


# ---------------------------------------------------------------------- remote scoping

async def test_publish_only_uses_the_remote_of_the_slug(world):
    git(world.path, "remote", "set-url", "origin", "https://github.com/someone/else.git")
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE"

    git(world.path, "remote", "set-url", "origin", URL)
    git(world.path, "remote", "set-url", "--push", "origin", "https://github.com/someone/else.git")
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE" and world.remote_head("waw/it-1") is None

    git(world.path, "config", "--unset", "remote.origin.pushurl")
    git(world.path, "remote", "rename", "origin", "upstream")
    assert (await eg.publish(world.repo, world.item()))["pr_number"]


async def test_effective_url_rewrites_are_validated(world, tmp_path):
    elsewhere = tmp_path / "elsewhere.git"
    subprocess.run(["git", "init", "-q", "--bare", str(elsewhere)], check=True)
    git(world.path, "config", f"url.{elsewhere}.pushInsteadOf", URL)  # configured URL fine, pushes go elsewhere
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE"
    git(world.path, "config", "--unset", f"url.{elsewhere}.pushInsteadOf")
    git(world.path, "config", "url.https://github.com/other/repo.git.insteadOf", f"{URL}x")  # (unrelated rule)
    assert (await eg.publish(world.repo, world.item()))["pr_number"]


async def test_the_real_effective_url_check_rejects_a_local_stand_in(world, monkeypatch):
    monkeypatch.setattr(eg, "_effective_ok", lambda url, r: eg._url_slug(url, r["host"]) == r["slug"].lower())
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_REMOTE"


async def test_git_may_use_only_https_and_ssh_by_default(world, monkeypatch):
    monkeypatch.delenv("GIT_ALLOW_PROTOCOL")
    with pytest.raises(ApiError) as e:  # the file transport of the stand-in is refused
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GIT_FAILED" and world.remote_head("waw/it-1") is None


def test_remote_urls_are_matched_by_host_and_slug():
    for u in (URL, f"git@github.com:{SLUG}.git", f"ssh://git@github.com/{SLUG}", f"https://github.com/{SLUG}/"):
        assert eg._url_slug(u, "github.com") == SLUG
    for u in (f"https://gitlab.com/{SLUG}.git", "https://github.com/acme/widgets/extra", "/tmp/repo.git",
              f"http://github.com/{SLUG}", f"git://github.com/{SLUG}", f"file:///github.com/{SLUG}"):
        assert eg._url_slug(u, "github.com") is None


# ---------------------------------------------------------------------- publish

async def test_queue_through_real_missions_revision_and_merge(world, running_app, monkeypatch):
    from backend.app import engineering_queue as q
    from backend.app.studio import service
    from test_engineering import as_owner, act, tick, by_title
    from test_engineering_force import Workers, good_engineer

    monkeypatch.setattr(q, 'TICK', 3600)
    monkeypatch.setattr(q, 'INSPECT_SECONDS', 3600)
    monkeypatch.setattr(gh_limits, 'LIMITER', gh_limits.Limiter())
    app = await running_app()
    monkeypatch.setattr(gh_limits.LIMITER.cfg, 'mutation_gap', 0.0)
    studio = '/api/v1/studio/stores/default'
    assert (await app.api.post(studio + '/init', json={'requestId': service.new_id()})).is_success
    project = (await app.api.post(studio + '/projects', json={'requestId': service.new_id(), 'name': 'Fixes'})).json()['project']
    as_owner(app)
    base = '/api/v1/engineering'
    projects = (await app.api.get(base + '/projects')).json()
    assert {'project_id': project, 'name': 'Fixes'} in projects['projects']
    assert projects['live_enabled'] is False and projects['providers'] == []
    assert (await app.api.post(base + '/teams', json={'project_id': project, 'provider': 'codex'})).status_code == 409
    team = (await app.api.post(base + '/teams', json={'project_id': project, 'name': 'Builders'})).json()
    assert team['name'] == 'Builders' and team['project_id'] == project and team['description']
    def engineer(ws, n, attempt):
        if n == 2:
            assert git(ws, "rev-parse", "HEAD") == first["commit"]
            git(ws, "merge", "--no-edit", moved)
        return good_engineer(ws, n, attempt)

    def qa(ws, n, attempt):
        sha = git(ws, 'rev-parse', 'HEAD')
        git(ws, 'diff', '--check', 'HEAD^', 'HEAD')
        return {'status': 'completed', 'output': f'Verdict: PASS\nEvidence: {sha} git diff --check HEAD^ HEAD: passed'}

    workers = Workers(monkeypatch, engineer, qa)
    world.update(lambda st: st.update(issues=[_issue(7), _issue(8)]))
    repo = (await app.api.post(base + '/repos', json=world.repo)).json()
    url = base + '/repos/' + repo['id']
    settings = {'project_id': project, 'team_id': team['team_id'], 'mode': 'automatic', 'labels': ['BUG', 'other'],
                'token_limit': 1000000}
    assert (await app.api.post(url, json=settings)).is_success
    assert (await app.api.post(url + '/sync')).json()['added'] == 2
    world.update(lambda st: st['issues'][0].update(labels=[]))
    await tick(app)
    assert (await by_title(app, 'Issue 7'))['status'] == 'held'

    async def published():
        it = await by_title(app, 'Issue 8')
        assert it['status'] == 'running', it['detail']
        async with asyncio.timeout(60):
            while it['status'] == 'running':
                it = await q.inspect_item(app.app, it['id'])
        assert it['status'] == 'verified', it['detail']
        await tick(app)
        it = await by_title(app, 'Issue 8')
        assert it['status'] == 'review' and it['pr_state'] == 'draft', it['detail']
        assert world.remote_head(it['branch']) == it['commit'] == it['published_sha'] == it['head_sha']
        return it

    first = await published()
    receipt = await q.adapter('force').lookup_attempt(app.app, repo['id'], first['id'], first['attempt'])
    assert receipt == {'receipt': True, 'mission_id': first['mission_id'], 'project_id': project}
    assert not (await q.adapter('force').lookup_attempt(app.app, repo['id'], first['id'], 99))['receipt']
    dependent = await by_title(app, 'Issue 7')
    await act(app, dependent, 'edit', {'depends_on': [first['id']]})
    await act(app, dependent, 'queue')
    await act(app, first, 'ready')
    moved = world.commit
    git(world.path, "push", "origin", f"{moved}:refs/heads/main")
    world.pr(checks=[_run('tests', 'FAILURE')], mergeable="CONFLICTING",
             latestReviews=[_review("APPROVED", first["commit"])])
    await act(app, first, 'refresh')
    await tick(app)
    world.pr(mergeable='MERGEABLE')
    second = await published()
    assert first['base_sha'] == world.base and second['base_sha'] == moved
    fresh = await act(app, second, 'refresh')
    assert fresh['ci'] == 'unknown' and not fresh['approved']
    assert second['commit'] != first['commit'] and second['branch'] == first['branch']
    assert workers.counts == {'implement': 2, 'verify': 2} and len(world.read()['prs']) == 1
    await act(app, second, 'ready')
    _green(world)
    world.pr(reviewDecision='APPROVED', latestReviews=[_review('APPROVED', second['commit'])])
    await tick(app)
    assert (await by_title(app, 'Issue 8'))['status'] == 'merged'
    assert world.read()['prs'][0]['state'] == 'MERGED'
    landed = world.remote_head('main')
    assert landed != moved and git(world.path, 'rev-parse', 'main') == world.base
    third = await by_title(app, 'Issue 7')
    assert third['status'] == 'running', third['detail']
    async with asyncio.timeout(60):
        while third['status'] == 'running':
            third = await q.inspect_item(app.app, third['id'])
    assert third['status'] == 'verified' and third['base_sha'] == landed
    assert [sha for task, _, sha in workers.seen if task == 'implement'][-1] == landed


async def test_publish_creates_one_draft_pr_and_is_idempotent(world):
    git(world.path, 'tag', '-a', 'private', '-m', 'private tag', world.commit)
    git(world.path, 'config', 'push.followTags', 'true')
    first = await eg.publish(world.repo, world.item())
    assert not git(world.path, 'ls-remote', '--tags', 'origin')
    assert world.remote_head("waw/it-1") == world.commit
    pr = world.read()["prs"][0]
    assert {'pr_number': pr['number'], 'pr_url': pr['url'], 'pr_base': 'main', 'published_sha': world.commit,
            'pr_state': 'draft', 'complete': True}.items() <= first.items()
    assert pr["isDraft"] and pr["baseRefName"] == "main" and pr["title"] == "Fix the widget"
    assert "Fixes #7" in pr["body"] and "pytest: 12 passed" in pr["body"] and eg.marker("it-1") in pr["body"]

    for prior in (None, world.commit):  # (the caller may or may not have stored the first answer yet)
        again = await eg.publish(world.repo, world.item(pr_number=first["pr_number"], published_sha=prior))
        assert again == first
    assert len(world.read()["prs"]) == 1 and len(world.calls("pr", "create")) == 1
    assert [c for c in world.calls("api", "-i", "-X", "PATCH")] == []


async def test_scoped_fetch_updates_only_tracking_ref(world):
    git(world.path, 'push', 'origin', f'{world.commit}:refs/heads/main')
    git(world.path, 'branch', 'other', world.base)
    git(world.path, 'symbolic-ref', 'refs/remotes/origin/main', 'refs/heads/other')
    before = git(world.path, 'for-each-ref', 'refs/heads', 'refs/remotes')
    git(world.path, 'config', 'remote.origin.fetch', '+refs/heads/*:refs/heads/*')
    (world.path / 'app.py').write_text('owner edits')
    assert await eg.fetch_base(world.repo) == world.commit
    assert git(world.path, 'for-each-ref', 'refs/heads', 'refs/remotes') == before
    assert git(world.path, 'rev-parse', 'main') == world.base
    assert (world.path / 'app.py').read_text() == 'owner edits'
    with pytest.raises(ApiError):
        await eg.fetch_base({**world.repo, 'base': 'missing'})


async def test_retarget_and_merge_queue_block_all_writes(world):
    git(world.path, 'push', 'origin', 'main:release')
    await eg.publish(world.repo, world.item())
    _green(world)
    world.pr(baseRefName='release', latestReviews=[_review('APPROVED', world.commit)])
    assert (await eg.check_pr(world.repo, world.item()))['pr_base'] == 'release'
    for action in (eg.ready, eg.merge, eg.publish):
        with pytest.raises(ApiError) as exc:
            await action(world.repo, world.item())
        assert exc.value.code == 'ENG_GH_BASE'
    world.pr(baseRefName='main', mergeQueueEntry={'state': 'QUEUED'})
    with pytest.raises(ApiError) as exc:
        await eg.publish(world.repo, world.item(commit=world.revise('changed'), published_sha=world.commit))
    assert exc.value.code == 'ENG_GH_MERGE_QUEUED'
    assert not world.calls('pr', 'ready') and not world.calls('pr', 'merge')
    assert world.remote_head('waw/it-1') == world.commit


async def test_guard_each_write_and_recover_push(world):
    steps = []

    def guard(step):
        steps.append(step)
        if step == 'create':
            raise ApiError(409, 'POLICY_CHANGED', 'paused')

    with pytest.raises(ApiError):
        await eg.publish({**world.repo, '_guard': guard}, world.item())
    assert steps == ['push', 'create'] and not world.calls('pr', 'create')
    assert await eg.publication(world.repo, world.item()) == {'remote_head': world.commit, 'absent': True}
    await eg.publish(world.repo, world.item())
    assert (await eg.publication(world.repo, world.item()))['complete']
    _green(world)
    await eg.merge({**world.repo, '_guard': steps.append}, world.item(published_sha=world.commit))
    assert steps[-2:] == ['ready', 'merge']


async def test_cancel_escaped_pipe_holder(tmp_path):
    path = tmp_path / 'escaped.sock'
    ready = asyncio.get_running_loop().create_future()

    async def connected(reader, writer):
        ready.set_result((reader, writer))

    program = f'''import os, socket, signal
if os.fork():
    signal.pause()
else:
    os.setsid()
    s = socket.socket(socket.AF_UNIX)
    s.connect({str(path)!r})
    s.recv(1)'''
    async with await asyncio.start_unix_server(connected, path):
        job = asyncio.create_task(eg._process(sys.executable, '-c', program, timeout=60))
        try:
            reader, writer = await asyncio.wait_for(ready, 10)
            job.cancel()
            try:
                done, _ = await asyncio.wait({job}, timeout=5)
                assert done and job.cancelled() and not reader.at_eof()
            finally:
                writer.close()
                await writer.wait_closed()
        finally:
            if not job.done():
                job.cancel()
            await asyncio.gather(job, return_exceptions=True)


async def test_cancel_reaps_redirected_group_member(tmp_path):
    path = tmp_path / 'child.sock'
    loop = asyncio.get_running_loop()
    ready = loop.create_future()

    async def connected(reader, writer):
        ready.set_result((int(await reader.readline()), reader, writer))

    program = f'''import os, signal, socket
if not os.fork():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    fd = os.open('/dev/null', os.O_WRONLY)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    s = socket.socket(socket.AF_UNIX)
    s.connect({str(path)!r})
    s.sendall((str(os.getpid()) + '\\n').encode())
signal.pause()'''
    async with await asyncio.start_unix_server(connected, path):
        job = asyncio.create_task(eg._process(sys.executable, '-c', program, timeout=30))
        try:
            pid, reader, writer = await asyncio.wait_for(ready, 10)
        finally:
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
        try:
            assert await asyncio.wait_for(reader.read(), 5) == b''
        finally:
            if not reader.at_eof():
                os.kill(pid, signal.SIGKILL)
            writer.close()
            await writer.wait_closed()


@pytest.mark.parametrize('shutdown', [False, True])
def test_cancel_during_timeout_cleanup(tmp_path, monkeypatch, shutdown):
    processes = []
    try:
        asyncio.run(_cancel_cleanup(tmp_path, monkeypatch, processes, shutdown))
        assert processes[0].returncode == -signal.SIGKILL and processes[0]._transport.is_closing()
    finally:
        for proc in processes:
            if proc.returncode is None:
                proc.kill()


async def _cancel_cleanup(tmp_path, monkeypatch, processes, shutdown):
    path = tmp_path / 'term.sock'
    ack = asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def started(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        processes.append(proc)
        assert await asyncio.wait_for(proc.stdout.readline(), 5) == b'ready\n'
        return proc

    def connected(reader, writer):
        ack.set()
        writer.close()

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', started)
    program = f'''import signal, socket
s = socket.socket(socket.AF_UNIX)
signal.signal(signal.SIGTERM, lambda *_: s.connect({str(path)!r}))
print('ready', flush=True)
while True: signal.pause()'''
    async with await asyncio.start_unix_server(connected, path):
        task = asyncio.create_task(eg._process(sys.executable, '-c', program, timeout=0))
        if shutdown:
            await asyncio.wait_for(ack.wait(), 10)
            return  # asyncio.run cancels the adapter and the cleanup task together
        try:
            await asyncio.wait_for(ack.wait(), 10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 6)
            assert processes[0].returncode == -signal.SIGKILL and processes[0]._transport.is_closing()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            for proc in processes:
                if proc.returncode is None:
                    proc.kill()
                    await proc.communicate()


@pytest.mark.parametrize('window', ['shutdown', 'close', 'reap'])
def test_cancel_cleanup_windows(monkeypatch, window):
    processes = []
    spawn, killpg = asyncio.create_subprocess_exec, os.killpg
    killed = reaped = False

    def signal_group(pid, sig):
        nonlocal killed
        killpg(pid, sig)
        killed |= sig == signal.SIGKILL

    async def run():
        started = asyncio.Event()

        async def create(*args, **kwargs):
            proc = await spawn(*args, **kwargs)
            processes.append(proc)
            assert await asyncio.wait_for(proc.stdout.readline(), 5) == b'ready\n'
            close, wait = proc._transport.close, proc.wait
            interrupted = False

            def broken():
                close()
                monkeypatch.setattr(proc._transport, 'close', close)
                raise OSError('failed transport close')

            async def join():
                nonlocal reaped, interrupted
                if killed and window == 'reap' and not interrupted:
                    interrupted = True
                    asyncio.current_task().cancel('during reap')
                    await asyncio.sleep(0)
                result = await wait()
                if killed:
                    reaped = True
                return result

            if window == 'close':
                monkeypatch.setattr(proc._transport, 'close', broken)
            monkeypatch.setattr(proc, 'wait', join)
            started.set()
            return proc

        monkeypatch.setattr(asyncio, 'create_subprocess_exec', create)
        monkeypatch.setattr(os, 'killpg', signal_group)
        program = "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); signal.pause()"
        task = asyncio.create_task(eg._process(sys.executable, '-c', program, timeout=60))
        await asyncio.wait_for(started.wait(), 10)
        task.cancel('original')
        if window == 'shutdown':
            await asyncio.sleep(0)  # one event loop turn before asyncio.run cancels outstanding tasks
            return
        with pytest.raises(asyncio.CancelledError, match='original'):
            await task

    try:
        asyncio.run(run())
        assert killed and reaped and processes[0].returncode == -signal.SIGKILL
    finally:
        for proc in processes:
            if proc.returncode is None:
                proc.kill()


async def test_cancel_reaps_subprocess(monkeypatch):
    started = asyncio.Event()
    spawn = asyncio.create_subprocess_exec
    processes = []

    async def track(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        processes.append(proc)
        started.set()
        return proc

    monkeypatch.setattr(asyncio, 'create_subprocess_exec', track)
    task = asyncio.create_task(eg._process('tail', '-f', '/dev/null', timeout=30))
    try:
        await asyncio.wait_for(started.wait(), 5)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert processes[0].returncode is not None


def test_long_description_reserves_evidence_and_link(world):
    prose = 'Fix src/parser.py and resolve https://example.org/docs. Close #dialog.'
    plain = eg._body(world.repo, world.item(body=prose + ' Fixes https://github.com/acme/lib/issues/77', evidence=prose))
    assert plain.count(prose) == 2 and 'Fixes https://github.com' not in plain
    body = eg._body(world.repo, world.item(body='Closes #88; FIXED acme/lib#9; resolves #22\n' + 'x' * 61000))
    assert len(body) <= eg.MAX_BODY and body.endswith(eg.marker('it-1'))
    assert 'Fixes #7' in body and 'pytest: 12 passed' in body and world.commit in body
    assert 'Closes #88' not in body and 'FIXED acme/lib#9' not in body and 'resolves #22' not in body


async def test_cancel_fetch_during_ref_transaction(world, tmp_path):
    prepared = asyncio.Event()
    path = tmp_path / 'hook.sock'

    def connected(reader, writer):
        prepared.set()
        writer.close()

    server = await asyncio.start_unix_server(connected, path)
    hook = world.path / '.git/hooks/reference-transaction'
    hook.write_text(f'''#!/usr/bin/env python3
import signal, socket, sys
if sys.argv[1] == 'prepared':
    s = socket.socket(socket.AF_UNIX)
    s.connect({str(path)!r})
    signal.pause()
''')
    hook.chmod(0o755)
    async with server:
        job = asyncio.create_task(eg.fetch_base(world.repo))
        try:
            await asyncio.wait_for(prepared.wait(), 10)
        finally:
            job.cancel()
            with pytest.raises(asyncio.CancelledError):
                await job
            hook.unlink()
    assert not list((world.path / '.git/refs').rglob('*.lock'))
    assert await eg.fetch_base(world.repo) == world.base


@pytest.mark.parametrize('change,code', [({'baseRefName': 'release'}, 'ENG_GH_BASE'),
                                         ({'reviewDecision': 'CHANGES_REQUESTED'}, 'ENG_GH_FEEDBACK'),
                                         ({'checks': [_run('tests', 'FAILURE')]}, 'ENG_GH_CI'),
                                         ({'latestReviews': []}, 'ENG_GH_APPROVAL')])
async def test_merge_validates_after_quota(world, monkeypatch, change, code):
    git(world.path, 'push', 'origin', 'main:release')
    await eg.publish(world.repo, world.item())
    _green(world)
    world.pr(isDraft=False, latestReviews=[_review('APPROVED', world.commit)])
    acquire = gh_limits.LIMITER.acquire

    def wait(resource, mutation=False, *args, **kw):
        acquire(resource, mutation, *args, **kw)
        if mutation:
            world.pr(**change)

    monkeypatch.setattr(gh_limits.LIMITER, 'acquire', wait)
    with pytest.raises(ApiError) as exc:
        await eg.merge({**world.repo, 'mode': 'automatic'}, world.item(published_sha=world.commit))
    assert exc.value.code == code and not world.calls('pr', 'merge')


async def test_remote_recovery_uses_frozen_content_and_branch(world):
    await eg.publish(world.repo, world.item())
    updated = world.item(title='Changed', body='Edited', fingerprint=eg.fingerprint(world.repo, world.item()))
    repo = world.repo
    await eg.validate_checkout(repo, {world.commit, world.base})
    with pytest.raises(ApiError, match='Replacement checkout lacks commit'):
        await eg.validate_checkout(repo, {'b' * 40})
    world.path.rename(world.path.with_name('moved'))
    result = await eg.publication(repo, updated)
    assert result['complete'] and result['remote_head'] == world.commit
    world.pr(title='Someone edited the PR')
    assert not (await eg.publication(repo, updated))['complete']


async def test_base_pin_and_shallow_ancestry(world):
    def refs():
        return git(world.path, 'for-each-ref', '--format=%(refname)', 'refs/waw-engineering/bases/')

    assert await eg.fetch_base(world.repo) == world.base and not refs()
    repo = {**world.repo, '_claim': 'a' * 32}
    assert await eg.fetch_base(repo) == world.base and refs() == repo['base_ref']
    assert git(world.path, 'rev-parse', refs()) == world.base
    await eg.release_base(repo)
    assert not refs()
    git(world.path, 'push', 'origin', 'work')
    clone = world.tmp / 'shallow'
    git(world.tmp, 'clone', '--depth=1', '--no-single-branch', world.remote.as_uri(), str(clone))
    git(clone, 'remote', 'set-url', 'origin', URL)
    git(clone, 'config', f'url.{world.remote}.insteadOf', URL)
    repo = {**world.repo, 'path': str(clone), '_verified': [(world.commit, world.base, 'work')]}
    with pytest.raises(ApiError) as err:
        await eg.validate_checkout(repo, {world.commit, world.base})
    assert 'deepen' in err.value.message
    git(clone, 'fetch', '--unshallow', world.remote.as_uri(), 'work')
    await eg.validate_checkout(repo, {world.commit, world.base})


@pytest.mark.parametrize('states', [('CLOSED', 'OPEN'), ('CLOSED', 'MERGED'), ('OPEN', 'OPEN')])
async def test_no_implicit_choice_across_states(world, states):
    await eg.publish(world.repo, world.item())
    world.pr(state=states[0])
    world.update(lambda st: st['prs'].append(dict(st['prs'][0], number=102, state=states[1], url='url102')))
    for fn in (eg.publication, eg.publish):
        with pytest.raises(ApiError) as err:
            await fn(world.repo, world.item())
        assert err.value.code == 'ENG_GH_AMBIGUOUS' and all(s in err.value.message for s in ('#101', '#102', 'url102'))
    assert (await eg.publication(world.repo, world.item(pr_number=101)))['pr_number'] == 101


@pytest.mark.parametrize('field,value', [('title', 'edited'), ('body', 'missing marker'), ('isDraft', False),
                                         ('baseRefName', 'other'), ('state', 'CLOSED'), ('headRefOid', 'other')])
async def test_contradictory_publication_reads(world, monkeypatch, field, value):
    await eg.publish(world.repo, world.item())
    real = eg._detail

    async def changed(*args):
        data = await real(*args)
        data['pr'][field] = value
        return data

    monkeypatch.setattr(eg, '_detail', changed)
    with pytest.raises(ApiError) as err:
        await eg.publication(world.repo, world.item())
    assert err.value.code == 'ENG_GH_CHANGED' and field in err.value.message


async def test_first_publish_completion_and_deleted_branch(world):
    await eg.publish(world.repo, world.item())
    world.pr(isDraft=False)
    assert not (await eg.publication(world.repo, world.item()))['complete']
    assert (await eg.publish(world.repo, world.item()))['pr_state'] == 'draft'
    revised = world.revise('second')
    item = world.item(commit=revised, published_sha=world.commit)
    await eg.publish(world.repo, item)
    world.pr(state='CLOSED')
    git(world.path, 'push', 'origin', ':waw/it-1')
    closed = await eg.publication(world.repo, item)
    assert closed['complete'] and closed['head_sha'] == revised and not closed['remote_head']
    git(world.path, 'push', 'origin', f'{world.commit}:refs/heads/waw/it-1')
    assert (await eg.check_pr(world.repo, item))['head_sha'] == revised
    world.pr(state='OPEN')
    assert (await eg.check_pr(world.repo, item))['head_sha'] == world.commit
    world.pr(state='MERGED', title='changed')
    with pytest.raises(ApiError) as err:
        await eg.publish(world.repo, world.item())
    assert err.value.code == 'ENG_GH_INCOMPLETE'


async def test_real_ancestry_only(world):
    sibling = commit(world.path, 'sibling', 'base', 'sibling')
    git(world.path, 'push', 'origin', 'main', 'work')
    git(world.path, 'replace', '--graft', world.commit, sibling)
    git(world.path, 'merge-base', '--is-ancestor', sibling, world.commit)
    assert git(world.remote, 'merge-base', 'main', 'work') == world.base
    repo = {**world.repo, '_verified': [(world.commit, sibling, 'waw/it-1')]}
    for fn, arg in [(eg.validate_checkout, {world.commit, sibling}), (eg.publish, world.item(base_sha=sibling))]:
        with pytest.raises(ApiError, match='not built on base'):
            await fn(repo, arg)
    assert not world.remote_head('waw/it-1')
    (world.path / '.git/info/grafts').write_text(f'{world.commit} {sibling}\n')
    for fn, arg in [(eg.validate_checkout, set()), (eg.publish, world.item())]:
        with pytest.raises(ApiError, match='legacy Git grafts'):
            await fn(world.repo, arg)


async def test_startup_prunes_private_refs(world, running_app, settings, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import as_owner, set_item, task

    monkeypatch.setattr(q, 'TICK', 3600)
    monkeypatch.setattr(q, 'INSPECT_SECONDS', 3600)
    h = await running_app(settings)
    as_owner(h)
    repo = q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    q.create_repo(h.ctx, 'acme/other', str(world.path), 'main')
    it = await task(h, repo, 'Reserved')
    prefix = f'refs/waw-engineering/bases/{q._store_id(h.ctx)}/'
    live, orphan, locked = [prefix + c * 32 for c in 'abc']
    for ref in (live, orphan, locked, prefix + 'owner'):
        git(world.path, 'update-ref', ref, world.base)
    set_item(h, it['id'], status='running', attempt=1, launch_input=json.dumps([{**repo, 'base_ref': live}, it]))
    await h.stop()
    lock = world.path / '.git' / (locked + '.lock')
    lock.touch()
    h = await running_app(settings)
    refs = lambda: set(git(world.path, 'for-each-ref', '--format=%(refname)', prefix).splitlines())
    assert refs() == {live, locked, prefix + 'owner'}
    await h.stop()
    lock.unlink()
    await running_app(settings)
    assert refs() == {live, prefix + 'owner'}


async def test_pin_store_and_strict_root(world, running_app, settings, workspace):
    from backend.app import engineering_queue as q
    from conftest import make_settings
    from test_engineering import task, as_owner, set_item

    a = await running_app(settings)
    as_owner(a)
    repo = q.create_repo(a.ctx, SLUG, str(world.path), 'main')
    it = await task(a, repo, 'Live')
    store = q._store_id(a.ctx)
    claim = dict(repo, _claim=store)
    await eg.fetch_base(claim)
    live = claim['base_ref']
    set_item(a, it['id'], status='running', attempt=1, launch_input=json.dumps([claim, it]))
    await a.stop()
    prefix = 'refs/waw-engineering/bases/'
    legacy = prefix + 'b' * 32
    git(world.path, 'update-ref', legacy, world.base)
    other = make_settings(world.tmp / 'second', workspace)
    b = await running_app(other)
    linked = world.tmp / 'linked'
    git(world.path, 'worktree', 'add', '--detach', str(linked), world.base)
    q.create_repo(b.ctx, SLUG, str(linked), 'main')
    assert store != q._store_id(b.ctx)
    await b.stop()
    b = await running_app(other)
    for name in (live, legacy):
        assert git(world.path, 'rev-parse', '--verify', name) == world.base
    await b.stop()
    a = await running_app(settings)
    assert store == q._store_id(a.ctx) and live.startswith(prefix + store + '/')
    nested = world.path / 'gone'
    nested.mkdir()
    await eg.prune_bases(str(nested), store, set())
    assert git(world.path, 'rev-parse', '--verify', live) == world.base


async def test_copied_store_reset_contract(world, running_app, settings, workspace, monkeypatch):
    import shlex
    import sqlite3
    from contextlib import closing
    from conftest import make_settings
    from backend.app import engineering_queue as q

    from test_engineering import Fake, as_owner, task, set_item, act
    monkeypatch.setitem(sys.modules, 'backend.app.engineering_force', Fake().modules()[0])
    monkeypatch.setattr(q, 'TICK', 3600)
    original = await running_app(settings)
    as_owner(original)
    repo = q.create_repo(original.ctx, SLUG, str(world.path), 'main')
    store = q._store_id(original.ctx)
    claim = dict(repo, _claim=store)
    await eg.fetch_base(claim)
    it = await task(original, repo, 'Inherited')
    set_item(original, it['id'], status='running', attempt=1, launch_input=json.dumps([claim, it]))
    other = make_settings(world.tmp / 'copy', workspace)
    other.state_dir.mkdir(parents=True, exist_ok=True)
    docs = Path(__file__).resolve().parents[2] / 'docs'
    command = next(line.strip() for line in (docs / 'ENGINEERING_GITHUB.md').read_text().splitlines()
                   if line.strip().startswith('sqlite3 workspace.sqlite3 ') and 'engineering:pin_store' in line)
    assert command in (docs / 'SCHEMA.md').read_text()
    _, filename, sql = shlex.split(command)
    with closing(sqlite3.connect(original.ctx.db.path)) as src, closing(sqlite3.connect(other.state_dir / filename)) as dst:
        src.backup(dst)
        assert dst.execute(sql).rowcount == 1
        dst.commit()
    copy = await running_app(other)
    as_owner(copy)
    assert (await act(copy, it, 'release-launch'))['reason_code'] == 'launch_released'
    assert q._store_id(copy.ctx) != store and q._store_id(original.ctx) == store
    assert git(world.path, 'rev-parse', '--verify', claim['base_ref']) == world.base


async def test_startup_recovery_failure(running_app, monkeypatch, settings, world):
    from backend.app import engineering_queue as q
    from test_engineering import as_owner, task, set_item, db_item

    h = await running_app(settings)
    as_owner(h)
    repo = q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    it = await task(h, repo, 'Interrupted')
    intent = json.dumps(dict(op='merge', step='merge'))
    set_item(h, it['id'], status='review', intent=intent, pr_number=101, pr_state='open')
    await h.stop()

    def fail(ctx):
        raise RuntimeError('recovery unavailable')

    monkeypatch.setattr(q, 'recover', fail)
    h = await running_app(settings)
    as_owner(h)
    root = '/api/v1/engineering'
    overview = (await h.api.get(root)).json()
    assert overview['recovery_failed'] and q.state(h.ctx)['task'] is None
    assert overview['items'][0]['actions'] == []
    base = f"/repos/{repo['id']}"
    paths = ['/teams', '/repos', base] + [base + '/' + a for a in ('sync','tasks','triage','dispatch','replace-checkout')]
    paths += [f"/items/{it['id']}/{action}" for action in q.ACTIONS]
    for path in paths:
        result = await h.api.post(root + path, json={})
        assert result.status_code == 503 and result.json()['error']['code'] == 'ENG_RECOVERY_FAILED'
    assert (await h.api.delete(root + base)).status_code == 503
    assert db_item(h, it['id']).intent == intent


async def test_startup_bad_checkout(world, running_app, settings, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import as_owner, items

    h = await running_app(settings)
    bad = world.tmp / 'loop'
    bad.mkdir()
    git(bad, 'init', '-q')
    q.create_repo(h.ctx, 'acme/bad', str(bad), 'main')
    q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    claim = dict(world.repo, _claim=q._store_id(h.ctx))
    await eg.fetch_base(claim)
    await h.stop()
    bad.rename(world.tmp / 'former')
    bad.symlink_to(bad)
    warnings = []
    monkeypatch.setattr(q.log, 'warning', lambda *args: warnings.append(args))
    h = await running_app(settings)
    as_owner(h)
    assert await items(h) == {} and any(str(bad) in args for args in warnings)
    assert not git(world.path, 'for-each-ref', claim['base_ref'])


async def test_item_marker_matches_discovery_errors(world, running_app, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import act, as_owner, by_title, set_item, task

    h = await running_app()
    as_owner(h)
    monkeypatch.setattr(gh_limits.LIMITER.cfg, 'mutation_gap', 0.0)
    repo = q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    it = await task(h, repo, 'Marker')
    assert it['marker'] == eg.marker(it['id'])
    await eg.publish(repo, world.item())
    set_item(h, it['id'], status='held', held_from='verified', publication_started=True, branch='waw/it-1',
             commit=world.commit, verified_base='main', base_sha=world.base)
    failure = (await act(h, it, 'refresh', status=409))['error']
    row = await by_title(h, 'Marker')
    assert failure['details']['marker'] == row['marker'] == it['marker']
    assert failure['details']['candidates'] == row['candidates'] and row['candidates'][0]['marked'] is False
    with pytest.raises(ApiError) as exc:
        await eg.check_pr(repo, world.item(id='odd id!', pr_number=101))
    assert exc.value.details['marker'] == '<!-- waw-engineering-item: odd_id_ -->'


async def test_fork_head_and_duplicate_scope(world):
    await eg.publish(world.repo, world.item())
    world.pr(headRepo='fork/widgets', headRefOid=world.base)
    assert (await eg._rest_view(world.repo, 101))['headRefOid'] == world.base
    detail = (await eg._detail(world.repo, 101))['pr']
    assert detail['isCrossRepository'] and detail['headRefOid'] == world.base
    own = await eg.publish(world.repo, world.item())
    assert own['pr_number'] == 102 and own['head_sha'] == world.commit
    with pytest.raises(ApiError, match='Base ref'):
        await eg._create(dict(world.repo, base='release'), world.item(), 'missing target')
    git(world.path, 'push', 'origin', 'main:release')
    different = await eg._create(dict(world.repo, base='release'), world.item(), 'different target')
    assert different['number'] == 103
    with pytest.raises(ApiError, match='already exists'):
        await eg._create(world.repo, world.item(), 'duplicate')


async def test_fake_closure_and_pull_filters(world):
    await eg.publish(world.repo, world.item())
    revised = world.revise('second')
    git(world.path, 'push', 'origin', f'{revised}:refs/heads/waw/it-1')
    world.pr(state='CLOSED')
    git(world.path, 'push', 'origin', ':waw/it-1')
    world.update(lambda st: st['prs'].append(dict(st['prs'][0], number=102, headRepo='fork/widgets', state='OPEN')))
    path = f'repos/{SLUG}/pulls?head=acme:waw/it-1'
    assert await eg._pages(path) == []
    assert [p['number'] for p in await eg._pages(path.replace('acme:', 'fork:'))] == [102]
    for state in ('closed', 'all'):
        row, = await eg._pages(path + '&state=' + state)
        assert row['number'] == 101 and row['head']['sha'] == revised


async def verified_task(world, running_app, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import Fake, as_owner, by_title, task, tick

    fake = Fake()
    monkeypatch.setitem(sys.modules, 'backend.app.engineering_force', fake.modules()[0])
    monkeypatch.setattr(q, 'TICK', 3600)
    monkeypatch.setattr(q, 'INSPECT_SECONDS', 3600)
    h = await running_app()
    as_owner(h)
    monkeypatch.setattr(gh_limits.LIMITER.cfg, 'mutation_gap', 0.0)
    repo = q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    q.update_repo(h.ctx, repo['id'], dict(project_id='p1', team_id='t1', mode='manual'))
    await task(h, repo, 'Widget')
    await tick(h)
    fake.finish(await by_title(h, 'Widget'), branch='waw/it-1', base_sha=world.base, commit=world.commit)
    await tick(h)
    it = await by_title(h, 'Widget')
    assert it['status'] == 'verified' and it['attempt'] == 1
    return h, repo, it, fake


@pytest.mark.parametrize('condition,code', [('unknown', 'ENG_GH_CI'), ('failed', 'ENG_GH_CI'),
    ('pending', 'ENG_GH_CI'), ('feedback', 'ENG_GH_FEEDBACK'), ('approval', 'ENG_GH_APPROVAL')])
async def test_merge_offer_and_live_policy(world, running_app, monkeypatch, condition, code):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    await act(h, it, 'ready')
    if condition == 'approval':
        q.update_repo(h.ctx, repo['id'], dict(mode='automatic', paused=True))
    checks = {'unknown': [], 'pending': [_run('test', None, 'IN_PROGRESS')], 'failed': [_run('test', 'FAILURE')]}
    reviews = [_review('CHANGES_REQUESTED', world.commit, body='fix this')] if condition == 'feedback' else []
    world.pr(checks=checks.get(condition, [_run('test')]), latestReviews=reviews)
    row = await act(h, it, 'refresh')
    assert row['status'] == 'review' and 'merge' not in row['actions'] and 'refresh' in row['actions']
    if condition in checks:
        assert row['ci'] == condition
    assert (await act(h, it, 'merge', status=409))['error']['code'] == code
    assert not world.calls('pr', 'merge')
    _green(world)
    world.pr(latestReviews=[_review('APPROVED', world.commit)] if condition == 'approval' else [])
    if condition != 'failed':
        assert 'merge' in (await act(h, it, 'refresh'))['actions']
    else:
        assert (await by_title(h, 'Widget'))['ci'] == 'failed'  # stale cached refusal must not gate the route
    assert (await act(h, it, 'merge'))['status'] == 'merged'


@pytest.mark.parametrize('condition', ['unknown', 'failed', 'automatic', 'partial'])
async def test_live_refusal_replaces_policy(world, running_app, monkeypatch, condition):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title, db_item

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    await act(h, it, 'ready')
    _green(world)
    world.pr(latestReviews=[_review('APPROVED', world.commit)])
    row = await act(h, it, 'refresh')
    assert row['approved'] and 'merge' in row['actions']
    world.pr(checks=[] if condition == 'unknown' else [_run('test', 'FAILURE')], latestReviews=[])
    if condition == 'automatic':
        q.update_repo(h.ctx, repo['id'], {'mode': 'automatic'})
        await q.merge_item(h.app, it['id'], auto=True)
    elif condition == 'partial':
        world.pr(comments=[{'id': 'broken'}])
        await act(h, it, 'merge', status=502)
    else:
        await act(h, it, 'merge', status=409)
    row = await by_title(h, 'Widget')
    assert not row['approved'] and 'merge' not in row['actions'] and not world.calls('pr', 'merge')
    assert row['ci'] == ('unknown' if condition in ('partial', 'unknown') else 'failed')
    assert bool(db_item(h, it['id']).checked_at) == (condition != 'partial')
    if condition == 'automatic':
        assert row['reason_code'] == 'automatic_merge_failed'


@pytest.mark.parametrize('action', ['publish', 'ready', 'merge'])
async def test_remote_target_offer(world, running_app, monkeypatch, action):
    from test_engineering import act, by_title, set_item

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    if action == 'publish':
        set_item(h, it['id'], status='verified')
    if action == 'merge':
        _green(world)
        await act(h, it, 'ready')
    assert action in (await by_title(h, 'Widget'))['actions']
    git(world.path, 'push', 'origin', 'main:release')
    world.pr(baseRefName='release')
    set_item(h, it['id'], pr_base='release')
    assert action not in (await by_title(h, 'Widget'))['actions']
    assert (await act(h, it, action, status=409))['error']['code'] == 'ENG_GH_BASE'


@pytest.mark.parametrize('change', ['scheduler', 'refresh', 'absence', 'identify', 'taken', 'failed', 'cancel', 'invalid-ref'])
async def test_retry_discovery_retains_proof(world, running_app, monkeypatch, change):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title, tick

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)

    async def lost(*args):
        raise ApiError(504, 'GH_TIMEOUT', 'lost creation')

    with monkeypatch.context() as mp:
        mp.setattr(eg, '_create', lost)
        await act(h, it, 'publish', status=504)
    git(world.path, 'push', 'origin', ':waw/it-1')
    absent = await act(h, it, 'refresh')
    assert absent['reason_code'] == 'publication_absent'
    assert (await act(h, it, 'queue'))['status'] == 'verified'
    if change in ('taken', 'failed', 'cancel', 'invalid-ref'):
        if change == 'taken':
            git(world.path, 'push', 'origin', 'main:waw/it-1')
            await act(h, it, 'publish', status=409)
        elif change == 'failed':
            await eg.publish(repo, it)
            monkeypatch.setattr(eg, '_pages', lost)
            await act(h, it, 'publish', status=504)
        elif change == 'invalid-ref':
            git(world.path, 'push', 'origin', 'main:waw/it-1')
            async def broken(*args, **kw):
                return {'repository': {'ref': {'target': {'oid': None}}}}
            monkeypatch.setattr(eg, '_graphql', broken)
            await act(h, it, 'refresh', status=502)
        else:
            async def interrupted(*args):
                raise asyncio.CancelledError
            monkeypatch.setattr(eg, 'publication', interrupted)
            with pytest.raises(asyncio.CancelledError):
                await q.refresh_item(h.app, it['id'])
            q.recover(h.ctx)
        row = await by_title(h, 'Widget')
        assert row['publication_pending'] and set(row['actions']) == {'refresh', 'abandon'}
        await act(h, it, 'revise', {'feedback': 'discard'}, status=409)
        if change == 'taken':
            assert row['observation_data'] == {'absent': True, 'remote_head': world.base}
            assert (await act(h, it, 'refresh'))['observation_data'] == row['observation_data']
        else:
            assert not row['observation_data']
        return
    await eg.publish(repo, it)
    world.update(lambda st: st['prs'].append(dict(st['prs'][0], number=102, url='other', body='other')))
    await act(h, it, 'publish', status=409)
    row = await by_title(h, 'Widget')
    assert row['publication_pending'] and row['status'] == 'held' and len(row['candidates']) == 2
    assert set(row['actions']) == {'refresh', 'abandon'}
    await act(h, it, 'revise', {'feedback': 'discard'}, status=409)
    if change == 'identify':
        assert (await act(h, it, 'refresh', {'pr_number': 101}))['reason_code'] == 'publication_found'
        assert (await act(h, it, 'queue'))['status'] == 'review'
    elif change == 'absence':
        world.update(lambda st: st.update(prs=[]))
        git(world.path, 'push', 'origin', ':waw/it-1')
        assert (await act(h, it, 'refresh'))['observation_data']['absent']
        assert (await act(h, it, 'queue'))['status'] == 'verified'
    else:
        assert (await act(h, it, 'abandon'))['reason_code'] == 'candidate_confirmation'
        world.update(lambda st: st['prs'].append(dict(st['prs'][0], number=103, url='third')))
        if change == 'scheduler':
            q.update_repo(h.ctx, repo['id'], dict(mode='assisted', paused=True))
            monkeypatch.setattr(q, 'REFRESH_SECONDS', 0)
            await tick(h)
        else:
            await act(h, it, 'refresh')
        changed = await by_title(h, 'Widget')
        assert changed['reason_code'] == 'observation_changed' and len(changed['candidates']) == 3
        assert (await act(h, it, 'abandon'))['reason_code'] == 'candidate_confirmation'
        assert len((await act(h, it, 'abandon'))['abandoned_prs']) == 3


async def test_lost_ready_first_observation(world, running_app, monkeypatch):
    from test_engineering import act, by_title

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    world.update(lambda st: st.update(lose_ready=True))
    real = eg._rest_view
    answers = []

    async def read(*args):
        pr = await real(*args)
        if world.calls('pr', 'ready'):
            if not answers:
                pr['headRefOid'] = world.base
            answers.append(pr['headRefOid'])
        return pr

    monkeypatch.setattr(eg, '_rest_view', read)
    assert (await act(h, it, 'ready', status=409))['error']['code'] == 'ENG_GH_HEAD'
    assert (await by_title(h, 'Widget'))['intent'] == 'ready' and answers == [world.base]
    assert (await act(h, it, 'refresh'))['reason_code'] == 'ready_confirmed'
    assert answers == [world.base, world.commit] and len(world.calls('pr', 'ready')) == 1


async def test_failed_branch_lookup_retains_obligation(world, running_app, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    create = eg._create

    async def lost(*args):
        await create(*args)
        raise ApiError(504, 'GH_TIMEOUT', 'lost')

    async def unavailable(*args):
        raise ApiError(504, 'GH_TIMEOUT', 'branch lookup failed')

    monkeypatch.setattr(eg, '_create', lost)
    await act(h, it, 'publish', status=504)
    world.pr(state='CLOSED')
    assert (await act(h, it, 'refresh'))['observation_data']['remote_head'] == world.commit
    with monkeypatch.context() as mp:
        mp.setattr(eg, '_branch_head', unavailable)
        await q.refresh_item(h.app, it['id'], scheduled=True)
    assert not (await by_title(h, 'Widget'))['observation']
    shown = await act(h, it, 'refresh')
    moved = world.revise('new branch work')
    git(world.path, 'push', 'origin', 'work:waw/it-1')
    changed = await act(h, it, 'abandon', {'observation': shown['observation']})
    assert changed['reason_code'] == 'observation_changed' and not changed['abandoned_prs']
    assert changed['observation_data']['remote_head'] == moved
    assert (await act(h, it, 'abandon'))['abandoned_prs'][0]['remote_head'] == moved


@pytest.mark.parametrize('op', ['ready', 'merge', 'lost-ready', 'missing-checkout', 'branch-taken', 'stale-merge'])
async def test_mutation_identity_and_checkout_exits(world, running_app, monkeypatch, op):
    from test_engineering import act, by_title, tick, db_item

    h, repo, it, fake = await verified_task(world, running_app, monkeypatch)
    if op == 'branch-taken':
        await eg.publish(repo, world.item())
        await act(h, it, 'publish', status=409)
        collision = await by_title(h, 'Widget')
        assert collision['reason_code'] == 'branch_taken' and json.loads(db_item(h, it['id']).intent)['new_branch']
        await act(h, it, 'queue')
        await tick(h)
        assert fake.launches[-1]['attempt'] == 2 and not fake.launches[-1]['branch']
        fake.finish(await by_title(h, 'Widget'), branch='waw/replacement', base_sha=world.base, commit=world.commit)
        await tick(h)
        assert (await act(h, it, 'publish'))['pr_number'] == 102
        return
    await act(h, it, 'publish')
    if op == 'stale-merge':
        await act(h, it, 'hold')
        world.pr(state='MERGED')
        shown = await act(h, it, 'refresh')
        assert shown['held_from'] == 'merged' and shown['observation']
        stale = await act(h, it, 'queue', {})
        assert stale['reason_code'] == 'observation_stale' and stale['held_from'] == 'merged'
        assert (await act(h, it, 'queue', {'observation': shown['observation']}))['status'] == 'merged'
        return
    if op == 'missing-checkout':
        world.path.rename(world.tmp / 'moved')
        world.pr(state='MERGED')
        assert (await act(h, it, 'refresh'))['status'] == 'merged'
        return
    if op == 'merge':
        await act(h, it, 'ready')
        _green(world)
    if op == 'lost-ready':
        _green(world)
        world.pr(latestReviews=[_review('APPROVED', world.commit)])
        assert (await act(h, it, 'refresh'))['approved']
        world.update(lambda st: st.update(lose_ready=True))
        real = eg._rest_view
        moved = world.revise('moved')

        async def view(*args):
            if world.calls('pr', 'ready'):
                git(world.path, 'push', 'origin', 'work:waw/it-1')
                world.pr(body='removed')
            return await real(*args)

        monkeypatch.setattr(eg, '_rest_view', view)
    else:
        world.pr(body='removed')
    await act(h, it, 'merge' if op == 'merge' else 'ready', status=409)
    held = await by_title(h, 'Widget')
    assert held['status'] == 'held' and held['reason_code'] == 'identity_unconfirmed'
    assert not held['approved'] and held['ci'] == 'unknown' and not db_item(h, it['id']).checked_at
    assert 'abandon' in held['actions'] and 'revise' not in held['actions']
    if op == 'lost-ready':
        assert held['intent'] == 'ready' and held['candidates'][0]['head_sha'] == moved
    await act(h, it, 'refresh', status=409)
    again = await by_title(h, 'Widget')
    assert (again['observation'], again['actions']) == (held['observation'], held['actions'])
    await act(h, it, 'abandon')
    assert (await act(h, it, 'abandon'))['reason_code'] == 'abandoned'


@pytest.mark.parametrize('case', ['direct', 'lost', 'edited', 'restored-open'])
async def test_merge_ownership_and_payload_lifetime(world, running_app, monkeypatch, case):
    from test_engineering import act, by_title, db_item

    h, repo, it, _ = await verified_task(world, running_app, monkeypatch)
    if case == 'restored-open':
        create = eg._create

        async def lost(*args):
            await create(*args)
            raise ApiError(504, 'GH_TIMEOUT', 'lost')

        monkeypatch.setattr(eg, '_create', lost)
        await act(h, it, 'publish', status=504)
        world.pr(title='edited')
        assert (await act(h, it, 'refresh'))['reason_code'] == 'publication_incomplete'
        world.pr(title='Widget')
        assert (await act(h, it, 'refresh'))['held_from'] == 'review'
        assert not db_item(h, it['id']).intent
        await act(h, it, 'queue')
    else:
        await act(h, it, 'publish')
    row = await act(h, it, 'ready')
    _green(world)
    if case in ('edited', 'restored-open'):
        world.pr(title='maintainer edit')
        await eg.merge(dict(repo, merge_method='squash'), row)
        assert world.remote_head('main') != world.commit
        landed = await act(h, it, 'refresh')
        assert landed['status'] == 'merged' and landed['reason_code'] == ''
        return
    world.pr(latestReviews=[_review('APPROVED', world.commit)])
    assert (await act(h, it, 'refresh'))['approved']
    real = eg._rest_view

    async def read(r, n):
        if world.calls('pr', 'merge'):
            world.pr(body='removed')
        return await real(r, n)

    world.update(lambda st: st.update(lose_merge=case == 'lost'))
    monkeypatch.setattr(eg, '_rest_view', read)
    await act(h, it, 'merge', status=409)
    held = await by_title(h, 'Widget')
    assert held['status'] == 'held' and held['intent'] == 'merge' and len(world.calls('pr', 'merge')) == 1
    assert not held['approved'] and held['ci'] == 'unknown' and not db_item(h, it['id']).checked_at
    await act(h, it, 'refresh', status=409)
    assert (await by_title(h, 'Widget'))['candidates'][0]['marked'] is False


@pytest.mark.parametrize('case', ['closed', 'closed-recovery', 'merged-other', 'queue', 'confirmation', 'changed-body',
                                  'unmarked', 'multiple', 'detach-one', 'detach-many', 'preflight', 'preflight-abandon',
                                  'restored', 'accept-edits'])
async def test_real_publication_identity_and_recovery(world, running_app, monkeypatch, case):
    from backend.app import engineering_queue as q
    from test_engineering import act, as_owner, by_title, set_item, task

    monkeypatch.setattr(q, 'TICK', 3600)
    monkeypatch.setattr(q, 'INSPECT_SECONDS', 3600)
    h = await running_app()
    as_owner(h)
    monkeypatch.setattr(gh_limits.LIMITER.cfg, 'mutation_gap', 0.0)
    repo = q.create_repo(h.ctx, SLUG, str(world.path), 'main')
    it = await task(h, repo, 'Widget')
    set_item(h, it['id'], status='verified', branch='waw/it-1', verified_base='main', base_sha=world.base,
             commit=world.commit, evidence='tests passed')
    if case.startswith('preflight'):
        await eg.publish(repo, world.item())
        world.pr(state='CLOSED', body='other work')
        git(world.path, 'push', 'origin', ':waw/it-1')
        await act(h, it, 'publish', status=409)
        row = await by_title(h, 'Widget')
        assert row['status'] == 'held' and not row['intent'] and not row['publication_pending']
        assert 'Branch name taken' in row['detail'] and not world.remote_head('waw/it-1')
        row = await act(h, it, 'queue' if case == 'preflight' else 'abandon')
        assert not row['branch'] and (row['status'] == 'queued' or row['held_from'] == 'backlog')
        return
    if case == 'closed':
        await eg.publish(repo, await by_title(h, 'Widget'))
        world.pr(state='CLOSED')
        await act(h, it, 'publish', status=409)
    elif case == 'confirmation':
        await act(h, it, 'publish')
        await act(h, it, 'ready')
        _green(world)
        real = eg._rest_view

        async def read(r, n):
            if world.calls('pr', 'merge'):
                raise ApiError(429, 'GH_RATE_LIMITED', 'read throttled')
            return await real(r, n)

        with monkeypatch.context() as mp:
            mp.setattr(eg, '_rest_view', read)
            await act(h, it, 'merge', status=429)
        assert (await by_title(h, 'Widget'))['intent'] == 'merge'
        from test_engineering import assert_public_observation
        shown = await act(h, it, 'refresh')
        assert shown['held_from'] == 'merged'
        assert_public_observation(h, shown)
        assert (await act(h, it, 'queue'))['status'] == 'merged'
        assert len(world.calls('pr', 'merge')) == 1
        return
    else:
        create = eg._create

        async def interrupted(*args):
            made = await create(*args)
            if case == 'queue':
                world.pr(mergeQueueEntry={'state': 'QUEUED'}, isDraft=False)
                return made
            raise ApiError(429, 'GH_RATE_LIMITED', 'lost answer')

        monkeypatch.setattr(eg, '_create', interrupted)
        await act(h, it, 'publish', status=409 if case == 'queue' else 429)
        assert (await by_title(h, 'Widget'))['intent'] == 'publish'
        if case in ('restored', 'accept-edits'):
            from test_engineering import Fake
            fake = Fake()
            monkeypatch.setitem(sys.modules, 'backend.app.engineering_force', fake.modules()[0])
            q.update_repo(h.ctx, repo['id'], dict(project_id='p1', team_id='t1', mode='manual'))
            dep = await task(h, repo, 'Dependent')
            await act(h, dep, 'edit', {'depends_on': [it['id']]})
            world.pr(title='edited', state='MERGED')
            row = await act(h, it, 'refresh')
            assert row['held_from'] == 'merged' and 'description was changed' in row['detail'] and not row['published_sha']
            from test_engineering import assert_public_observation
            assert_public_observation(h, row)
            if case == 'restored':
                world.pr(title='Widget')
                row = await act(h, it, 'refresh')
                assert row['published_sha'] == world.commit and row['held_from'] == 'merged'
            else:
                world.pr(title='edited again')
                assert (await act(h, it, 'queue'))['status'] == 'held'
            await q.tick(h.app)
            assert not fake.launches
            row = await act(h, it, 'queue')
            assert row['status'] == 'merged' and row['published_sha'] == world.commit
            await q.tick(h.app)
            assert fake.launches[0]['id'] == dep['id']
            return
        if case in ('unmarked', 'multiple', 'detach-one', 'detach-many'):
            body = world.read()['prs'][0]['body']
            if case in ('unmarked', 'detach-one'):
                world.pr(body='stripped')
            else:
                world.update(lambda st: st['prs'].append(dict(st['prs'][0], number=102, url='copied', state='CLOSED')))
            if case.startswith('detach'):
                world.pr(state='CLOSED')
                git(world.path, 'push', 'origin', ':waw/it-1')
            await act(h, it, 'abandon')
            kept = await by_title(h, 'Widget')
            assert kept['publication_pending'] and kept['branch'] and kept['status'] == 'held' and '#101' in kept['detail']
            assert not kept['pr_number'] and kept['commit'] == world.commit
            assert eg.marker(it['id']) in kept['detail'] and world.commit in kept['detail']
            if case.startswith('detach'):
                row = await act(h, it, 'abandon')
                assert row['held_from'] == 'backlog' and not row['branch']
                assert [p['pr_number'] for p in row['abandoned_prs']] == ([101] if case == 'detach-one' else [101, 102])
                assert all(p['head_sha'] == world.commit and p['pr_state'] == 'closed' for p in row['abandoned_prs'])
                return
            world.pr(body=body)
            row = await act(h, it, 'refresh', {'pr_number': 101})
            assert row['pr_number'] == 101 and row['held_from'] == 'review'
            world.pr(state='CLOSED')
            git(world.path, 'push', 'origin', ':waw/it-1')
            assert (await act(h, it, 'refresh'))['pr_state'] == 'closed'
            assert (await act(h, it, 'abandon'))['abandoned_prs'][0]['head_sha'] == world.commit
            return
        if case == 'closed-recovery':
            world.pr(state='CLOSED')
        if case == 'merged-other':
            other = world.revise('foreign change')
            git(world.path, 'push', 'origin', f'{other}:refs/heads/waw/it-1')
            world.pr(state='MERGED', headRefOid=other)
        set_item(h, it['id'], title='Edited', body='Changed by sync')
        world.path.rename(world.path.with_name('lost'))
        row = await act(h, it, 'refresh')
        if case == 'merged-other':
            assert row['status'] == 'held' and other in row['detail'] and not row['published_sha']
            return
        if case in ('queue', 'changed-body'):
            assert row['status'] == 'held' and row['held_from'] == 'review' and row['merge_queued'] == (case == 'queue') and row['published_sha'] == world.commit
            return
    row = await by_title(h, 'Widget' if case == 'closed' else 'Edited')
    assert row['status'] == 'held' and row['pr_number'] == 101 and row['pr_state'] == 'closed' and not row['intent']
    assert not (await act(h, row, 'abandon'))['pr_number']


@pytest.mark.parametrize('method', ['merge', 'squash', 'rebase'])
async def test_fake_merge_preserves_new_base_files(world, method):
    await eg.publish(world.repo, world.item())
    base = commit(world.path, 'new', 'keep me', 'new base file')
    git(world.path, 'push', 'origin', 'main')
    _green(world)
    await eg.merge({**world.repo, 'merge_method': method}, world.item(published_sha=world.commit))
    assert world.remote_head('main') not in (world.commit, base)
    observed = await eg.check_pr(world.repo, world.item())
    assert observed['pr_state'] == 'merged' and observed['head_sha'] == world.commit
    assert git(world.remote, 'show', 'main:new') == 'keep me'
    assert git(world.remote, 'show', 'main:fix.py') == 'fixed = True'
    assert git(world.remote, 'show', '-s', '--format=%P', 'main').split() == ([base, world.commit] if method == 'merge' else [base])


@pytest.mark.parametrize('action', ['create', 'rebase'])
async def test_fake_zero_commit_pr(world, action):
    if action == 'rebase':
        await eg.publish(world.repo, world.item())
        _green(world)
    git(world.path, 'push', 'origin', 'work:main')
    with pytest.raises(ApiError, match='No commits'):
        if action == 'create':
            await eg.publish(world.repo, world.item())
        else:
            await eg.merge(dict(world.repo, merge_method='rebase'), world.item(published_sha=world.commit))
    assert world.remote_head('main') == world.commit
    assert [p['state'] for p in world.read()['prs']] == ([] if action == 'create' else ['OPEN'])


async def test_fake_rebase_refuses_merge_only_changes(world):
    base = commit(world.path, 'base', 'current', 'advance base')
    git(world.path, 'push', 'origin', 'main')
    git(world.path, 'checkout', 'work')
    git(world.path, 'merge', '--no-commit', 'main')
    sha = commit(world.path, 'resolution', 'keep me', 'merge pinned base')
    git(world.path, 'checkout', 'main')
    item = world.item(commit=sha, base_sha=base)
    await eg.publish(world.repo, item)
    _green(world)
    with pytest.raises(ApiError, match='nonlinear'):
        await eg.merge(dict(world.repo, merge_method='rebase'), dict(item, published_sha=sha))
    assert world.remote_head('main') == base and world.read()['prs'][0]['state'] == 'OPEN'


async def test_unpublished_head_cannot_be_readied_or_merged(world):
    await eg.publish(world.repo, world.item())
    _green(world)
    for action in (eg.ready, eg.merge):
        with pytest.raises(ApiError) as err:
            await action(world.repo, world.item(published_sha=world.base))
        assert err.value.code == 'ENG_GH_HEAD'
    assert not world.calls('pr', 'ready') and not world.calls('pr', 'merge')


async def test_publish_revision_moves_the_branch_by_lease_refreshes_via_rest_and_returns_to_draft(world):
    first = await eg.publish(world.repo, world.item())
    world.pr(isDraft=False)
    revised = world.revise("fixed = 'better'\n")

    out = await eg.publish(world.repo, world.item(commit=revised, published_sha=world.commit, title="Fix it",
                                                  evidence={"tests": "13 passed"}))

    pr = world.read()["prs"][0]
    assert out == {**first, 'published_sha': revised, 'remote_head': revised, 'head_sha': revised} and world.remote_head('waw/it-1') == revised
    assert pr["isDraft"] and pr["title"] == "Fix it" and '"tests": "13 passed"' in pr["body"] and revised in pr["body"]
    assert world.calls("pr", "edit") == [] and len(world.calls("api", "-i", "-X", "PATCH")) == 1
    assert len(world.calls("pr", "create")) == 1


async def test_an_interrupted_revision_still_returns_to_draft(world):
    await eg.publish(world.repo, world.item())
    world.pr(isDraft=False)
    revised = world.revise("fixed = 'better'\n")
    git(world.path, "push", "-q", "origin", f"{revised}:refs/heads/waw/it-1")  # pushed, then interrupted

    await eg.publish(world.repo, world.item(commit=revised, published_sha=world.commit))
    assert world.read()["prs"][0]["isDraft"] is True

    await eg.ready(world.repo, world.item(commit=revised, published_sha=revised))  # reviewed again: publishing the same commit keeps it ready
    await eg.publish(world.repo, world.item(commit=revised, published_sha=revised))
    assert world.read()["prs"][0]["isDraft"] is False


async def test_publish_never_overwrites_commits_it_did_not_publish(world):
    await eg.publish(world.repo, world.item())
    git(world.path, "checkout", "-q", "-b", "contrib", world.commit)
    contributed = commit(world.path, "extra.py", "x = 1\n", "a maintainer's fixup")
    git(world.path, "push", "-q", "origin", "contrib:waw/it-1")
    git(world.path, "checkout", "-q", "main")
    revised = world.revise("fixed = 'mine'\n")

    with pytest.raises(ApiError) as e:  # the PR is ours, but the branch moved since we published
        await eg.publish(world.repo, world.item(commit=revised, published_sha=world.commit))
    assert e.value.code == "ENG_GH_BRANCH_MOVED" and e.value.details["remote_head"] == contributed
    with pytest.raises(ApiError) as e:  # nothing published before: the branch must be new
        await eg.publish(world.repo, world.item(commit=revised))
    assert e.value.code == "ENG_GH_BRANCH_TAKEN"
    assert world.remote_head("waw/it-1") == contributed


async def test_publish_never_takes_over_a_foreign_branch(world):
    git(world.path, "checkout", "-q", "-b", "other", world.base)
    foreign = commit(world.path, "other.py", "x = 1\n", "someone else's work")
    git(world.path, "push", "-q", "origin", "other:waw/it-1")
    git(world.path, "checkout", "-q", "main")

    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item())
    assert e.value.code == "ENG_GH_BRANCH_TAKEN"
    assert world.remote_head("waw/it-1") == foreign and world.read()["prs"] == []


async def test_publish_resumes_after_an_interrupted_push(world):
    git(world.path, "push", "-q", "origin", f"{world.commit}:refs/heads/waw/it-1")  # pushed, then interrupted

    out = await eg.publish(world.repo, world.item())
    assert out["pr_number"] == world.read()["prs"][0]["number"] and world.remote_head("waw/it-1") == world.commit


async def test_publish_reconciles_a_lost_create_answer_instead_of_replaying(world):
    world.update(lambda st: st.update(lose_create=True))

    out = await eg.publish(world.repo, world.item())

    prs = world.read()["prs"]
    assert len(prs) == 1 and out["pr_number"] == prs[0]["number"] and out["pr_url"] == prs[0]["url"]
    assert len(world.calls("pr", "create")) == 1


async def test_publish_respects_closed_and_merged_prs(world):
    first = await eg.publish(world.repo, world.item())
    world.pr(state="CLOSED")
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_CLOSED" and len(world.read()["prs"]) == 1

    world.pr(state="MERGED", headRefOid=world.commit)
    assert (await eg.publish(world.repo, world.item()))['pr_state'] == 'merged'
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(commit=world.revise("late\n"), published_sha=world.commit))
    assert e.value.code == "ENG_GH_MERGED"
    with pytest.raises(ApiError) as e:
        await eg.publish(world.repo, world.item(pr_number=first["pr_number"], id="it-2"))
    assert e.value.code == "ENG_GH_NOT_OURS"


# ---------------------------------------------------------------------- status

async def test_thread_identity_follows_comment(world):
    from backend.app import engineering_queue as q
    await eg.publish(world.repo, world.item())
    comment = dict(id='c', author=None, originalCommit=dict(oid=world.commit), body='fix this')
    thread = dict(isResolved=False, isOutdated=False, path='app.py', line=40, comments=dict(nodes=[comment], totalCount=1))

    async def event():
        world.pr(threads=[thread])
        return (await eg.check_pr(world.repo, world.item()))['feedback_events'][0]

    first = await event()
    thread['line'] = 48
    moved = await event()
    assert first['text'] != moved['text'] and q._event_key(first) == q._event_key(moved)
    comment['body'] = 'edited'
    assert q._event_key(first) != q._event_key(await event())


async def test_check_pr_reports_state_ci_feedback_and_approval(world):
    assert 'author { __typename login }' in eg.COMMENTS_QUERY
    await eg.publish(world.repo, world.item())
    st = await eg.check_pr(world.repo, world.item())
    assert st == {"pr_base": "main", "feedback_events": [], "pr_state": "draft", "ci": "unknown", "feedback": "", "head_sha": world.commit, "approved": False,
                  'verified': True, 'pr_number': 101, 'pr_url': world.read()['prs'][0]['url']}

    world.pr(isDraft=False, reviewDecision="CHANGES_REQUESTED",
             checks=[_run("tests", "FAILURE", detailsUrl="https://ci/1"), _status("lint", "PENDING")],
             latestReviews=[_review("CHANGES_REQUESTED", world.commit, body="Rename it.")],
             comments=[{'author': {'__typename': 'Bot', 'login': 'github-actions'}, 'body': 'coverage', 'createdAt': '2099-02-01T00:00:00Z'},
                       {'author': {'__typename': 'User', 'login': 'build-bot'}, 'body': 'Also update docs.', 'createdAt': '2099-02-01T00:00:00Z'},
                       {"author": {'__typename': 'User', "login": "old"}, "body": "earlier", "createdAt": "2025-01-01T00:00:00Z"}],
             threads=[{"isResolved": False, "isOutdated": False, "path": "fix.py", "line": 1,
                       "comments": {"totalCount": 1, "nodes": [{"author": {"login": "rev"}, "body": "Use a constant."}]}},
                      {"isResolved": True, "isOutdated": False, "path": "fix.py", "line": 2,
                       "comments": {"totalCount": 1, "nodes": [{"author": {"login": "rev"}, "body": "resolved one"}]}}])
    st = await eg.check_pr(world.repo, world.item())
    assert (st["pr_state"], st["ci"], st["approved"]) == ("open", "failed", False)
    assert len(st['feedback_events']) == 4 and all(e['head'] == world.commit for e in st['feedback_events'])
    for text in ("Rename it.", "fix.py:1", "Use a constant.", "Also update docs.", "tests failure: https://ci/1"):
        assert text in st["feedback"]
    for text in ("resolved one", "coverage", "earlier"):
        assert text not in st["feedback"]

    world.pr(mergeable="CONFLICTING", reviewDecision="APPROVED", latestReviews=[_review("APPROVED", world.commit)],
             threads=[], comments=[], checks=[_run("t", None, "IN_PROGRESS")])
    st = await eg.check_pr(world.repo, world.item())
    assert (st["pr_state"], st["ci"], st["approved"]) == ("conflict", "pending", True) and "pinned base" in st["feedback"]

    world.pr(state="MERGED", headRefOid=world.commit)
    assert (await eg.check_pr(world.repo, world.item()))["pr_state"] == "merged"


@pytest.mark.parametrize('ref', [{}, {'target': {}}, {'target': {'oid': None}}, {'target': {'oid': 'z' * 40}}])
async def test_branch_requires_oid(world, monkeypatch, ref):
    async def answer(*args, **kwargs):
        return {'repository': {'ref': ref}}
    monkeypatch.setattr(eg, '_graphql', answer)
    with pytest.raises(ApiError) as exc:
        await eg.publication(world.repo, world.item())
    assert exc.value.code == 'ENG_GH_ANSWER'


@pytest.mark.parametrize('case', ['body', 'author', 'createdAt', 'valid', 'cycle', 'head', 'date', 'oid', 'thread',
                                  'count', 'reply', 'review', 'check'])
async def test_final_merge_fields(world, monkeypatch, case):
    await eg.publish(world.repo, world.item())
    world.pr(isDraft=False, checks=[_run('green')])
    graphql = eg._graphql
    final = False
    page = 0

    async def answer(query, **kw):
        nonlocal final, page
        data = await graphql(query, **kw)
        if query == eg.PR_QUERY:
            final = bool(world.calls('api', '-i', 'repos/' + SLUG))
        if not final:
            return data
        if query == eg.CHECKS_QUERY:
            if case == 'check':
                del data['repository']['object']['statusCheckRollup']['conn']['nodes'][0]['status']
            return data
        pr = data['repository']['pullRequest']
        if query == eg.PR_QUERY:
            nodes = pr['commits']['nodes']
            if case == 'head':
                pr['commits']['nodes'] = None
            elif case == 'date':
                nodes[0]['commit']['committedDate'] = 'invalid'
            elif case == 'oid':
                nodes[0]['commit']['oid'] = world.base
        if query == eg.REVIEWS_QUERY and case == 'review':
            review = _review('APPROVED', world.commit)
            del review['commit']
            pr['conn']['nodes'] = [review]
        if query == eg.THREADS_QUERY and case in ('thread', 'count', 'reply'):
            nodes = {'thread': None, 'count': [], 'reply': [{'id': 'r', 'author': None, 'originalCommit': {'oid': world.commit}}]}[case]
            pr['conn']['nodes'] = [dict(id='t', isResolved=False, isOutdated=False, path='file', line=None,
                                       comments=dict(totalCount=1, nodes=nodes))]
        if query == eg.COMMENTS_QUERY:
            page += 1
            if case == 'cycle' and page <= 3:
                pr['conn']['pageInfo'].update(hasNextPage=True, endCursor=['100', '200', '100'][page-1])
            elif case in ('body', 'author', 'createdAt', 'valid'):
                if page == 1:
                    pr['conn']['pageInfo'].update(hasNextPage=True, endCursor='100')
                else:
                    node = dict(id='late', author=None, createdAt='2099-01-01T00:00:00Z', body='please fix')
                    node.pop(case, None)
                    pr['conn']['nodes'] = [node]
        return data

    monkeypatch.setattr(eg, '_graphql', answer)
    with pytest.raises(ApiError) as error:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert final and error.value.code == ('ENG_GH_FEEDBACK' if case == 'valid' else 'ENG_GH_ANSWER')
    assert not world.calls('pr', 'merge')


@pytest.mark.parametrize('connection', ['checks', 'reviews', 'threads', 'comments'])
@pytest.mark.parametrize('missing', ['connection', 'nodes', 'pageInfo', 'hasNextPage'])
async def test_partial_page_is_not_evidence(world, monkeypatch, connection, missing):
    await eg.publish(world.repo, world.item())
    world.pr(isDraft=False, checks=[_run('ok')] * 101)
    graphql = eg._graphql
    query = getattr(eg, connection.upper() + '_QUERY')
    pages = 0

    async def broken(q, **kw):
        nonlocal pages
        data = await graphql(q, **kw)
        if q == query:
            pages += 1
            if connection == 'checks' and pages <= 2:
                return data  # the first merge check succeeds; break the final validation
            parent = data['repository']['object']['statusCheckRollup'] if connection == 'checks' else data['repository']['pullRequest']
            if not kw['after']:
                parent['conn']['pageInfo'].update(hasNextPage=True, endCursor='100')
            elif missing == 'connection':
                if connection == 'checks':
                    data['repository']['object']['statusCheckRollup'] = None
                else:
                    del parent['conn']
            elif missing == 'hasNextPage':
                del parent['conn']['pageInfo'][missing]
            else:
                del parent['conn'][missing]
        return data

    monkeypatch.setattr(eg, '_graphql', broken)
    with pytest.raises(ApiError) as error:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert error.value.code == 'ENG_GH_ANSWER' and not world.calls('pr', 'merge')


@pytest.mark.parametrize('case', ['head', 'thread'])
async def test_incomplete_feedback_never_dispatches(world, running_app, monkeypatch, case):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title, tick

    h, repo, it, fake = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    world.pr(comments=[dict(id='old', author=None, createdAt='2001-01-01T00:00:00Z', body='obsolete')])
    q.update_repo(h.ctx, repo['id'], {'mode': 'maintenance'})
    graphql = eg._graphql

    async def partial(query, **kw):
        data = await graphql(query, **kw)
        if case == 'head' and query == eg.PR_QUERY:
            data['repository']['pullRequest']['commits']['nodes'] = None
        if case == 'thread' and query == eg.THREADS_QUERY:
            data['repository']['pullRequest']['conn']['nodes'] = [dict(id='t', isResolved=False, isOutdated=False,
                path='fix.py', line=None, comments=dict(totalCount=1, nodes=None))]
        return data

    monkeypatch.setattr(eg, '_graphql', partial)
    await tick(h)
    row = await by_title(h, 'Widget')
    assert row['reason_code'] == 'pr_read_failed' and not row['feedback'] and len(fake.launches) == 1


async def test_partial_replay_preserves_feedback(world, running_app, monkeypatch):
    from backend.app import engineering_queue as q
    from test_engineering import act, by_title, tick

    h, repo, it, fake = await verified_task(world, running_app, monkeypatch)
    await act(h, it, 'publish')
    world.pr(checks=[_run('ok')] * 100 + [_run('failed', 'FAILURE'), _run('x' * 4000, 'FAILURE')])
    assert (await act(h, it, 'refresh'))['feedback_oversized'] == 1
    q.update_repo(h.ctx, repo['id'], {'mode': 'maintenance'})

    async def lost(*args):
        raise TimeoutError

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('force'), 'launch', lost)
        await tick(h)
    running = await by_title(h, 'Widget')
    assert running['status'] == 'running' and not running['mission_id'] and running['missions'][-1]['events']
    graphql = eg._graphql

    async def partial(query, **kw):
        if query == eg.CHECKS_QUERY and kw.get('after'):
            return {'repository': {'object': {'statusCheckRollup': None}}}
        return await graphql(query, **kw)

    with monkeypatch.context() as mp:
        mp.setattr(eg, '_graphql', partial)
        row = await act(h, it, 'refresh')
    assert row['reason_code'] == 'revision_read_failed' and row['feedback_oversized'] == 1
    assert row['attempt'] == 1 and len(row['missions']) == 1
    from test_engineering import db_item
    assert db_item(h, it['id']).revised_head == 'reselect'
    await act(h, it, 'refresh')
    await act(h, it, 'queue')
    await tick(h)
    assert len(fake.launches) == 2 and fake.launches[-1]['feedback'] == 'Check failed failure'


async def test_check_pr_pages_through_every_check_thread_and_review(world, monkeypatch):
    monkeypatch.setattr(eg, "GQL_PAGE", 2)
    await eg.publish(world.repo, world.item())
    world.update(lambda st: st['calls'].clear())
    unresolved = {"isResolved": False, "isOutdated": False, "path": "late.py", "line": 9,
                  'comments': {'totalCount': 52, 'nodes': [{'author': None, 'body': 'last page thread'} for _ in range(50)]}}
    done = {"isResolved": True, "isOutdated": False, "path": "x", "line": 1, "comments": {"totalCount": 0, "nodes": []}}
    world.pr(checks=[_run(f"ok{i}") for i in range(5)] + [_run("late", "FAILURE")], threads=[done] * 4 + [unresolved],
             latestReviews=[_review("COMMENTED", world.commit, f"r{i}") for i in range(4)]
             + [_review("CHANGES_REQUESTED", world.commit, "last", "late review")])

    st = await eg.check_pr(world.repo, world.item())

    assert st["ci"] == "failed"
    for text in ("Check late failure", "last page thread", "(+2 more replies on GitHub)", "late review"):
        assert text in st["feedback"]
    assert len([c for c in world.calls("api", "-i", "graphql") if any("query EngineeringChecks" in a for a in c)]) == 3


@pytest.mark.parametrize("checks,rollup,ci", [
    ([_run("a"), _status("b")], None, "passed"),
    ([_run("a", "SOMETHING_NEW")], None, "unknown"),
    ([_run("a", None, "NEW_STATUS")], None, "unknown"),
    ([_status("b", "MAYBE")], None, "unknown"),
    ([{"__typename": "SomethingElse"}], None, "unknown"),
    ([_run("a"), _run("b", "NEUTRAL"), _run("c", "SKIPPED")], "FAILURE", "failed"),
    ([_run("a")], "WEIRD", "unknown"),
    ([_run("a", "STALE")], None, "failed"),
])
async def test_unknown_check_states_are_never_green(world, checks, rollup, ci):
    await eg.publish(world.repo, world.item())
    world.pr(checks=checks, rollup=rollup)
    assert (await eg.check_pr(world.repo, world.item()))["ci"] == ci


async def test_checks_of_another_commit_do_not_count(world):
    await eg.publish(world.repo, world.item())
    world.pr(checks=[_run("a")], checks_for=world.base)
    assert (await eg.check_pr(world.repo, world.item()))["ci"] == "unknown"


async def test_approval_must_be_of_the_current_head(world):
    await eg.publish(world.repo, world.item())
    world.pr(reviewDecision="APPROVED", latestReviews=[_review("APPROVED", world.base)])  # stale aggregate
    assert (await eg.check_pr(world.repo, world.item()))["approved"] is False
    world.pr(latestReviews=[_review("APPROVED", world.commit)], reviewDecision="REVIEW_REQUIRED")
    assert (await eg.check_pr(world.repo, world.item()))["approved"] is False
    world.pr(reviewDecision=None)
    assert (await eg.check_pr(world.repo, world.item()))["approved"] is True


async def test_check_pr_without_a_pr_says_so(world):
    with pytest.raises(ApiError) as e:
        await eg.check_pr(world.repo, world.item())
    assert e.value.code == "ENG_GH_NO_PR"


# ---------------------------------------------------------------------- ready / merge

def _green(world: World) -> None:
    world.pr(checks=[_run("tests"), _status("lint")])


async def test_ready_marks_the_verified_draft_ready_once_and_reconciles_a_lost_answer(world):
    out = await eg.publish(world.repo, world.item())
    world.update(lambda st: st.update(lose_ready=True))
    expect = {"pr_number": out["pr_number"], "pr_url": out["pr_url"], "pr_base": "main", "pr_state": "open",
              'head_sha': world.commit, 'verified': True}
    observed = await eg.ready(world.repo, world.item(published_sha=world.commit))
    assert expect.items() <= observed.items()
    assert world.read()["prs"][0]["isDraft"] is False
    assert await eg.ready(world.repo, world.item(published_sha=world.commit)) == observed
    assert len(world.calls("pr", "ready")) == 1

    with pytest.raises(ApiError) as e:
        await eg.ready(world.repo, world.item(commit=world.revise("unverified\n")))
    assert e.value.code == "ENG_GH_HEAD"


async def test_merge_requires_verified_head_passing_ci_and_no_feedback(world):
    await eg.publish(world.repo, world.item())
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_CI"
    _green(world)
    world.pr(latestReviews=[_review("CHANGES_REQUESTED", world.commit, body="no")])
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_FEEDBACK"
    world.pr(latestReviews=[])
    git(world.path, "push", "-q", "-f", "origin", f"{world.base}:refs/heads/waw/it-1")  # someone moved the branch
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_HEAD" and world.calls("pr", "merge") == []


async def test_automatic_merge_requires_an_approval_of_the_verified_head(world):
    await eg.publish(world.repo, world.item())
    _green(world)
    auto = {**world.repo, "mode": "automatic"}
    world.pr(reviewDecision="APPROVED", latestReviews=[_review("APPROVED", world.base)])
    with pytest.raises(ApiError) as e:
        await eg.merge(auto, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_APPROVAL" and world.calls("pr", "merge") == []

    world.pr(latestReviews=[_review("APPROVED", world.commit)])
    assert (await eg.merge(auto, world.item(published_sha=world.commit)))['verified']
    assert world.read()["prs"][0]["state"] == "MERGED"


async def test_merge_readies_and_merges_once_under_protections(world):
    await eg.publish(world.repo, world.item())
    _green(world)
    world.update(lambda s: s.update(merge_block="the base branch policy prohibits the merge",
                                    repo={"allow_squash_merge": False, "allow_merge_commit": True}))
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert "policy prohibits" in e.value.message and all("--admin" not in c for c in world.calls("pr", "merge"))

    world.update(lambda s: s.update(merge_block=None, lose_merge=True))
    assert (await eg.merge(world.repo, world.item(published_sha=world.commit)))['verified']  # reconciled, not replayed
    st = world.read()
    assert st["prs"][0]["state"] == "MERGED" and st["merged_with"] == [[st["prs"][0]["number"], ["--merge"]]]
    merges = world.calls("pr", "merge")
    assert len(merges) == 2 and merges[-1][merges[-1].index("--match-head-commit") + 1] == world.commit

    assert (await eg.merge(world.repo, world.item(published_sha=world.commit)))['verified']
    assert len(world.calls("pr", "merge")) == 2


async def test_open_without_merge_queue_confirmation_is_uncertain(world):
    await eg.publish(world.repo, world.item())
    _green(world)
    world.update(lambda s: s.update(pending_merge=True))
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == 'GH_UNCERTAIN'


async def test_a_queued_merge_is_not_done_until_merged_at_the_head(world):
    await eg.publish(world.repo, world.item())
    _green(world)
    world.update(lambda s: s.update(queue_merges=True))
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_MERGE_QUEUED"
    with pytest.raises(ApiError) as e:  # still queued: not sent again
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_MERGE_QUEUED" and len(world.calls("pr", "merge")) == 1

    world.pr(state="MERGED", headRefOid=world.commit, mergeQueueEntry=None)
    assert (await eg.merge(world.repo, world.item(published_sha=world.commit)))['verified']
    world.pr(headRefOid=world.base)
    with pytest.raises(ApiError) as e:
        await eg.merge(world.repo, world.item(published_sha=world.commit))
    assert e.value.code == "ENG_GH_HEAD"
