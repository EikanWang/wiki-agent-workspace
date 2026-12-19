"""Engineering queue: repositories, backlog sync, tasks, scheduling, automation, GitHub actions and restarts, with
fake Agent Force / GitHub adapters (never the real ones)."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

from backend.app import engineering_queue as q
from backend.app.errors import ApiError
from backend.app.models import EngineeringItem, EngineeringRepo, LoginSession
from conftest import make_workspace

OWNER = "Owner"


class Fake:
    """Both adapters, recording every call; scripted per test."""

    def __init__(self):
        self.teams = [{"project_id": "p1", "team_id": "t1", "name": "Builders", "description": "writes code"}]
        self.issues: list[dict] = []
        self.launches: list[dict] = []
        self.launch_error: str | None = None
        self.missions: dict[str, dict] = {}
        self.published: list[dict] = []
        self.publish_error: str | None = None
        self.prs: dict[str, dict] = {}  # item id → check_pr answer
        self.merged: list[dict] = []
        self.on_check = None
        self.on_launch = None
        self.next_pr = 100
        self.eligible: dict[int, object] = {}  # issue number → False or an exception (default: eligible)
        self.eligibility: list[int] = []
        self.readied: list[dict] = []
        self.lookups: list[str | None] = []  # the Studio store of each lookup_attempt

    def modules(self):
        force = types.ModuleType("backend.app.engineering_force")
        gh = types.ModuleType("backend.app.engineering_github")

        async def teams(app):
            return self.teams

        async def launch(app, repo, item):
            if self.on_launch:
                self.on_launch(app, repo, item)
            self.launches.append(item)
            if self.launch_error:
                raise RuntimeError(self.launch_error)
            mid = f"m-{item['run_key']}"
            self.missions.setdefault(mid, {"status": "running", "detail": "working"})
            return mid

        async def inspect_mission(app, repo, item):
            return self.missions[item["mission_id"]]

        async def sync_issues(repo):
            return [dict(i) for i in self.issues]

        async def fetch_base(repo):
            return "b45e"

        async def issue_closed(repo, number):
            return True

        async def publication(repo, item):
            if item['pr_number']:
                return {**await check_pr(repo, item), 'pr_number': item['pr_number'], 'pr_url': item['pr_url'],
                        'remote_head': item['published_sha'], 'complete': False}
            return {'remote_head': None, 'absent': True}

        async def lookup(app, rid, iid, attempt, *, store=None):
            self.lookups.append(store)
            mid = f'm-{iid}:{attempt}'
            return {'receipt': mid in self.missions, 'mission_id': mid if mid in self.missions else '', 'project_id': 'p1'}

        force.lookup_attempt = lookup
        gh.fingerprint = lambda r, i: 'snapshot'

        gh.fetch_base, gh.issue_closed, gh.publication = fetch_base, issue_closed, publication

        async def publish(repo, item):
            self.published.append(item)
            if self.publish_error:
                repo['_guard']('push')
                raise RuntimeError(self.publish_error)
            observed = dict(pr_state='draft', head_sha=item['commit'], pr_base=repo['base'], complete=True, published_sha=item['commit'])
            if item["pr_number"]:
                return {**observed, "pr_number": item["pr_number"], "pr_url": item["pr_url"]}
            self.next_pr += 1
            return {**observed, "pr_number": self.next_pr, "pr_url": f"https://github.com/acme/app/pull/{self.next_pr}"}

        async def check_pr(repo, item):
            if self.on_check:
                self.on_check(repo, item)
            return {"pr_base": repo["base"], 'verified': True, **self.prs.get(item["id"], {"pr_state": "open", "ci": "pending", "feedback": "",
                                               "head_sha": item["published_sha"], "approved": False})}

        async def merge(repo, item):
            self.merged.append(item)
            return dict(pr_state='merged', pr_number=item['pr_number'], head_sha=item['commit'], pr_base=repo['base'], verified=True)

        async def eligible(repo, item):
            self.eligibility.append(item["number"])
            v = self.eligible.get(item["number"], True)
            if isinstance(v, Exception):
                raise v
            return v

        async def ready(repo, item):
            self.readied.append(item)
            return {**await check_pr(repo, item), 'pr_state': 'open', 'pr_url': item['pr_url'], 'pr_number': item['pr_number']}

        force.teams, force.launch, force.inspect_mission = teams, launch, inspect_mission
        gh.sync_issues, gh.publish, gh.check_pr, gh.merge = sync_issues, publish, check_pr, merge
        gh.eligible, gh.ready = eligible, ready
        return force, gh

    def finish(self, item, status="verified", **kw):
        self.missions[item["mission_id"]] = {"status": status, "detail": kw.pop("detail", status), "commit": "c0ffee1",
                                             "branch": kw.pop("branch", f"eng/{item['id'][:8]}"), "base_sha": "b45e",
                                             "evidence": "tests pass", **kw}


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    force, gh = f.modules()
    monkeypatch.setitem(sys.modules, "backend.app.engineering_force", force)
    monkeypatch.setitem(sys.modules, "backend.app.engineering_github", gh)
    monkeypatch.setattr(q, "TICK", 3600.0)  # passes run when the test says (q.tick)
    monkeypatch.setattr(q, "INSPECT_SECONDS", 3600.0)
    return f


def as_owner(h):
    h.ctx.extra["gh_owner"] = lambda: OWNER
    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = f"github:{OWNER}"


async def start(running_app, tmp_path, settings=None):
    h = await running_app(settings)
    as_owner(h)
    return h


async def add_repo(h, tmp_path, slug="acme/app", **settings):
    path = tmp_path / slug.replace("/", "-")
    if not path.exists():
        make_workspace(path)
    r = await h.api.post("/api/v1/engineering/repos", json={"slug": slug, "path": str(path), "base": "main"})
    assert r.status_code == 200, r.text
    repo = r.json()
    body = {"project_id": "p1", "team_id": "t1", **settings}
    r = await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def items(h, repo_id=None) -> dict[str, dict]:
    r = await h.api.get("/api/v1/engineering")
    assert r.status_code == 200, r.text
    return {i["id"]: i for i in r.json()["items"] if repo_id is None or i["repo_id"] == repo_id}


async def by_title(h, title) -> dict:
    return next(i for i in (await items(h)).values() if i["title"] == title)


async def act(h, item, action, body=None, status=200):
    if action in ('queue', 'abandon') and body is None:
        body = {'observation': (await items(h))[item['id']]['observation']}
    r = await h.api.post(f"/api/v1/engineering/items/{item['id']}/{action}", json=body or {})
    assert r.status_code == status, r.text
    return r.json()


async def task(h, repo, title, body="", status=200):
    r = await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/tasks", json={"title": title, "body": body})
    assert r.status_code == status, r.text
    return r.json()


async def tick(h):
    await q.tick(h.app)


def db_item(h, iid) -> EngineeringItem:
    with h.ctx.db.read() as s:
        it = s.get(EngineeringItem, iid)
        s.expunge(it)
        return it


def set_item(h, iid, **fields):
    with h.ctx.db.write() as s:
        it = s.get(EngineeringItem, iid)
        for k, v in fields.items():
            setattr(it, k, v)


# ---------------------------------------------------------------------- access, repositories


async def test_owner_only_and_overview(running_app, tmp_path, fake):
    h = await running_app()
    h.ctx.extra["gh_owner"] = lambda: OWNER
    assert (await h.api.get("/api/v1/engineering")).status_code == 403
    assert (await h.api.post("/api/v1/engineering/repos", json={"slug": "a/b", "path": "/", "base": "main"})).status_code == 403
    as_owner(h)
    fake.teams[0].update(project_name='Fixes', provider='', rehearsal=True)
    fake.teams.append(dict(fake.teams[0], team_id='live', provider='codex', rehearsal=False))
    fake.teams.append(dict(fake.teams[1], store='other'))
    body = (await h.api.get("/api/v1/engineering")).json()
    # a team the adapter gives no workspace is of the configured one
    teams = [dict(fake.teams[0], store='default'), dict(fake.teams[1], store='default'), fake.teams[2]]
    assert body == {"repos": [], "items": [], "teams": teams, 'recovery_failed': False, 'default_store': 'default',
                    'stores': [{'name': 'default', 'ready': False}]}


async def test_missing_adapters_are_reported(running_app, tmp_path, monkeypatch):
    for name in ("force", "github"):
        monkeypatch.setitem(sys.modules, f"backend.app.engineering_{name}", None)  # importing it fails
    monkeypatch.setattr(q, "TICK", 3600.0)
    h = await start(running_app, tmp_path)
    body = (await h.api.get("/api/v1/engineering")).json()
    assert body["teams"] == [] and "Agent Force" in body["errors"][0]
    repo = await add_repo(h, tmp_path)
    r = await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    assert r.status_code == 502 and "adapter" in r.json()["error"]["message"]
    t = await task(h, repo, "Do it")
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "held" and "adapter" in it["detail"] and it["attempt"] == 0


async def test_repositories_and_settings(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    a = await add_repo(h, tmp_path, "acme/app")
    b = await add_repo(h, tmp_path, "acme/lib")
    assert a["mode"] == "assisted" and not a["paused"] and a["concurrency"] == 1 and a["max_attempts"] == 3
    assert a["labels"] == [] and a["auto_sync"] is False and a["error"] == "" and a["team_id"] == "t1"
    path = tmp_path / "acme-app"
    dup = await h.api.post("/api/v1/engineering/repos", json={"slug": "ACME/app", "path": str(path), "base": "main"})
    assert dup.status_code == 409
    for bad in ({"slug": "nope", "path": str(path), "base": "main"}, {"slug": "x/y", "path": "rel", "base": "main"},
                {"slug": "x/y", "path": str(tmp_path), "base": "main"}, {"slug": "x/y", "path": str(path), "base": "a..b"}):
        assert (await h.api.post("/api/v1/engineering/repos", json=bad)).status_code == 400, bad
    url = f"/api/v1/engineering/repos/{a['id']}"
    r = (await h.api.post(url, json={"mode": "automatic", "labels": ["bug", "bug", "good first"], "concurrency": 3})).json()
    assert r["mode"] == "automatic" and r["labels"] == ["bug", "good first"] and r["concurrency"] == 3 and r["max_attempts"] == 3
    for bad in ({"mode": "wild"}, {"concurrency": 0}, {"max_attempts": True}, {"paused": "yes"}, {"slug": "o/p"}):
        assert (await h.api.post(url, json=bad)).status_code == 400, bad
    body = (await h.api.get("/api/v1/engineering")).json()
    assert [x["slug"] for x in body["repos"]] == ["acme/app", "acme/lib"]
    assert (await h.api.delete(f"/api/v1/engineering/repos/{b['id']}")).status_code == 200
    assert [x["slug"] for x in (await h.api.get("/api/v1/engineering")).json()["repos"]] == ["acme/app"]


async def test_create_team_passes_the_live_model_and_its_reasoning_level(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    made = []

    async def provision(app, project, live, name, *, store=None):
        made.append((store, project, live, name))
        return {"project_id": project, "team_id": f"t{len(made) + 1}", "name": name, "description": ""}

    monkeypatch.setattr(sys.modules["backend.app.engineering_force"], "provision", provision, raising=False)
    url = "/api/v1/engineering/teams"
    for body in ({"store": "other", "project_id": "p1", "provider": "opencode", "model": "fake/alpha", "variant": " high "},
                 {"project_id": "p1", "provider": "opencode", "variant": ""},  # the default level
                 {"project_id": "p1", "name": "Practice", "variant": "high"}):  # a rehearsal: no model, no level
        r = await h.api.post(url, json=body)
        assert r.status_code == 200, r.text
    assert made == [("other", "p1", {"provider": "opencode", "model": "fake/alpha", "variant": "high"}, "Engineering issues"),
                    (None, "p1", {"provider": "opencode", "model": ""}, "Engineering issues"),
                    (None, "p1", None, "Practice")]
    r = await h.api.post(url, json={"project_id": "p1", "provider": "opencode", "variant": 3})
    assert r.status_code == 400 and r.json()["error"]["location"] == "variant" and len(made) == 3


async def test_create_team_passes_the_time_limit_of_each_live_call(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    made = []

    async def provision(app, project, live, name, *, store=None):
        made.append(live)
        return {"project_id": project, "team_id": f"t{len(made)}", "name": name, "description": ""}

    monkeypatch.setattr(sys.modules["backend.app.engineering_force"], "provision", provision, raising=False)
    url = "/api/v1/engineering/teams"
    for body in ({"project_id": "p1", "provider": "opencode", "model": "fake/alpha", "timeoutSeconds": 600},
                 {"project_id": "p1", "provider": "opencode", "timeoutSeconds": 10},
                 {"project_id": "p1", "provider": "opencode", "timeoutSeconds": 3500},
                 {"project_id": "p1", "provider": "opencode"},  # none: the team's default
                 {"project_id": "p1", "timeoutSeconds": 600}):  # a rehearsal makes no call
        r = await h.api.post(url, json=body)
        assert r.status_code == 200, r.text
    assert made == [{"provider": "opencode", "model": "fake/alpha", "timeoutSeconds": 600},
                    {"provider": "opencode", "model": "", "timeoutSeconds": 10},
                    {"provider": "opencode", "model": "", "timeoutSeconds": 3500},
                    {"provider": "opencode", "model": ""}, None]
    for bad in (9, 3501, 600.5, "600", True, [600]):
        r = await h.api.post(url, json={"project_id": "p1", "provider": "opencode", "timeoutSeconds": bad})
        assert r.status_code == 400, (bad, r.text)
        assert r.json()["error"]["location"] == "timeoutSeconds", bad
    assert len(made) == 5


# ---------------------------------------------------------------------- backlog sync


async def test_full_sync_and_reconcile(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    fake.issues = [
        {"number": 1, "title": "Crash", "body": "boom", "labels": ["bug", "P1"], "url": "u1"},
        {"number": 2, "title": "Docs", "body": "Depends on #1 and #3", "labels": ["docs", "low-priority"], "url": "u2"},
        {"number": 3, "title": "Refactor", "body": "blocked by #2", "labels": [], "url": "u3"},
        {"number": 4, "title": "Gone soon", "body": "", "labels": [], "url": "u4"},
    ]
    r = await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    assert r.status_code == 200 and r.json()["added"] == 4
    its = {i["number"]: i for i in (await items(h)).values()}
    assert {n: i["priority"] for n, i in its.items()} == {1: "high", 2: "low", 3: "medium", 4: "medium"}
    assert all(i["status"] == "backlog" and i["source"] == "github" for i in its.values())
    assert its[2]["depends_on"] == [its[1]["id"], its[3]["id"]]
    assert its[3]["depends_on"] == []  # #3 → #2 would close a cycle
    # your edit sticks across syncs; a closed issue closes its idle item, one with work only gets a note
    await act(h, its[1], "edit", {"priority": "low"})
    set_item(h, its[3]["id"], status="review", branch="eng/3", pr_number=9, pr_state="open")
    fake.issues = [{"number": 1, "title": "Crash!", "body": "boom", "labels": ["bug", "P1"], "url": "u1"},
                   {"number": 2, "title": "Docs", "body": "", "labels": [], "url": "u2"}]
    r = (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")).json()
    assert r["closed"] == 1 and r["added"] == 0
    its = {i["number"]: i for i in (await items(h)).values()}
    assert its[1]["title"] == "Crash!" and its[1]["priority"] == "low"
    assert its[2]["depends_on"] == [] and its[2]["priority"] == "medium"
    assert its[4]["status"] == "closed" and its[3]["status"] == "review" and "closed on GitHub" in its[3]["detail"]
    assert 'reopen the issue on GitHub and sync' in str(await act(h, its[4], 'queue', status=409))
    fake.issues.append({"number": 4, "title": "Gone soon", "body": "", "labels": [], "url": "u4"})
    assert (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")).json()["reopened"] == 1
    assert {i["number"]: i for i in (await items(h)).values()}[4]["status"] == "backlog"
    fake.issues = "oops"
    r = await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    assert r.status_code == 502
    assert (await h.api.get("/api/v1/engineering")).json()["repos"][0]["error"].startswith("Sync failed")


async def test_periodic_sync_is_opt_in(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    fake.issues = [{"number": 5, "title": "Five", "body": "", "labels": [], "url": ""}]
    await tick(h)
    assert await items(h) == {}
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"auto_sync": True})
    await tick(h)
    assert [i["number"] for i in (await items(h)).values()] == [5]
    fake.issues.append({"number": 6, "title": "Six", "body": "", "labels": [], "url": ""})
    await tick(h)  # synced moments ago: not again yet
    assert len(await items(h)) == 1


# ---------------------------------------------------------------------- tasks, dispatch, scheduling


async def test_task_launch_persists_attempt_identity_first(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    t = await task(h, repo, "", "Add a --verbose flag to the CLI\n\nPrint every step.")
    assert t["title"] == "Add a --verbose flag to the CLI" and t["status"] == "queued" and t["number"] is None
    await task(h, repo, "", "   ", status=400)
    seen = {}

    def check(app, r, item):
        row = db_item(h, item["id"])
        seen.update(status=row.status, attempt=row.attempt, run_key=row.run_key, missions=json.loads(row.missions))
    fake.on_launch = check
    await tick(h)
    assert seen["status"] == "running" and seen["attempt"] == 1 and seen["run_key"] == f"{t['id']}:1"
    assert seen["missions"][0]["status"] == "launching" and seen["missions"][0]["run_key"] == seen["run_key"]
    it = (await items(h))[t["id"]]
    assert it["mission_id"] == f"m-{t['id']}:1" and it["missions"][0]["mission_id"] == it["mission_id"]
    assert fake.launches[0]["body"].startswith("Add a --verbose") and fake.launches[0]["run_key"] == f"{t['id']}:1"
    fake.finish(it)
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "verified" and it["commit"] == "c0ffee1" and it["evidence"] == "tests pass"
    assert it["missions"][0]["status"] == "verified" and fake.published == []  # assisted: you publish


async def test_inflight_launch_overview(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Launching')
    started, resume = asyncio.Event(), asyncio.Event()

    async def launch(*args):
        started.set()
        await resume.wait()
        raise TimeoutError

    monkeypatch.setattr(q.adapter('force'), 'launch', launch)
    job = asyncio.create_task(tick(h))
    try:
        await asyncio.wait_for(started.wait(), 10)
        row = await by_title(h, 'Launching')
        assert row['launching'] and row['run_key'] and not row['mission_id']
        await act(h, it, 'release-launch', status=409)
    finally:
        resume.set()
        await job
    assert not (await by_title(h, 'Launching'))['launching']


async def test_priority_before_batch(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic', concurrency=1)
    fake.issues = [dict(number=n, title=str(n), labels=['high' if n == 17 else 'low']) for n in range(1, 18)]
    await q.sync_repo(h.app, repo['id'])
    await tick(h)
    assert [i['number'] for i in fake.launches] == [17]


async def test_busy_owner_refresh_defers_finished_check(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    it = await review(h, repo)
    set_item(h, it['id'], status='verified', checked_at=None)
    started, resume = asyncio.Event(), asyncio.Event()

    async def check(*args):
        started.set()
        await resume.wait()
        return dict(head_sha='a', pr_base='main', pr_state='open')

    monkeypatch.setattr(q.adapter('github'), 'check_pr', check)
    job = asyncio.create_task(act(h, it, 'refresh'))
    try:
        await asyncio.wait_for(started.wait(), 10)
        await tick(h)
        assert (await by_title(h, 'Review'))['status'] == 'verified'
    finally:
        resume.set()
        assert (await job)['status'] == 'verified'


async def test_bulk_dispatch_priority_labels_and_concurrency(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, concurrency=2, labels=["area"])
    fake.issues = [{"number": n, "title": f"I{n}", "body": "", "labels": lab, "url": ""} for n, lab in
                   ((1, []), (2, ["low"]), (3, ["urgent"]), (4, ["area"]), (5, []))]
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    its = {i["number"]: i for i in (await items(h)).values()}
    r = (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json={"ids": [its[n]["id"] for n in (1, 2, 3, 4)]})).json()
    assert len(r["queued"]) == 4 and r["skipped"] == []
    await tick(h)
    assert [x["number"] for x in fake.launches] == [3, 4]  # high first, then the label you asked for
    await tick(h)
    assert len(fake.launches) == 2  # two at a time
    fake.finish(fake.launches[0] | {"mission_id": f"m-{fake.launches[0]['run_key']}"}, status="failed")
    await tick(h)
    assert [x["number"] for x in fake.launches] == [3, 4, 1]
    # everything left in the backlog at once
    r = (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json={})).json()
    assert r["queued"] == [its[5]["id"]]
    assert (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json={"ids": ["nope"]})).status_code == 400


async def test_paused_and_teamless_repos_do_not_launch(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, paused=True)
    await task(h, repo, "Wait")
    await tick(h)
    assert fake.launches == []
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"paused": False, "team_id": ""})
    await tick(h)
    body = (await h.api.get("/api/v1/engineering")).json()
    assert fake.launches == [] and "team" in body["repos"][0]["error"]
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"team_id": "t1"})
    await tick(h)
    assert len(fake.launches) == 1


async def test_dependencies_and_conflicts_hold_until_landing(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, concurrency=4)
    a = await task(h, repo, "A")
    b = await task(h, repo, "B")
    c = await task(h, repo, "C")
    d = await task(h, repo, "D")
    await act(h, b, "edit", {"depends_on": [a["id"]]})
    await act(h, a, "edit", {"depends_on": [b["id"]]}, status=409)  # a cycle
    await act(h, a, "edit", {"depends_on": [a["id"]]}, status=400)
    await act(h, a, "edit", {"conflicts": ["Parser"]})
    await act(h, c, "edit", {"conflicts": ["parser", "lexer"]})
    await act(h, d, "edit", {"priority": "urgent"}, status=400)
    await tick(h)
    assert {x["title"] for x in fake.launches} == {"A", "D"}
    its = await items(h)
    assert "Waiting for" in its[b["id"]]["detail"] and "parser" in its[c["id"]]["detail"]
    fake.finish(its[a["id"]])
    await tick(h)
    await act(h, its[a["id"]], "publish")
    its = await items(h)
    assert its[a["id"]]["status"] == "review" and its[a["id"]]["pr_number"] == 101
    await tick(h)
    assert {x["title"] for x in fake.launches} == {"A", "D"}  # in review: not landed, B and C still wait
    fake.prs[a["id"]] = {"pr_state": "merged", "ci": "passed", "feedback": "", "head_sha": "c0ffee1", "approved": True}
    await act(h, its[a["id"]], "refresh")
    assert (await items(h))[a["id"]]["status"] == "merged"
    await tick(h)
    assert {x["title"] for x in fake.launches} == {"A", "B", "C", "D"}


async def test_abandoned_pull_request_releases_conflicts(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, concurrency=2)
    a = await task(h, repo, "A")
    await act(h, a, "edit", {"conflicts": ["db"]})
    await tick(h)
    c = await task(h, repo, "C")
    await act(h, c, "edit", {"conflicts": ["db"]})
    fake.finish((await items(h))[a["id"]])
    await tick(h)
    await act(h, (await items(h))[a["id"]], "publish")
    await act(h, (await items(h))[a["id"]], "hold")
    await tick(h)
    assert [x["title"] for x in fake.launches] == ["A"]  # held with an open pull request: still holds "db"
    fake.prs[a["id"]] = {"pr_state": "closed", "ci": "unknown", "feedback": "", "head_sha": "h1", "approved": False}
    it = await act(h, (await items(h))[a["id"]], "refresh")
    assert it["status"] == "held" and "closed without merging" in it["detail"]
    await tick(h)
    assert [x["title"] for x in fake.launches] == ["A"]
    await act(h, it, "queue", status=409)
    it = await act(h, it, "abandon")
    await tick(h)
    assert [x["title"] for x in fake.launches] == ["A", "C"]
    it = await act(h, it, "queue")
    assert it["status"] == "queued" and it["pr_number"] is None and it["branch"] == "" and len(it["missions"]) == 1


# ---------------------------------------------------------------------- retry bounds and revisions


async def test_attempt_budget_bounds_retries_and_revisions(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="maintenance", max_attempts=2)
    t = await task(h, repo, "Flaky")
    fake.launch_error = "no capacity"
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "failed" and "no capacity" in it["detail"] and it["attempt"] == 1
    await tick(h)  # automatic retry: attempt 2
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "failed" and it["attempt"] == 2 and len(fake.launches) == 2
    assert [m["run_key"] for m in it["missions"]] == [f"{t['id']}:1", f"{t['id']}:2"]
    r = await h.api.post(f"/api/v1/engineering/items/{t['id']}/retry", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ATTEMPTS_EXHAUSTED"
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"max_attempts": 4, "mode": "assisted"})
    fake.launch_error = None
    await act(h, it, "retry")
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["attempt"] == 3
    fake.finish(it)
    await tick(h)
    await act(h, it, "publish")
    it = await act(h, it, "revise", {"feedback": "Rename the flag"})
    assert it["status"] == "queued" and it['revision_instructions'] == 'Rename the flag' and not it['feedback']
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["attempt"] == 4 and it["missions"][-1]["kind"] == "revision" and fake.launches[-1]["feedback"] == "Rename the flag"
    fake.finish(it)
    await tick(h)
    it = (await items(h))[t["id"]]
    await act(h, it, "revise", {"feedback": "again"}, status=409)  # the budget spans revisions too


async def test_automatic_flow_dedups_feedback_and_merges(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="automatic", labels=["ready"], max_attempts=5)
    fake.issues = [{"number": 7, "title": "Seven", "body": "", "labels": ["ready"], "url": ""},
                   {"number": 8, "title": "Eight", "body": "", "labels": [], "url": ""}]
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    await tick(h)
    assert [x["number"] for x in fake.launches] == [7]  # only labelled issues are queued automatically
    it = await by_title(h, "Seven")
    fake.finish(it)
    await tick(h)  # verified → published
    it = await by_title(h, "Seven")
    assert it["status"] == "review" and len(fake.published) == 1 and it["published_sha"] == "c0ffee1"
    assert fake.eligibility == [7]  # GitHub confirmed the issue before its fresh run
    ci = "CI failed: test_parse (https://ci.example/run/111) at 3f2a9bc1"
    fake.prs[it["id"]] = {"pr_state": "open", "ci": "failed", "feedback": ci, "feedback_events": [{"id": "review", "head": "c0ffee1", "text": ci}], "head_sha": "c0ffee1", "approved": False}
    await act(h, it, "refresh")
    await tick(h)
    it = await by_title(h, "Seven")
    assert it["status"] == "running" and it["attempt"] == 2 and it["missions"][-1]["kind"] == "revision"
    assert fake.launches[-1]["feedback"] == ci
    fake.finish(it, commit="d00d2")
    await tick(h)  # revision verified → the same pull request is updated
    it = await by_title(h, "Seven")
    assert it["published_sha"] == "d00d2" and fake.eligibility == [7, 7]
    assert it["status"] == "review" and it["pr_number"] == 101 and len(fake.published) == 2 and fake.published[-1]["pr_number"] == 101
    # A standing request on the old head does not authorize another revision.
    fake.prs[it["id"]] = {"pr_state": "open", "ci": "failed", "head_sha": "d00d2", "approved": False,
                          "feedback": ci, "feedback_events": [{"id": "review", "head": "c0ffee1", "text": ci}]}
    await act(h, it, "refresh")
    await tick(h)
    it = await by_title(h, "Seven")
    assert it["status"] == "review" and it["attempt"] == 2 and "No new feedback" in it["detail"]
    fake.prs[it["id"]] = {"pr_state": "open", "ci": "passed", "feedback": "", "head_sha": "d00d2", "approved": True}
    await act(h, it, "refresh")
    assert (await by_title(h, "Seven"))["published_sha"] == "d00d2"  # independent of the head GitHub reports
    await tick(h)
    it = await by_title(h, "Seven")
    assert it["status"] == "merged" and len(fake.merged) == 1 and len(it["missions"]) == 2


async def test_policy_downgrade_stops_automation(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="automatic")
    t = await task(h, repo, "Ship")
    await tick(h)
    fake.finish((await items(h))[t["id"]])
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"mode": "assisted"})
    await tick(h)
    assert fake.published == [] and (await items(h))[t["id"]]["status"] == "verified"
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"mode": "automatic"})
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "review"
    fake.prs[t["id"]] = {"pr_state": "open", "ci": "passed", "feedback": "", "head_sha": "c0ffee1", "approved": True}

    def downgrade(r, item):  # the owner switches to manual while the pull request is being checked
        with h.ctx.db.write() as s:
            s.get(EngineeringRepo, repo["id"]).mode = "manual"
    fake.on_check = downgrade
    await act(h, it, "refresh")
    fake.on_check = None
    await tick(h)
    assert fake.merged == [] and (await items(h))[t["id"]]["status"] == "review"
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={"mode": "automatic", "paused": True})
    await tick(h)
    assert fake.merged == []
    it = await act(h, it, "merge")  # you can always merge yourself
    assert it["status"] == "merged" and len(fake.merged) == 1


async def test_actions_and_status_rules(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="manual")
    t = await task(h, repo, "Thing")
    it = await act(h, t, "hold")
    assert it["status"] == "held" and it["held_from"] == "queued"
    await tick(h)
    assert fake.launches == []
    it = await act(h, it, "queue")
    assert it["status"] == "queued"
    await act(h, it, "publish", status=409)
    await act(h, it, "merge", status=409)
    await act(h, it, "revise", {"feedback": "x"}, status=409)
    await act(h, it, "fly", status=404)
    await tick(h)
    it = (await items(h))[t["id"]]
    await act(h, it, "hold", status=409)  # running
    it = await act(h, it, "refresh")  # inspects the mission
    assert it["status"] == "running"
    fake.finish(it)
    it = await act(h, it, "refresh")
    assert it["status"] == "verified"
    fake.publish_error = "network down"
    r = await h.api.post(f"/api/v1/engineering/items/{t['id']}/publish", json={})
    assert r.status_code == 502
    it = (await items(h))[t["id"]]
    assert it["status"] == "held" and it["intent"] == "publish" and "network down" in it["detail"]
    await act(h, it, "refresh")
    await act(h, it, "queue")
    fake.publish_error = None
    it = await act(h, it, "publish")
    assert it["status"] == "review"
    fake.prs[t["id"]] = {"pr_state": "draft", "ci": "pending", "feedback": "", "head_sha": "c0ffee1", "approved": False}
    it = await act(h, it, "refresh")
    await act(h, it, "merge", status=409)  # a draft
    await tick(h)
    assert fake.merged == [] and (await items(h))[t["id"]]["status"] == "review"  # manual: nothing on its own


# ---------------------------------------------------------------------- restarts


async def test_restart_resends_lost_launch_and_guards_remote_intents(running_app, tmp_path, settings, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="automatic", concurrency=3)
    lost = await task(h, repo, "Lost launch")
    pub = await task(h, repo, "Publishing")
    mer = await task(h, repo, "Merging")
    await act(h, pub, "hold")
    await act(h, mer, "hold")
    # as the server left them when it stopped
    set_item(h, lost["id"], status="running", attempt=1, run_key=f"{lost['id']}:1", mission_id="",
             missions=json.dumps([{"authority": "owner", "attempt": 1, "run_key": f"{lost['id']}:1", "mission_id": "", "status": "launching"}]))
    set_item(h, lost["id"], launch_input=json.dumps([{**repo, "base_sha": "b45e"}, await by_title(h, "Lost launch")]))
    set_item(h, pub["id"], status="verified", attempt=1, branch="eng/p", verified_base='main', commit='a', intent=json.dumps({"op": "publish", "key": "k"}))
    set_item(h, mer["id"], status="review", attempt=1, branch="eng/m", pr_number=5, pr_state="open", ci="passed",
             approved=True, verified_base='main', commit='h', published_sha='h', intent=json.dumps({"op": "merge", "key": "k"}))
    await h.stop()
    h = await start(running_app, tmp_path, settings)
    its = await items(h)
    assert its[pub["id"]]["status"] == "held" and its[pub["id"]]["held_from"] == "verified" and "restart" in its[pub["id"]]["detail"]
    assert its[mer["id"]]["merge_queued"] and its[mer["id"]]["ci"] == "unknown" and its[mer["id"]]["intent"] == "merge"
    fake.prs[mer["id"]] = {"pr_state": "merged", "ci": "passed", "feedback": "", "head_sha": "h", "approved": True}
    await tick(h)
    its = await items(h)
    assert [x["run_key"] for x in fake.launches] == [f"{lost['id']}:1"]  # same identity, not a new attempt
    assert its[lost["id"]]["attempt"] == 1 and its[lost["id"]]["mission_id"] == f"m-{lost['id']}:1"
    assert fake.published == [] and fake.merged == []  # interrupted remote actions are never repeated on their own
    assert its[mer['id']]['held_from'] == 'merged'
    assert (await act(h, mer, 'queue'))['status'] == 'merged'
    await act(h, pub, "refresh")
    it = await act(h, its[pub["id"]], "queue")  # you confirm: back to verified, then publish
    assert it["status"] == "verified"
    await act(h, it, "publish")
    assert len(fake.published) == 1


async def test_running_missions_survive_restart(running_app, tmp_path, settings, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    t = await task(h, repo, "Long")
    await tick(h)
    mid = (await items(h))[t["id"]]["mission_id"]
    await h.stop()
    h = await start(running_app, tmp_path, settings)
    fake.missions[mid] = {"status": "verified", "detail": "done", "commit": "abc", "branch": "eng/long", "base_sha": "b45e", "evidence": "e"}
    await tick(h)
    it = (await items(h))[t["id"]]
    assert it["status"] == "verified" and it["attempt"] == 1 and len(fake.launches) == 1 and it["branch"] == "eng/long"


def test_dependencies_and_priority():

    assert q.body_dependencies("Depends on #4, #5 and #6. Blocked by: #9") == [4, 5, 6, 9]
    assert q.label_priority(["P10"]) == "medium" and q.label_priority(["priority: high"]) == "high"


async def test_eligibility_is_confirmed_before_a_fresh_run(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, concurrency=3)
    fake.issues = [{"number": n, "title": f"I{n}", "body": "", "labels": [], "url": ""} for n in (1, 2, 3)]
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json={})
    await task(h, repo, "Mine")
    fake.eligible = {1: False, 2: RuntimeError("rate limited")}
    await tick(h)
    its = {i["title"]: i for i in (await items(h)).values()}
    assert sorted(x["title"] for x in fake.launches) == ["I3", "Mine"] and sorted(fake.eligibility) == [1, 2, 3]
    assert its['I1']['status'] == 'held' and 'reopen the issue on GitHub and sync' in its['I1']['detail'] and its['I1']['attempt'] == 0
    assert its["I2"]["status"] == "held" and "rate limited" in its["I2"]["detail"]
    fake.eligible = {}
    assert (await act(h, its["I2"], "queue"))["status"] == "queued"
    await tick(h)
    assert sorted(x["title"] for x in fake.launches) == ["I2", "I3", "Mine"]


async def test_ready_marks_a_draft_ready(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode="manual")
    t = await task(h, repo, "Draft it")
    await tick(h)
    fake.finish((await items(h))[t["id"]])
    it = await act(h, (await items(h))[t["id"]], "refresh")
    await act(h, it, "ready", status=409)  # verified: no pull request yet
    it = await act(h, it, "publish")
    assert it["pr_state"] == "draft"
    fake.prs[t["id"]] = {"pr_state": "draft", "ci": "pending", "feedback": "", "head_sha": "c0ffee1", "approved": False}
    it = await act(h, it, "refresh")
    it = await act(h, it, "ready")
    assert it["pr_state"] == "open" and it["pr_number"] == 101 and it["intent"] == "" and len(fake.readied) == 1


def test_cumulative_modes():
    allowed = set()
    for mode, extra in zip(q.MODES, [set(), {'refresh'}, {'publish', 'republish'}, {'queue', 'retry', 'revise'}, {'merge'}]):
        allowed.update(extra)
        assert q.CAPS[mode] == allowed


async def test_lost_launch_answer_and_unexpected_head(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    it = await task(h, repo, 'Lost answer')
    force = q.adapter('force')
    launch = force.launch

    async def lost(*args):
        await launch(*args)
        raise asyncio.TimeoutError

    monkeypatch.setattr(force, 'launch', lost)
    await tick(h)
    assert (await by_title(h, 'Lost answer'))['status'] == 'running'
    set_item(h, it['id'], body='changed after the launch')
    monkeypatch.setattr(force, 'launch', launch)
    await tick(h)
    assert len(fake.missions) == 1 and [i['attempt'] for i in fake.launches] == [1]
    fake.finish(await by_title(h, 'Lost answer'))
    await tick(h)
    fake.prs[it['id']] = {'pr_state': 'merged', 'head_sha': 'unexpected'}
    await tick(h)
    row = await by_title(h, 'Lost answer')
    assert row['status'] == 'held' and 'head' in row['detail'] and row['published_sha'] == 'c0ffee1'


async def test_triage_is_scoped_and_read_only(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Selected')
    other = await task(h, await add_repo(h, tmp_path, 'acme/other'), 'Other')
    url = f"/api/v1/engineering/repos/{repo['id']}/triage"
    suggestion = {'id': it['id'], 'priority': 'high'}

    async def suggest(app, r, rows):
        assert app is h.app and r['id'] == repo['id'] and rows == [it]
        return [suggestion]

    assert (await h.api.post(url, json={'ids': []})).json()['error']['code'] == 'TRIAGE_NO_ITEMS'
    monkeypatch.setattr(q.adapter('triage'), 'triage', suggest)
    assert (await h.api.post(url, json={'ids': [other['id']]})).status_code == 400
    assert (await h.api.post(url, json={'ids': [it['id']]})).json() == {'suggestions': [suggestion]}
    assert (await by_title(h, 'Selected')) == it


@pytest.mark.parametrize('tokens', [None, 100])
async def test_token_gate_and_usage(running_app, tmp_path, fake, monkeypatch, tokens):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, token_limit=100)
    url = f"/api/v1/engineering/repos/{repo['id']}"
    for invalid in (-1, True, 1.5, '100', 2**63):
        assert (await h.api.post(url, json={'token_limit': invalid})).status_code == 400
    it = await task(h, repo, 'Expensive')
    set_item(h, it['id'], missions=json.dumps([{'mission_id': mid, 'project_id': 'p1'} for mid in ('one', 'two')]), attempt=2)
    await task(h, repo, 'Other')
    calls = []

    async def measured(app, project, ids, *, store=None):
        calls.append((project, ids))
        return {'tokens': tokens if ids else 0, 'cost_usd': None, 'complete': False,
                'detail': {'tokensComplete': not ids or tokens is not None, 'reasons': ['opaque' if tokens is None else 'cost']}}

    monkeypatch.setattr(q.engineering_usage, 'usage', measured)
    assert (await h.api.get(url + '/usage')).json() == {'items': {it['id']: {
        'tokens': tokens, 'cost_usd': None, 'tokens_complete': tokens is not None, 'complete': False,
        'reasons': ['opaque' if tokens is None else 'cost']}}}
    await act(h, it, 'edit', {'priority': 'high'})
    await tick(h)
    assert calls == [('p1', ['one', 'two'])] * 2 + [('p1', [])]
    held = await by_title(h, 'Expensive')
    assert held['status'] == 'held' and held['attempt'] == 2 and len(held['missions']) == 2
    assert ('unavailable' if tokens is None else 'exhausted') in held['detail']
    assert [i['title'] for i in fake.launches] == ['Other']


@pytest.mark.parametrize('auto', [False, True])
async def test_queued_merge_stays_in_review(running_app, tmp_path, fake, monkeypatch, auto):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic' if auto else 'manual')
    it = await task(h, repo, 'Queued merge')
    set_item(h, it['id'], status='review', pr_number=10, pr_state='open', ci='passed', approved=True, checked_at=q._now(),
             verified_base='main', commit='a', published_sha='a', head_sha='a')

    async def queued(repo, item):
        raise ApiError(202, 'ENG_GH_MERGE_QUEUED', 'GitHub queued the merge')

    monkeypatch.setattr(q.adapter('github'), 'merge', queued)
    if auto:
        await tick(h)
    else:
        assert (await act(h, it, 'merge'))['status'] == 'review'
    row = await by_title(h, 'Queued merge')
    assert row['status'] == 'review' and row['reason_code'] == 'merge_queued' and not row['intent']
    fake.prs[it['id']] = {'pr_state': 'merged', 'head_sha': 'a'}
    assert (await act(h, it, 'refresh'))['status'] == 'merged'


async def test_fast_inspection_does_not_dispatch_or_overlap(running_app, tmp_path, fake, monkeypatch):
    monkeypatch.setattr(q, 'INSPECT_SECONDS', .02)
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, concurrency=2)
    it = await task(h, repo, 'Active')
    enter, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def inspect(app, repo, item):
        calls.append(item['id'])
        enter.set()
        await release.wait()
        return {'status': 'running'}

    monkeypatch.setattr(q.adapter('force'), 'inspect_mission', inspect)
    await tick(h)
    await task(h, repo, 'Later')
    try:
        await asyncio.wait_for(enter.wait(), 5)
        assert not (await by_title(h, 'Active'))['actions']
        await act(h, it, 'refresh', status=409)
        assert calls == [it['id']] and len(fake.launches) == 1
    finally:
        release.set()


async def review(h, repo):
    it = await task(h, repo, 'Review')
    set_item(h, it['id'], status='review', attempt=1, branch='eng/a', pr_number=10, pr_state='open',
             commit='a', published_sha='a', head_sha='a', verified_base='main', base_sha='b45e', approved=True,
             ci='passed', checked_at=q._now())
    return await by_title(h, 'Review')


async def test_history_backfill(running_app, tmp_path, fake):
    from alembic import command
    from alembic.config import Config
    from contextlib import closing
    import sqlite3

    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    for name in ('automatic', 'delivered-auto', 'manual', 'delivered', 'unknown', 'pending'):
        row = await task(h, repo, name)
        authority = 'revise' if name in ('automatic', 'delivered-auto') else 'owner'
        mid = 'sent' if name.startswith('delivered') else ''
        key = row['id'] + ':2'
        entry = dict(attempt=2, authority=authority, status='launching', run_key=key, mission_id=mid,
                     kind='revision', events=['event'] if authority == 'revise' else [])
        set_item(h, row['id'], status='queued' if name == 'pending' else 'running', attempt=2, run_key=key,
                 mission_id=mid, revised_head='head', feedback=name, detail='Revision queued' if name == 'pending' else '',
                 missions=json.dumps([] if name == 'unknown' else [dict(entry, attempt=1), entry]))
    path = tmp_path / 'backfill.sqlite3'
    with closing(sqlite3.connect(h.ctx.db.path)) as src, closing(sqlite3.connect(path)) as dst:
        src.backup(dst)
    cfg = Config()
    cfg.set_main_option('script_location', str(Path(q.__file__).resolve().parents[1] / 'migrations'))
    cfg.set_main_option('sqlalchemy.url', f'sqlite:///{path}')
    for _ in range(2):
        command.downgrade(cfg, '0043_engineering_recovery')
        command.upgrade(cfg, '0044_engineering_history')
        with closing(sqlite3.connect(path)) as db:
            assert not db.execute('PRAGMA foreign_key_check').fetchall()
            assert dict(db.execute('SELECT title, revision_instructions FROM engineering_items')) == {
                'automatic': '', 'delivered-auto': '', 'manual': 'manual', 'delivered': '', 'unknown': '', 'pending': 'pending'}


async def test_dispatch_pin_lifetime(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Base pin')
    pins = set()

    async def fetch(snapshot):
        assert snapshot['_claim']
        snapshot['base_ref'] = 'pin'
        pins.add('pin')
        if pause:
            q.update_repo(h.ctx, repo['id'], {'paused': True})
        return 'b45e'

    async def release(snapshot):
        pins.remove(snapshot['base_ref'])

    gh = q.adapter('github')
    monkeypatch.setattr(gh, 'fetch_base', fetch)
    monkeypatch.setattr(gh, 'release_base', release, raising=False)
    pause = True
    await tick(h)
    assert not pins and not fake.launches
    pause = False
    q.update_repo(h.ctx, repo['id'], {'paused': False})
    await tick(h)
    assert pins == {'pin'} and json.loads(db_item(h, it['id']).launch_input)[0]['base_ref'] == 'pin'
    fake.finish(await by_title(h, 'Base pin'))
    await tick(h)
    assert not pins


async def test_fetch_before_claim_and_settings(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Base')
    url = f"/api/v1/engineering/repos/{repo['id']}"
    other = tmp_path / 'other'
    make_workspace(other)
    changes = {'base': 'release', 'path': str(other), 'setup': 'new'}
    assert (await h.api.post(url, json=changes)).is_success

    async def fetch(snapshot):
        assert changes.items() <= snapshot.items()
        raise RuntimeError('missing branch')

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('github'), 'fetch_base', fetch)
        await tick(h)
    row = await by_title(h, 'Base')
    assert 'missing branch' in row['detail'] and not row['attempt'] and not fake.launches
    await act(h, it, 'queue')
    await tick(h)
    snapshot, _ = json.loads(db_item(h, it['id']).launch_input)
    assert snapshot['base_sha'] == 'b45e' and changes.items() <= snapshot.items()
    fake.finish(await by_title(h, 'Base'))
    await tick(h)
    for field in ('base', 'path'):
        assert (await h.api.post(url, json={field: repo[field]})).status_code == 409
    await act(h, it, 'publish')
    fake.prs[it['id']] = {'pr_state': 'open', 'head_sha': 'c0ffee1', 'pr_base': 'main', 'approved': True}
    row = await act(h, it, 'refresh')
    assert row['status'] == 'held' and row['pr_base'] == 'main' and 'release' in row['detail'] and not row['approved']


@pytest.mark.parametrize('op', ['publish', 'ready', 'merge'])
async def test_unresolved_writes(running_app, tmp_path, fake, monkeypatch, op):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    it = await review(h, repo)
    if op == 'publish':
        set_item(h, it['id'], status='verified', commit='b')
    if op == 'ready':
        set_item(h, it['id'], pr_state='draft')
    calls = []

    async def lost(r, item):
        r['_guard'](op)
        calls.append(json.loads(db_item(h, item['id']).intent))
        raise ApiError(504, 'GH_TIMEOUT', 'lost answer', {'safe': True})

    monkeypatch.setattr(q.adapter('github'), op, lost)
    error = (await act(h, it, op, status=504))['error']
    assert error['code'] == 'GH_TIMEOUT' and error['details'] == {'safe': True}
    row = await by_title(h, 'Review')
    assert row['status'] == 'held' and row['intent'] == op and not row['approved'] and row['ci'] == 'unknown'
    assert row['merge_queued'] == (op == 'merge')
    assert {'repo': repo['slug'], 'branch': 'eng/a', 'expected_head': 'a', 'commit': row['commit'],
            'pr_number': 10, 'step': op}.items() <= calls[0].items()
    await act(h, it, op, status=409)
    fake.prs[it['id']] = {'pr_state': 'draft' if op == 'ready' else 'open', 'head_sha': 'a', 'ci': 'passed', 'approved': True}
    await tick(h)
    await tick(h)
    assert len(calls) == 1 and not fake.merged
    row = await by_title(h, 'Review')
    assert row['status'] == 'held' and not row['intent'] and row['published_sha'] == 'a'
    assert ('Publication incomplete' if op == 'publish' else f'not confirmed {op}') in row['detail']


@pytest.mark.parametrize('case', ['completed', 'partial', 'unexpected', 'read-error', 'queued'])
async def test_publication_recovery_outcomes(running_app, tmp_path, fake, monkeypatch, case):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    it = await review(h, repo)
    first = case in ('unexpected', 'queued')
    lease = '' if first else 'a'
    set_item(h, it['id'], status='verified', commit='b', published_sha=lease, pr_number=None if first else 10,
             pr_state='' if first else 'draft', head_sha=lease)
    gh = q.adapter('github')

    async def publish(r, item):
        r['_guard']('create' if first else 'edit')
        if case == 'queued':
            raise ApiError(409, 'ENG_GH_MERGE_QUEUED', 'queued')
        raise ApiError(429, 'GH_RATE_LIMITED', 'confirmation throttled')

    async def observe(r, item):
        assert item['fingerprint'] == 'snapshot'
        if case == 'read-error':
            raise ApiError(429, 'GH_RATE_LIMITED', 'still throttled')
        head = 'other' if case == 'unexpected' else 'b'
        return dict(pr_number=10, pr_url='url', head_sha=head, remote_head=head, pr_base='main',
                    pr_state='merged' if case == 'unexpected' else 'open', merge_queued=case == 'queued',
                    verified=head == 'b', complete=case in ('completed', 'queued'))

    monkeypatch.setattr(gh, 'publish', publish)
    monkeypatch.setattr(gh, 'publication', observe)
    await act(h, it, 'publish', status=409 if case == 'queued' else 429)
    pending = await by_title(h, 'Review')
    assert pending['intent'] == 'publish' and pending['status'] == 'held' and pending['published_sha'] == lease
    set_item(h, it['id'], body='changed during recovery')
    if case == 'read-error':
        await act(h, it, 'refresh', status=429)
        row = await by_title(h, 'Review')
        assert row['intent'] == 'publish' and row['status'] == 'held' and row['published_sha'] == lease
        assert 'confirmation throttled' in row['detail']
        return
    row = await act(h, it, 'refresh')
    assert not row['intent'] and row['pr_number'] == 10
    if case in ('completed', 'queued'):
        assert row['published_sha'] == 'b' and row['status'] == 'held' and row['held_from'] == 'review' and row['merge_queued'] == (case == 'queued')
    else:
        assert row['status'] == 'held' and row['published_sha'] == lease and 'Publication incomplete' in row['detail']
        if first:
            assert 'other' in row['detail']
            fake.prs[it['id']] = dict(head_sha='other', pr_state='merged')
            assert (await act(h, it, 'refresh'))['status'] == 'held'
            dep = await task(h, repo, 'Dependent')
            await act(h, dep, 'edit', {'depends_on': [it['id']]})
            await tick(h)
            assert not fake.launches


async def test_merge_confirmation_429_retains_intent(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='automatic'))

    async def merge(repo, item):
        repo['_guard']('merge')
        fake.merged.append(item)
        raise ApiError(429, 'GH_RATE_LIMITED', 'read throttled')

    monkeypatch.setattr(q.adapter('github'), 'merge', merge)
    await act(h, it, 'merge', status=429)
    pending = await by_title(h, 'Review')
    assert pending['intent'] == 'merge' and pending['status'] == 'held' and not pending['approved'] and pending['ci'] == 'unknown'
    fake.prs[it['id']] = dict(pr_state='merged', head_sha='a')
    await tick(h)
    assert len(fake.merged) == 1 and (await by_title(h, 'Review'))['held_from'] == 'merged'
    assert (await act(h, it, 'queue'))['status'] == 'merged'


async def test_failed_revision_never_authorizes_candidate(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='manual'))
    await act(h, it, 'revise', {'feedback': 'fix'})
    await tick(h)
    fake.finish(await by_title(h, 'Review'), status='failed', commit='b')
    fake.prs[it['id']] = dict(pr_state='closed', head_sha='a')
    await tick(h)
    fake.prs[it['id']]['pr_state'] = 'open'
    row = await act(h, it, 'refresh')
    assert row['status'] == 'held' and row['held_from'] == 'failed'
    assert row['commit'] == row['published_sha'] == 'a' and row['missions'][-1]['candidate'] == 'b'
    await act(h, it, 'merge', status=409)
    assert (await act(h, it, 'queue'))['status'] == 'queued'


@pytest.mark.parametrize('change', ['policy', 'during', 'lost', 'locked', 'transferred', 'closed'])
async def test_replay_fresh_issue_and_owner_override(running_app, tmp_path, fake, monkeypatch, change):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic', labels=['run'])
    fake.issues = [dict(number=1, title='Auto', labels=['run'])]
    await q.sync_repo(h.app, repo['id'])

    async def lost(*args):
        raise TimeoutError

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('force'), 'launch', lost)
        await tick(h)
    it = await by_title(h, 'Auto')
    assert it['attempt'] == 1 and not it['mission_id']
    if change == 'policy':
        q.update_repo(h.ctx, repo['id'], {'labels': ['new']})

    async def eligible(r, item):
        if change == 'during':
            q.update_repo(h.ctx, repo['id'], {'labels': ['new']})
            return True
        return not r['labels'] and change in ('lost', 'policy')

    monkeypatch.setattr(q.adapter('github'), 'eligible', eligible)
    await tick(h)
    row = await by_title(h, 'Auto')
    assert row['status'] == 'held' and not row['attempt'] and not row['missions'] and not fake.launches
    blocked = change in ('locked', 'transferred', 'closed')
    assert ('reopen the issue on GitHub and sync' in row['detail']) == blocked
    await act(h, it, 'queue')
    await tick(h)
    assert bool(fake.launches) != blocked


@pytest.mark.parametrize('received', [False, True])
async def test_receipt_before_policy_replay(running_app, tmp_path, fake, monkeypatch, received):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    fake.issues = [{'number': 1, 'title': 'Auto'}]
    await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/sync")
    force = q.adapter('force')
    real = force.launch

    async def lost(*args):
        if received:
            await real(*args)
        raise TimeoutError

    monkeypatch.setattr(force, 'launch', lost)
    await tick(h)
    q.update_repo(h.ctx, repo['id'], {'mode': 'manual'})
    monkeypatch.setattr(force, 'launch', real)
    await tick(h)
    row = await by_title(h, 'Auto')
    assert len(fake.launches) == int(received) and row['attempt'] == int(received)
    if received:
        assert row['status'] == 'running' and row['mission_id'] in fake.missions
    else:
        assert row['status'] == 'held' and not row['missions'] and 'no longer authorized' in row['detail']


async def test_release_launch_requires_absence(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Lost')
    await tick(h)
    set_item(h, it['id'], mission_id='', launch_input='broken')
    await act(h, it, 'release-launch', status=409)
    await task(h, repo, 'Next')

    async def lookup(*args, store=None):
        if unavailable:
            raise TimeoutError
        return dict(receipt=True, mission_id='')

    monkeypatch.setattr(q.adapter('force'), 'lookup_attempt', lookup)
    unavailable = True
    await act(h, it, 'release-launch', status=503)
    assert (await by_title(h, 'Lost'))['status'] == 'running'
    unavailable = False
    await tick(h)
    blocked = await by_title(h, 'Lost')
    assert blocked['missions'][-1]['status'] == 'recovery_blocked' and len(fake.launches) == 1
    row = await act(h, it, 'release-launch')
    assert row['attempt'] == 1 and row['status'] == 'held' and row['missions'][-1]['detail'] == blocked['detail']
    await tick(h)
    assert (await by_title(h, 'Next'))['status'] == 'running'


async def test_sync_closure_during_base_fetch(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='maintenance')
    it = await review(h, repo)
    set_item(h, it['id'], source='github', number=1, feedback='fix')
    fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback='fix')

    async def fetch(r):
        await q.sync_repo(h.app, r['id'])
        return 'b45e'

    monkeypatch.setattr(q.adapter('github'), 'fetch_base', fetch)
    await act(h, it, 'refresh')
    await tick(h)
    assert fake.eligibility == [1] and not fake.launches
    assert 'Issue closed during dispatch' in (await by_title(h, 'Review'))['detail']


async def test_replacement_and_unpublished_abandon(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    url = f"/api/v1/engineering/repos/{repo['id']}"
    it = await task(h, repo, 'Unpublished')
    await tick(h)
    fake.finish(await by_title(h, 'Unpublished'))
    await tick(h)
    fake.publish_error = 'lost'
    await act(h, it, 'publish', status=502)
    before = db_item(h, it['id']).intent
    other = tmp_path / 'replacement'
    make_workspace(other)

    async def validate(r, commits):
        assert r['slug'] == repo['slug'] and commits == {'b45e', 'c0ffee1'}
        assert r['_verified'] == {('c0ffee1', 'b45e', f"eng/{it['id'][:8]}")}
        if missing:
            raise ApiError(409, 'ENG_GH_COMMIT', 'missing')

    gh = q.adapter('github')
    monkeypatch.setattr(gh, 'validate_checkout', validate, raising=False)
    for missing in (True, False):
        response = await h.api.post(url + '/replace-checkout', json={'path': str(other)})
        assert response.status_code == (409 if missing else 200)
    assert db_item(h, it['id']).intent == before
    reads = []

    async def confirm(r, item):
        reads.append(item['id'])
        return {'remote_head': 'c0ffee1', 'absent': True}

    monkeypatch.setattr(gh, 'publication', confirm)
    assert (await act(h, it, 'abandon'))['intent'] == 'publish'
    row = await act(h, it, 'abandon')
    assert reads == [it['id']] * 2 and not row['branch'] and not row['commit'] and len(row['missions']) == row['attempt'] == 1
    assert (await h.api.post(url, json={'base': 'release'})).is_success


@pytest.mark.parametrize('case', ['branch', 'open', 'failed-revision', 'changed', 'disputed', 'queued-merge', 'ready', 'merge'])
async def test_owner_exit_matrix(running_app, tmp_path, fake, case):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual', max_attempts=20)
    it = await review(h, repo)
    iid = it['id']
    history = [dict(attempt=20, status='failed', detail='QA failed')]
    set_item(h, iid, attempt=20, missions=json.dumps(history), conflicts='["db"]', pr_url='url', pr_base='main')
    remote = fake.prs[iid] = dict(pr_state='open', head_sha='a')
    if case == 'branch':
        set_item(h, iid, status='failed', commit='', pr_number=None, pr_state='', published_sha='', pr_url='')
    elif case in ('changed', 'disputed'):
        set_item(h, iid, status='held', held_from='review', pr_state='closed')
        remote.update(pr_state='merged' if case == 'disputed' else 'closed', head_sha='other')
        kept = await act(h, it, 'abandon')
        assert kept['status'] == 'held' and kept['pr_number'] == 10 and kept['published_sha'] == 'a'
        assert kept['head_sha'] == 'other' and kept['detail'] and not kept['abandoned_prs']
    else:
        if case == 'failed-revision':
            set_item(h, iid, status='failed')
            await act(h, it, 'retry', status=409)
        if case in ('ready', 'merge', 'queued-merge'):
            remote['merge_queued'] = case == 'queued-merge'
            set_item(h, iid, status='held', held_from='review', intent=json.dumps(dict(op=case)) if case != 'queued-merge' else '')
            kept = await act(h, it, 'refresh')
            assert kept['status'] == 'held' and not kept['intent'] and kept['merge_queued'] == remote['merge_queued']
        await act(h, it, 'abandon', status=409)
        remote.update(pr_state='closed', merge_queued=False)
        kept = await act(h, it, 'refresh')
        assert kept['status'] == 'held' and kept['pr_state'] == 'closed' and 'closed' in kept['detail']
    assert q.unlanded(db_item(h, iid))
    row = await act(h, it, 'abandon')
    assert not q.unlanded(db_item(h, iid)) and row['missions'] == history and row['attempt'] == 20
    assert row['held_from'] == 'backlog' and not row['branch'] and not row['pr_number']
    if case != 'branch':
        saved, = row['abandoned_prs']
        assert saved['pr_url'] == 'url' and saved['pr_state'] == remote['pr_state'] and saved['head_sha'] == remote['head_sha']
        assert saved['detail'] == kept['detail']


@pytest.mark.parametrize('answer', ['missing-key', 'missing-key-exists', 'unknown-attempt', 'unknown-authority',
                                   'absent', 'deleted', 'exists', 'unavailable'])
async def test_launch_exit_matrix(running_app, tmp_path, fake, monkeypatch, answer):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await task(h, repo, 'Reservation')
    key = '' if answer.startswith('missing-key') or answer == 'unknown-attempt' else it['id'] + ':1'
    attempt = 0 if answer == 'unknown-attempt' else 1
    entry = dict(run_key=it['id'] + ':1', attempt=attempt, status='launching')
    set_item(h, it['id'], status='running', run_key=key, attempt=attempt, missions=json.dumps([entry]))
    calls = []

    async def lookup(*args, store=None):
        calls.append((*args[1:], store))
        if answer == 'unavailable':
            raise TimeoutError
        return dict(receipt=answer not in ('absent', 'unknown-authority', 'missing-key'),
                    mission_id='found' if answer.endswith('exists') else '', project_id='p1')

    monkeypatch.setattr(q.adapter('force'), 'lookup_attempt', lookup)
    if answer == 'unknown-attempt':
        assert 'Cannot establish' in str(await act(h, it, 'release-launch', status=409))
        assert not calls and (await by_title(h, 'Reservation'))['status'] == 'running'
        return
    if answer == 'unknown-authority':
        blocked = await act(h, it, 'refresh')
        assert blocked['missions'][0]['status'] == 'recovery_blocked'
        await tick(h)
        assert len(calls) == 1 and not fake.launches
    if answer == 'unavailable' or answer.endswith('exists'):
        await act(h, it, 'release-launch', status=503 if answer == 'unavailable' else 409)
        assert (await by_title(h, 'Reservation'))['status'] == 'running'
        if answer.endswith('exists'):
            row = await act(h, it, 'refresh')
            assert row['mission_id'] == 'found' and row['missions'][0]['status'] == 'running'
        return
    row = await act(h, it, 'release-launch')
    assert calls[-1] == (repo['id'], it['id'], 1, 'default')  # an entry without its store: the configured one
    assert row['held_from'] == 'failed' and row['missions'][0]['status'] == 'released' and row['attempt'] == 1
    assert (await act(h, it, 'retry'))['status'] == 'queued'


@pytest.mark.parametrize('intent', [True, False])
async def test_frozen_publication_discovery(running_app, tmp_path, fake, monkeypatch, intent):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    it = await task(h, repo, 'Frozen')
    iid = it['id']
    payload = dict(op='publish', branch='work', commit='a', fingerprint='original')
    set_item(h, iid, status='held', held_from='verified', publication_started=True, verified_base='main',
             commit='a', branch='work', intent=json.dumps(payload) if intent else '')
    result = dict(absent=True, remote_head='a')

    async def observe(r, item):
        assert item['commit'] == 'a' and item['branch'] == 'work'
        assert item['fingerprint'] == ('original' if intent else '')
        return result

    monkeypatch.setattr(q.adapter('github'), 'publication', observe)
    assert (await act(h, it, 'refresh'))['publication_pending']
    for action in ('revise', 'retry', 'queue', 'publish', 'edit'):
        err = await act(h, it, action, {'feedback': 'replace'} if action == 'revise' else {}, status=409)
        assert 'Publication unresolved' in str(err)
    set_item(h, iid, status='running', mission_id='late', run_key='late:1')
    fake.missions['late'] = dict(status='verified', commit='new', branch='other', base_sha='b45e')
    row = await act(h, it, 'refresh')
    assert row['status'] == 'held' and row['commit'] == 'a' and row['branch'] == 'work'
    result.update(pr_number=10, pr_url='url', head_sha='a', pr_state='draft', pr_base='main', complete=True, verified=True, feedback='fix')
    kept = await act(h, it, 'abandon')
    assert kept['pr_number'] == 10 and kept['held_from'] == ('review' if intent else 'verified')
    assert ('close' if intent else 'Publication incomplete') in kept['detail']
    await tick(h)
    assert not fake.launches and (await by_title(h, 'Frozen'))['status'] == 'held'
    assert (await act(h, it, 'queue'))['status'] == ('review' if intent else 'verified')


@pytest.mark.parametrize('change', ['merged', 'closed', 'head', 'base', 'queue', 'withdrawn', 'edited', 'received', 'stable'])
async def test_first_execution_revision(running_app, tmp_path, fake, monkeypatch, change):
    h = await start(running_app, tmp_path)
    automatic = change in ('withdrawn', 'edited', 'stable')
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance' if automatic else 'manual'))
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback='first')
    if automatic:
        await act(h, it, 'refresh')
    else:
        await act(h, it, 'revise', {'feedback': 'owner'})
    calls = []
    force = q.adapter('force')
    launch = force.launch

    async def lost(app, repo, item):
        calls.append((repo, item))
        if change == 'received':
            await launch(app, repo, item)
        raise TimeoutError

    with monkeypatch.context() as mp:
        mp.setattr(force, 'launch', lost)
        await tick(h)
    assert len(calls) == 1
    pr.update({'head': {'head_sha': 'b'}, 'base': {'pr_base': 'other'}, 'queue': {'merge_queued': True},
               'withdrawn': {'feedback': ''}, 'edited': {'feedback': 'replacement'}, 'stable': {}}.get(
                   change, {'pr_state': 'closed' if change == 'received' else change}))
    reads = []
    fake.on_check = lambda *args: reads.append(args)
    row = await act(h, it, 'refresh')
    assert len(reads) == int(change != 'received')
    if change in ('received', 'stable'):
        assert row['mission_id'] and fake.launches == [calls[0][1]] and row['attempt'] == 2
    else:
        assert not fake.launches and row['attempt'] == 1 and not row['missions']
        assert row['status'] == {'merged': 'merged', 'withdrawn': 'review'}.get(change, 'held')


@pytest.mark.parametrize('initial', ['branch', 'absent', 'closed'])
async def test_confirmation_requires_latest_read(running_app, tmp_path, fake, monkeypatch, initial):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    answer = dict(absent=True, remote_head='a' if initial == 'branch' else None)
    if initial == 'closed':
        answer = dict(pr_state='closed', head_sha='a', pr_base='main')
    else:
        set_item(h, it['id'], status='held', held_from='verified', pr_number=None, pr_state='', published_sha='',
                 publication_started=True, intent=json.dumps(dict(op='publish', step='create', fingerprint='proof')))

    async def read(*args):
        if error:
            raise ApiError(409, 'ENG_GH_CHANGED', 'contradiction')
        return answer

    monkeypatch.setattr(q.adapter('github'), 'check_pr' if initial == 'closed' else 'publication', read)
    error = False
    await act(h, it, 'refresh')
    if initial == 'absent':
        answer.update(pr_number=10, pr_url='url', pr_state='draft', head_sha='a', pr_base='main', complete=True, verified=True)
        assert (await act(h, it, 'abandon'))['pr_number'] == 10
        return
    error = True
    await act(h, it, 'refresh', status=409)
    error = False
    assert (await act(h, it, 'abandon'))['branch']
    assert not (await act(h, it, 'abandon'))['branch']


@pytest.mark.parametrize('failure', ['ENG_GH_CHANGED', 'ENG_GH_NOT_OURS', 'GH_RATE_LIMITED'])
async def test_merge_acceptance_rechecks(running_app, tmp_path, fake, failure):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    it = await review(h, repo)
    dep = await task(h, repo, 'Dependent')
    await act(h, dep, 'edit', {'depends_on': [it['id']]})
    await act(h, it, 'hold')
    fake.prs[it['id']] = dict(pr_state='merged', head_sha='a')

    def fail(*args):
        raise ApiError(409, failure, 'cannot confirm')

    for action in ('refresh', 'queue'):
        assert (await act(h, it, 'refresh'))['held_from'] == 'merged'
        fake.on_check = fail
        await act(h, it, action, status=409)
        assert (await by_title(h, 'Review'))['held_from'] == 'review'
        await act(h, it, 'queue', status=409)
        fake.on_check = None
    await act(h, it, 'refresh')
    await tick(h)
    assert not fake.launches
    assert (await act(h, it, 'queue'))['status'] == 'merged'
    await tick(h)
    assert fake.launches[0]['id'] == dep['id']


async def absent_publication(h, repo, fake):
    it = await task(h, repo, 'Replacement')
    await tick(h)
    fake.finish(await by_title(h, 'Replacement'), branch='old', commit='a')
    await tick(h)
    fake.publish_error = 'lost'
    await act(h, it, 'publish', status=502)
    row = await act(h, it, 'refresh')
    assert row['reason_code'] == 'publication_absent' and row['observation']
    return row


@pytest.mark.parametrize('result', ['failed', 'verified'])
async def test_retire_absent_publication(running_app, tmp_path, fake, monkeypatch, result):
    h = await start(running_app, tmp_path)
    it = await absent_publication(h, await add_repo(h, tmp_path, mode='manual'), fake)
    assert it['observation_data'] == {'absent': True, 'remote_head': None}
    assert_public_observation(h, it)
    reads = []

    async def late(repo, item):
        reads.append(item['branch'])
        return dict(pr_number=12, pr_url='old', pr_state='draft', pr_base='main', head_sha='a', remote_head='a')

    monkeypatch.setattr(q.adapter('github'), 'publication', late)
    await act(h, it, 'revise', {'feedback': 'replace'})
    assert not db_item(h, it['id']).intent
    await tick(h)
    fake.finish(await by_title(h, 'Replacement'), status=result, branch='new', commit='b')
    await tick(h)
    row = await act(h, it, 'refresh')
    assert not reads and not row['pr_number'] and row['branch'] == 'new' and row['status'] == result
    assert row['attempt'] == 2 and row['commit'] == ('b' if result == 'verified' else 'a')


@pytest.mark.parametrize('bulk', [False, True])
async def test_stale_release_after_abandon(running_app, tmp_path, fake, bulk):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    it = await absent_publication(h, repo, fake)
    retired = await act(h, it, 'abandon')
    assert retired['held_from'] == 'backlog' and not retired['observation']
    if bulk:
        result = (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json={
            'ids': [it['id']], 'observation': {it['id']: it['observation']}})).json()
        assert not result['queued'] and result['skipped'][0]['code'] == 'observation_stale'
    else:
        result = await act(h, it, 'queue', {'observation': it['observation']})
        assert result['reason_code'] == 'observation_stale' and result['held_from'] == 'backlog'
    assert await by_title(h, 'Replacement') == retired
    assert (await act(h, it, 'queue', {}))['status'] == 'queued'


@pytest.mark.parametrize('path', ['timeout', 'hold', 'withdrawn', 'closed', 'replay-closed'])
async def test_pending_owner_instructions(running_app, tmp_path, fake, path, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='manual'))
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback='x' * 4000)
    assert (await act(h, it, 'refresh'))['feedback_oversized'] == 1
    await act(h, it, 'revise', {'feedback': 'owner instructions'})
    if path == 'timeout':
        def down(*args):
            raise TimeoutError
        fake.on_check = down
        await tick(h)
        assert (await by_title(h, 'Review'))['reason_code'] == 'revision_read_failed'
        fake.on_check = None
    elif path == 'hold':
        await act(h, it, 'hold')
    elif path.endswith('closed'):
        if path == 'replay-closed':
            async def lost(*args):
                raise TimeoutError
            with monkeypatch.context() as mp:
                mp.setattr(q.adapter('force'), 'launch', lost)
                await tick(h)
            assert db_item(h, it['id']).status == 'running'
            q.update_repo(h.ctx, it['repo_id'], {'mode': 'maintenance'})
        pr.update(pr_state='closed', feedback='')
        assert (await act(h, it, 'refresh'))['held_from'] == 'queued'
        pr['pr_state'] = 'open'
    pr['feedback'] = '' if path == 'withdrawn' else 'standing'
    row = await act(h, it, 'refresh')
    assert row['feedback_oversized'] == 0 and row['feedback'] == pr['feedback']
    if path != 'withdrawn':
        assert (await act(h, it, 'queue'))['status'] == 'queued'
    await tick(h)
    assert fake.launches[-1]['feedback'] == 'owner instructions'
    assert row['revision_instructions'] == 'owner instructions'
    assert not (await by_title(h, 'Review'))['revision_instructions']


@pytest.mark.parametrize('path', ['withdrawn', 'standing', 'release'])
async def test_feedback_obligation_after_release(running_app, tmp_path, fake, monkeypatch, path):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback='original')
    await act(h, it, 'refresh')
    q._auto_revise(h.ctx, it['id'])
    if path == 'release':
        async def lost(*args):
            raise TimeoutError
        with monkeypatch.context() as mp:
            mp.setattr(q.adapter('force'), 'launch', lost)
            await tick(h)
        assert (await act(h, it, 'release-launch'))['reason_code'] == 'launch_released'
    else:
        await act(h, it, 'hold')
    await act(h, it, 'queue')
    pr['feedback'] = '' if path == 'withdrawn' else 'current'
    await tick(h)
    row = db_item(h, it['id'])
    if path == 'withdrawn':
        assert not fake.launches and row.status == 'review'
    else:
        entry = json.loads(row.missions)[-1]
        assert entry['authority'] == 'owner' and entry['kind'] == 'revision' and entry['events']
        assert fake.launches[-1]['feedback'] == 'current'


@pytest.mark.parametrize('action', ['queue', 'abandon'])
async def test_stale_request_preserves_read(running_app, tmp_path, fake, action):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='manual'))
    await act(h, it, 'hold')
    fake.prs[it['id']] = dict(pr_state='merged', head_sha='a', ci='passed', approved=True)
    shown = await act(h, it, 'refresh')
    before = db_item(h, it['id'])
    assert_public_observation(h, shown)
    assert before.approved and before.checked_at and before.ci == 'passed'
    row = await act(h, it, action, {'observation': 'superseded'})
    assert row['reason_code'] == 'observation_stale' and row['observation'] == shown['observation']
    assert db_item(h, it['id']).checked_at == before.checked_at and row['approved'] and row['ci'] == 'passed'
    assert (await act(h, it, 'queue'))['status'] == 'merged'
    stale = await act(h, it, 'queue', {'observation': shown['observation']})
    assert stale['reason_code'] == 'observation_stale' and stale['status'] == 'merged'


async def test_abandon_tracks_live_branch(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    set_item(h, it['id'], status='held', held_from='verified', pr_state='', pr_number=None, publication_started=True,
             intent=json.dumps(dict(op='publish', step='create', fingerprint='original')))
    pr = dict(pr_number=12, pr_url='url', pr_state='closed', head_sha='a', pr_base='main', payload='edited')

    async def read(*args):
        return pr

    monkeypatch.setattr(q.adapter('github'), 'publication', read)
    previous = None
    for head in ('x', 'y', None, 'z'):
        pr['remote_head'] = head
        row = await act(h, it, 'abandon')
        assert row['branch'] and not row['abandoned_prs']
        assert row['observation_data']['remote_head'] == head
        assert_public_observation(h, row)
        if head != 'x':
            assert row['reason_code'] == 'observation_changed' and f"remote_head {previous or 'absent'} → {head or 'absent'}" in row['detail']
        previous = head
    assert (await act(h, it, 'refresh'))['observation_data'] == row['observation_data']
    detached = await act(h, it, 'abandon')
    assert detached['reason_code'] == 'abandoned' and detached['abandoned_prs'][0]['remote_head'] == 'z'


def assert_public_observation(h, row):
    import hashlib
    data = row['observation_data']
    assert data == q._intent(db_item(h, row['id']))['confirmation']
    inputs = [row['id'], [row[k] for k in ('attempt', 'branch', 'commit')], data]
    assert hashlib.sha256(json.dumps(inputs, sort_keys=True, separators=(',', ':')).encode()).hexdigest() == row['observation']


@pytest.mark.parametrize('op', ['ready', 'merge'])
async def test_detach_interrupted_action(running_app, tmp_path, fake, monkeypatch, op):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    it = await review(h, repo)
    if op == 'ready':
        set_item(h, it['id'], pr_state='draft')

    async def lost(r, item):
        r['_guard'](op)
        raise ApiError(504, 'GH_TIMEOUT', 'lost')

    def stripped(*args):
        candidate = dict(pr_number=10, pr_url='url', pr_state='merged' if op == 'merge' else 'open',
                         head_sha='a', pr_base='main', marked=False)
        raise ApiError(409, 'ENG_GH_NOT_OURS', 'missing marker', {'candidates': [candidate]})

    monkeypatch.setattr(q.adapter('github'), op, lost)
    await act(h, it, op, status=504)
    fake.on_check = stripped
    await act(h, it, 'refresh', status=409)
    first = await act(h, it, 'abandon')
    assert first['intent'] == op and first['reason_code'] == 'candidate_confirmation'
    row = await act(h, it, 'abandon')
    assert row['held_from'] == 'backlog' and not row['intent'] and row['abandoned_prs'][0]['marked'] is False
    dep = await task(h, repo, 'Dependent')
    await act(h, dep, 'edit', {'depends_on': [it['id']]})
    await tick(h)
    assert not fake.launches


@pytest.mark.parametrize('change', ['stable', 'pr_base', 'marked', 'added', 'removed', 'scheduler', 'refresh'])
async def test_candidate_scheduler_and_changes(running_app, tmp_path, fake, monkeypatch, change):
    h = await start(running_app, tmp_path)
    it = await task(h, await add_repo(h, tmp_path, mode='automatic', paused=True), 'Candidates')
    set_item(h, it['id'], status='held', held_from='verified', branch='work', commit='a', publication_started=True,
             intent=json.dumps(dict(op='publish', step='create')))
    rows = [dict(pr_number=n, pr_url=str(n), pr_state='closed', head_sha='a', pr_base='main', marked=False) for n in (1, 2)]
    calls = []

    async def read(*args):
        calls.append(1)
        raise ApiError(409, 'ENG_GH_AMBIGUOUS', 'inspect', {'candidates': rows})

    monkeypatch.setattr(q.adapter('github'), 'publication', read)
    monkeypatch.setattr(q, 'REFRESH_SECONDS', 0)
    await tick(h)
    assert (await by_title(h, 'Candidates'))['reason_code'] == 'identity_unconfirmed'
    await act(h, it, 'abandon')
    await tick(h)
    current = await by_title(h, 'Candidates')
    assert len(calls) == 3 and current['reason_code'] == 'candidate_confirmation' and current['candidates'] == rows
    if change != 'stable':
        if change in ('added', 'scheduler', 'refresh'):
            rows.append(dict(rows[0], pr_number=3))
        elif change == 'removed':
            rows.pop()
        else:
            rows[0][change] = True if change == 'marked' else 'release'
        if change in ('scheduler', 'refresh'):
            if change == 'scheduler':
                await tick(h)
            else:
                await act(h, it, 'refresh')
            changed = await by_title(h, 'Candidates')
            assert not q._intent(db_item(h, it['id']))['detaching']
            assert_public_observation(h, changed)
            first = await act(h, it, 'abandon')
            assert first['reason_code'] == 'candidate_confirmation' and not first['abandoned_prs']
            change = 'added'
        else:
            changed = await act(h, it, 'abandon')
        assert changed['reason_code'] == 'observation_changed' and change in changed['detail'] and changed['candidates'] == rows
    row = await act(h, it, 'abandon')
    assert row['reason_code'] == 'abandoned' and row['candidates'] == []


@pytest.mark.parametrize('mode', ['refund', 'override', 'window'])
async def test_feedback_replay_window_and_refund(running_app, tmp_path, fake, monkeypatch, mode):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    events = [dict(id=str(i), head='a', text=str(i)) for i in range(128)]
    if mode != 'window':
        set_item(h, it['id'], missions=json.dumps([dict(mission_id='old', events=list(map(q._event_key, events)))]))
        events.append(dict(id='new', head='a', text='outstanding'))
    fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback_events=events)
    await act(h, it, 'refresh')
    lost_input = []

    async def lost(app, repo, item):
        lost_input.append(item)
        raise TimeoutError

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('force'), 'launch', lost)
        await tick(h)
    if mode == 'window':
        assert len(lost_input[0]['missions'][-1]['events']) == 128
        events.append(dict(id='ci', head='a', text='CI failed', priority=True))
        await act(h, it, 'refresh')
        assert fake.launches == lost_input
        return

    def down(*args):
        raise TimeoutError

    fake.on_check = down
    row = await act(h, it, 'refresh')
    assert row['reason_code'] == 'revision_read_failed' and row['attempt'] == 1
    fake.on_check = None
    await act(h, it, 'refresh')
    await act(h, it, 'revise' if mode == 'override' else 'queue', {'feedback': 'owner'})
    await tick(h)
    assert fake.launches[0]['feedback'] == ('owner' if mode == 'override' else 'outstanding')


@pytest.mark.parametrize('kind', ['payload', 'closed', 'candidates', 'bulk'])
async def test_confirmation_binds_dialog(running_app, tmp_path, fake, monkeypatch, kind):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    it = await review(h, repo)
    dep = await task(h, repo, 'Dependent')
    await act(h, dep, 'edit', {'depends_on': [it['id']]})
    await act(h, it, 'hold')
    pr = fake.prs[it['id']] = dict(pr_number=10, pr_url='url', pr_base='main', head_sha='a', verified=True,
                                  pr_state='closed' if kind == 'closed' else 'merged')
    if kind in ('payload', 'bulk'):
        pr.update(changed_payload='one', remote_head='a')
        set_item(h, it['id'], intent=json.dumps(dict(op='publish', step='update', fingerprint='expected')))

        async def publication(*args):
            return pr

        monkeypatch.setattr(q.adapter('github'), 'publication', publication)
    if kind == 'candidates':
        def disputed(*args):
            raise ApiError(409, 'ENG_GH_NOT_OURS', 'inspect', {'candidates': [dict(pr, marked=False)]})

        fake.on_check = disputed
        await act(h, it, 'refresh', status=409)
        shown = await act(h, it, 'abandon', {})
    else:
        shown = await act(h, it, 'refresh')
    assert shown['observation'] and shown['observation'] == (await act(h, it, 'refresh'))['observation']
    if 'changed_payload' in pr:
        pr['changed_payload'] = 'two'
    else:
        pr['head_sha'] = 'b'
    latest = await act(h, it, 'refresh')
    assert latest['observation'] and latest['observation'] != shown['observation']
    if kind == 'candidates':
        latest = await act(h, it, 'abandon')
        assert latest['reason_code'] == 'candidate_confirmation'
    action = 'abandon' if kind in ('closed', 'candidates') else 'queue'
    for token in ('', shown['observation'], latest['observation']):
        if kind == 'bulk':
            body = {'ids': [it['id']], 'observation': {it['id']: token}}
            result = (await h.api.post(f"/api/v1/engineering/repos/{repo['id']}/dispatch", json=body)).json()
            assert bool(result['merged']) == (token == latest['observation'])
            row = await by_title(h, 'Review')
        else:
            row = await act(h, it, action, {'observation': token} if token else {})
        if token != latest['observation']:
            assert row['status'] == 'held' and row['observation'] == latest['observation']
            assert row['reason_code'] == 'observation_stale' and action in row['actions']
            await tick(h)
            assert not fake.launches
    assert not row['observation'] and (row['status'] == 'merged' if action == 'queue' else row['reason_code'] == 'abandoned')


@pytest.mark.parametrize('condition', ['head_changed', 'target_changed', 'identity_unconfirmed', 'candidate_confirmation'])
async def test_condition_requires_read(running_app, tmp_path, fake, condition):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', pr_base='main')
    if condition == 'head_changed':
        pr['head_sha'] = 'other'
    elif condition == 'target_changed':
        pr['pr_base'] = 'other'
    else:
        def missing(*args):
            candidate = dict(pr, pr_number=10, pr_url='url', marked=False)
            raise ApiError(409, 'ENG_GH_NOT_OURS', 'inspect', {'candidates': [candidate]})

        fake.on_check = missing
    await act(h, it, 'refresh', status=409 if fake.on_check else 200)
    if condition == 'candidate_confirmation':
        await act(h, it, 'abandon')
    held = await by_title(h, 'Review')
    assert held['reason_code'] == condition and 'refresh' in held['actions']
    for action in ('queue', 'retry', 'revise', 'publish', 'ready', 'merge'):
        assert action not in held['actions']
        await act(h, it, action, {'feedback': 'replace'}, status=409)
    fake.on_check = None
    pr.update(head_sha='a', pr_base='main')
    restored = await act(h, it, 'refresh')
    assert restored['reason_code'] == 'pr_restored' and {'queue', 'revise'} <= set(restored['actions'])
    assert (await act(h, it, 'queue'))['status'] == 'review'


async def test_owner_action_contract_matrix(running_app, tmp_path, fake, monkeypatch):
    from unittest.mock import AsyncMock

    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual', max_attempts=20)
    it = await review(h, repo)
    iid = it['id']
    fake.missions['active'] = dict(status='running')
    held = dict(status='held', held_from='review')
    bare = dict(status='held', held_from='verified', pr_number=None, pr_state='', published_sha='')
    pending = dict(bare, publication_started=True, intent=json.dumps(dict(op='publish', step='create')))
    launch = dict(status='running', run_key=iid + ':1')
    closed = dict(held, pr_state='closed', reason_code='pr_closed')
    merge = dict(held, held_from='merged', pr_state='merged', intent=json.dumps(dict(work=[1, 'eng/a', 'a'], confirmation={'head_sha': 'a'})))
    cases = {
        'Active operation': ('', dict(busy=True)),
        'Pre-send refusal': ('queue abandon', dict(bare, reason_code='publication_refused')),
        '`branch_taken`': ('queue abandon', dict(bare, held_from='queued', reason_code='branch_taken')),
        "Previous assignment's private proof": ('publish', dict(bare, status='verified')),
        'Current unresolved publication': ('refresh abandon', pending),
        'Branch only': ('refresh abandon', dict(pending, reason_code='branch_only')),
        'Both absent': ('queue revise abandon refresh', dict(bare, reason_code='publication_absent',
            intent=json.dumps(dict(work=[1, 'eng/a', 'a'], publication={'op': 'publish'})))),
        'Ambiguous publication candidates': ('abandon refresh', dict(pending, reason_code='identity_unconfirmed')),
        'Recorded PR lost ownership, including interrupted Ready or Merge': ('refresh abandon', dict(held, reason_code='identity_unconfirmed', intent='{"op":"merge"}')),
        'Pending candidate confirmation': ('refresh abandon', dict(pending, reason_code='candidate_confirmation')),
        'Changed observation': ('refresh abandon', dict(closed, reason_code='observation_changed')),
        'Stale dialog': ('queue refresh', dict(merge, reason_code='observation_stale')),
        'Failed or contradictory read': ('refresh', dict(pending, reason_code='github_error')),
        'Identified incomplete open publication': ('refresh queue', dict(held, held_from='verified', reason_code='publication_incomplete')),
        'Recovered complete open publication': ('queue', dict(held, reason_code='publication_found')),
        'Interrupted Ready or Merge, owned open PR': ('refresh', dict(held, intent='{"op":"ready"}')),
        '`running`, no mission ID, existing mission': ('refresh', launch),
        'No receipt, intact assignment': ('refresh release-launch', launch),
        'Studio unavailable': ('refresh', dict(launch, reason_code='studio_unavailable')),
        'Unknown attempt': ('refresh', dict(launch, attempt=0)),
        '`recovery_blocked`': ('refresh release-launch', dict(launch, reason_code='recovery_blocked')),
        'Unknown authority, missing key or damaged frozen input, no mission': ('refresh release-launch', dict(launch, run_key='', launch_input='{')),
        'Unreceived revision': ('refresh', dict(launch, queued_by='revise')),
        'Refunded, rejected or released feedback assignment without receipt': ('queue retry revise refresh', dict(held, held_from='failed', revised_head='reselect')),
        'Withdrawn feedback': ('refresh', dict(reason_code='feedback_withdrawn')),
        'Selected event changed': ('refresh queue', dict(held, reason_code='feedback_changed')),
        '`running`, mission ID': ('refresh', dict(launch, mission_id='active')),
        '`merge_queued` without unresolved intent': ('refresh', dict(merge_queued=True)),
        'Queue entry removed while verified': ('publish revise', dict(status='verified')),
        'Queue entry removed while failed': ('retry revise', dict(status='failed')),
        'Held closed PR': ('refresh abandon', closed),
        'Held confirmed merge': ('queue', merge),
        'Incomplete publication merged with edited description': ('queue refresh', dict(merge, reason_code='merge_description_changed')),
        'Complete publication merged after ordinary edits': ('refresh', dict()),
        'Unknown verified base': ('queue', dict(held, held_from='queued', verified_base='', reason_code='base_unknown')),
        'Open PR at 20 attempts': ('merge refresh', dict(attempt=20)),
        'Failed revision at 20 attempts': ('refresh', dict(status='failed', attempt=20)),
        'Oversized outstanding feedback': ('revise refresh queue', dict(held, reason_code='feedback_oversized')),
        'Unexpected target': ('refresh', dict(held, reason_code='target_changed')),
        'Unexpected open head': ('refresh', dict(held, reason_code='head_changed')),
        'Disputed merge': ('abandon refresh', dict(held, pr_state='merged', reason_code='merge_disputed')),
        'Idle unpublished work at the limit': ('abandon', dict(bare, attempt=20)),
        '`held` from review / verified': ('queue', held),
        'Closed issue': ('', dict(status='closed', issue_closed=True)),
        'Other `held`': ('queue retry', dict(held, held_from='failed')),
        '`failed`': ('retry abandon', dict(bare, status='failed')),
        '`backlog`': ('queue', dict(bare, status='backlog', branch='', commit='')),
        'Exhausted without work': ('', dict(bare, status='failed', branch='', commit='', attempt=20)),
        '`queued`': ('hold', dict(status='queued', queued_by='revise')),
        '`verified`': ('publish revise hold', dict(status='verified')),
        '`review`, draft': ('ready revise hold', dict(pr_state='draft')),
        '`review`, open': ('merge revise hold', dict()),
        '`merged`': ('', dict(status='merged', pr_state='merged')),
        'Missing checkout': ('refresh', dict()),
    }
    doc = (Path(__file__).resolve().parents[2] / 'docs/ENGINEERING_QUEUE.md').read_text()
    table = doc.split('### States and exits')[1].split('\n## ')[0]
    assert {line.split('|')[1].strip() for line in table.splitlines() if line.startswith('| ')} - {'State or protection', '---'} == set(cases)
    original = db_item(h, iid)
    fields = {c.name: getattr(original, c.name) for c in original.__table__.columns}
    busy = q.state(h.ctx)['busy']
    calls = []
    for adapter in ('github', 'force'):
        module = q.adapter(adapter)
        for key, fn in list(vars(module).items()):
            if asyncio.iscoroutinefunction(fn):
                calls.append(AsyncMock(wraps=fn))
                monkeypatch.setattr(module, key, calls[-1])

    for name, (exits, changes) in cases.items():
        if changes.pop('busy', False):
            busy.add(iid)
        try:
            for action in q.ACTIONS:
                set_item(h, iid, **{**fields, **changes})
                row = (await items(h))[iid]
                listed = set(row['actions'])
                assert set(exits.split()) <= listed <= set(q.ACTIONS), name
                body = {'feedback': 'revise'} if action == 'revise' else {}
                if action == 'edit':
                    body['priority'] = 'high' if row['priority'] != 'high' else 'low'
                if action in ('queue', 'abandon'):
                    body['observation'] = row['observation']
                with h.ctx.db.read() as s:
                    try:
                        q._admit(s.get(EngineeringItem, iid), s.get(EngineeringRepo, repo['id']), action, iid in busy)
                        refusal = None
                    except ApiError as exc:
                        refusal = exc.code
                for call in calls:
                    call.reset_mock()
                res = await h.api.post(f'/api/v1/engineering/items/{iid}/{action}', json=body)
                touched = any(call.called for call in calls)
                if refusal:
                    assert action not in listed and res.status_code == 409 and res.json()['error']['code'] == refusal, (name, action, res.text)
                    continue
                assert res.status_code == 200, (name, action, listed, res.text)
                result = res.json()
                changed = any(result[key] != row[key] for key in row if key not in ('updated_at', 'actions'))
                if action in listed:
                    assert changed or touched, (name, action, listed)
                else:
                    assert not touched and result == row, (name, action, listed)
                    assert db_item(h, iid).queued_by == changes.get('queued_by', original.queued_by)
                if name == 'Unknown attempt' and action == 'refresh':
                    assert result['reason_code'] == 'attempt_unknown' and 'refresh' not in result['actions']
                    assert await act(h, it, 'refresh') == result and not any(call.called for call in calls)
        finally:
            busy.discard(iid)


async def test_failed_absence_read_still_offers_refresh(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await task(h, await add_repo(h, tmp_path), 'Absent')
    set_item(h, it['id'], status='held', held_from='verified', branch='eng/a', commit='a', publication_started=True)
    assert (await act(h, it, 'refresh'))['reason_code'] == 'publication_absent'

    async def failed(*args):
        raise ApiError(502, 'GH_TIMEOUT', 'unavailable')

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('github'), 'publication', failed)
        await act(h, it, 'refresh', status=502)
    row = await by_title(h, 'Absent')
    assert row['reason_code'] == 'github_error' and not row['observation'] and set(row['actions']) == {'refresh', 'abandon'}
    restored = await act(h, it, 'refresh')
    assert 'queue' in restored['actions'] and restored['observation']
    assert (await act(h, it, 'queue'))['status'] == 'verified'


async def test_bulk_queue_outcomes(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    it = await review(h, repo)
    other = await task(h, repo, 'Other')
    set_item(h, other['id'], status='backlog')
    await act(h, it, 'hold')
    pr = fake.prs[it['id']] = dict(pr_state='merged', head_sha='a')
    await act(h, it, 'refresh')
    url = f"/api/v1/engineering/repos/{repo['id']}/dispatch"
    pr['head_sha'] = 'b'
    token = (await by_title(h, 'Review'))['observation']
    out = (await h.api.post(url, json={'ids': [it['id'], other['id']], 'observation': {it['id']: token}})).json()
    row = await by_title(h, 'Review')
    assert out == dict(queued=[other['id']], merged=[], released=[], statuses={other['id']: 'queued', it['id']: 'held'},
                       skipped=[dict(id=it['id'], code=row['reason_code'], message=row['detail'])])
    pr['head_sha'] = 'a'
    await act(h, it, 'refresh')
    token = (await by_title(h, 'Review'))['observation']
    assert (await h.api.post(url, json={'ids': [it['id']], 'observation': {it['id']: token}})).json()['merged'] == [it['id']]
    released = await task(h, repo, 'Released')
    set_item(h, released['id'], status='held', held_from='verified')
    out = (await h.api.post(url, json={'ids': [released['id'], other['id'], it['id']]})).json()
    assert out['released'] == [released['id']] and not out['queued'] and len(out['skipped']) == 2
    assert out['statuses'] == {it['id']: 'merged', other['id']: 'queued', released['id']: 'verified'}


@pytest.mark.parametrize('status', ['verified', 'failed'])
async def test_removed_merge_queue_reason(running_app, tmp_path, fake, status):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    set_item(h, it['id'], status=status)
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', merge_queued=True)
    assert (await act(h, it, 'refresh'))['reason_code'] == 'merge_queued'
    pr['merge_queued'] = False
    row = await act(h, it, 'refresh')
    assert row['status'] == status and not row['reason_code'] and not row['merge_queued'] and 'queued' not in row['detail']


@pytest.mark.parametrize('exit', ['replay', 'release', 'damaged'])
async def test_damaged_snapshot_replacement(running_app, tmp_path, fake, monkeypatch, exit):
    h = await start(running_app, tmp_path)
    it = await task(h, await add_repo(h, tmp_path), 'Damaged')
    async def lost(*args):
        raise TimeoutError

    with monkeypatch.context() as mp:
        mp.setattr(q.adapter('force'), 'launch', lost)
        await tick(h)
    frozen = json.loads(db_item(h, it['id']).launch_input)[1]
    if exit == 'replay':
        assert (await act(h, it, 'refresh'))['mission_id'] and fake.launches == [frozen]
        return
    if exit == 'damaged':
        set_item(h, it['id'], launch_input='{')
        assert (await act(h, it, 'refresh'))['reason_code'] == 'snapshot_missing'
    assert (await act(h, it, 'release-launch'))['held_from'] == 'failed'
    await act(h, it, 'retry')
    await tick(h)
    fake.finish(await by_title(h, 'Damaged'))
    assert (await act(h, it, 'refresh'))['status'] == 'verified' and fake.launches[0]['attempt'] == 2


async def test_oversized_count_before_truncation(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    assert it['feedback_oversized'] == 0
    events = [dict(id=i, head='a', text='x' * 3000) for i in range(132)]
    set_item(h, it['id'], missions=json.dumps([dict(mission_id='prior', events=[q._event_key(events[0])])]))
    events.append(dict(id='fits', head='a', text='short'))
    fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback_events=events)
    row = await act(h, it, 'refresh')
    assert row['feedback_oversized'] == 131 and row['reason_code'] == ''
    assert (await by_title(h, 'Review'))['feedback_oversized'] == 131
    events.clear()
    assert (await act(h, it, 'refresh'))['feedback_oversized'] == 0


@pytest.mark.parametrize('limit', [2, 20, 23])
async def test_attempt_fields_and_outcomes(running_app, tmp_path, fake, limit):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, max_attempts=min(limit, 20))
    if limit > 20:
        with h.ctx.db.write() as s:
            s.get(EngineeringRepo, repo['id']).max_attempts = limit
    it = await task(h, repo, 'Last')
    count = min(limit, 20)
    assert it['attempts_left'] == count
    set_item(h, it['id'], attempt=count, status='running', branch='work', run_key=f"{it['id']}:{count}")
    released = await act(h, it, 'release-launch')
    assert released['attempts_left'] == 0 and released['detail'] == 'Launch released after Studio confirmed no mission'
    assert (await act(h, it, 'retry', status=409))['error']['message'] == f'all {count} attempts are used ({count} made)'
    abandoned = await act(h, it, 'abandon')
    assert abandoned['attempts_left'] == 0 and abandoned['detail'] == 'Abandoned'


async def test_target_and_unknown_base_exits(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='manual'))
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', pr_base='other')
    assert (await act(h, it, 'refresh'))['status'] == 'held'
    pr['pr_base'] = 'main'
    assert (await act(h, it, 'refresh'))['pr_base'] == 'main'
    assert (await act(h, it, 'queue'))['status'] == 'review'
    set_item(h, it['id'], verified_base='')
    assert (await act(h, it, 'refresh'))['held_from'] == 'queued'
    await act(h, it, 'queue')
    await tick(h)
    fake.finish(await by_title(h, 'Review'))
    await tick(h)
    assert (await by_title(h, 'Review'))['status'] == 'verified'
    assert (await act(h, it, 'publish'))['published_sha'] == 'c0ffee1'


async def test_reason_contract_and_omission_count(running_app, tmp_path, fake, monkeypatch):
    contract = (Path(__file__).resolve().parents[2] / 'docs/ENGINEERING_QUEUE.md').read_text().split('### Reason codes')[1]
    assert {line.split('`')[1] for line in contract.splitlines() if line.startswith('| `') and 'Meaning' not in line} == set(q.REASONS)
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='manual'))
    assert it['reason_code'] == '' and it['feedback_omitted'] == 0 and it['issue_closed'] is False
    events = [dict(id=i, head='a', text='review') for i in range(135)]
    pr = fake.prs[it['id']] = dict(pr_state='open', pr_base='other', head_sha='a', feedback_events=events)
    monkeypatch.setitem(q.REASONS, 'target_changed', q.GitHubCondition('New wording: {} → {}'))
    row = await act(h, it, 'refresh')
    assert row['reason_code'] == 'target_changed' and row['detail'] == 'New wording: other → main'
    assert row['feedback_omitted'] == 7 and db_item(h, it['id']).reason_code == 'target_changed'
    assert (await by_title(h, 'Review'))['feedback_omitted'] == 7
    pr.update(pr_base='main', feedback_events=[])
    restored = await act(h, it, 'refresh')
    assert restored['feedback_omitted'] == 0 and restored['reason_code'] == 'pr_restored'
    assert (await act(h, it, 'queue'))['reason_code'] == ''


async def test_closed_issue_exit(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='manual')
    url = f"/api/v1/engineering/repos/{repo['id']}/sync"
    issue = dict(number=1, title='Reopen')
    for listing, status in (([issue], 'backlog'), ([], 'closed'), ([issue], 'backlog')):
        fake.issues = listing
        assert (await h.api.post(url)).status_code == 200
        it = await by_title(h, 'Reopen')
        assert it['status'] == status and it['issue_closed'] == (status == 'closed')
    assert (await act(h, it, 'queue'))['status'] == 'queued'


async def test_issue_closure_retry_and_reopen(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    url = f"/api/v1/engineering/repos/{repo['id']}/sync"
    issue = dict(number=1, title='Reopen')
    fake.issues = [issue]
    await h.api.post(url)
    it = await by_title(h, 'Reopen')
    set_item(h, it['id'], status='failed', branch='owned')
    fake.issues = []
    await h.api.post(url)
    assert (await by_title(h, 'Reopen'))['issue_closed'] is True
    assert (await act(h, it, 'retry', status=409))['error']['code'] == 'ISSUE_CLOSED'
    assert (await by_title(h, 'Reopen'))['status'] == 'failed'
    fake.issues = [issue]
    await h.api.post(url)
    assert (await by_title(h, 'Reopen'))['issue_closed'] is False
    assert (await act(h, it, 'retry'))['status'] == 'queued'


@pytest.mark.parametrize('op', ['ready', 'merge', 'publish', 'merge_queued'])
async def test_edit_restrictions(running_app, tmp_path, fake, op):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    queued = op == 'merge_queued'
    set_item(h, it['id'], status='held', held_from='review', merge_queued=queued,
             intent='' if queued else json.dumps(dict(op=op, step=op)))
    result = await act(h, it, 'edit', {'priority': 'high'}, status=409)
    assert result['error']['code'] == ('ENG_GH_MERGE_QUEUED' if queued else 'ITEM_BUSY')
    assert (await by_title(h, 'Review'))['priority'] == 'medium'
    await act(h, it, 'refresh')
    assert (await act(h, it, 'edit', {'priority': 'high'}))['priority'] == 'high'


@pytest.mark.parametrize('oversized', [False, True])
async def test_feedback_fit_and_rejection(running_app, tmp_path, fake, oversized):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    old = [dict(id=str(i), text='x' * 3000 if oversized else 'standing', head='a') for i in range(128)]
    if not oversized:
        set_item(h, it['id'], missions=json.dumps([dict(mission_id='prior', events=list(map(q._event_key, old)))]))
    event = dict(id='new', head='a', text='deliver this')
    fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback_events=old + [event])
    summary = (await act(h, it, 'refresh'))['feedback']
    assert 'deliver this' not in summary
    if oversized:
        assert '128 oversized' in summary
    fake.launch_error = 'rejected'
    await tick(h)
    assert fake.launches[-1]['feedback'] == event['text']
    failed = await by_title(h, 'Review')
    assert failed['missions'][-1]['events'] == [] and failed['status'] == 'failed'
    fake.launch_error = None
    await act(h, it, 'retry')
    await tick(h)
    assert len(fake.launches) == 2 and fake.launches[-1]['feedback'] == event['text']
    assert q._event_key(event) in q._handled(db_item(h, it['id']))


async def test_feedback_budget_and_history(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='maintenance')
    it = await review(h, repo)
    iid = it['id']
    old = [dict(id=str(i), head='a', text=f'old {i}') for i in range(520)]
    set_item(h, iid, pr_url='https://github.com/acme/app/pull/10', missions=json.dumps([dict(mission_id='old', events=list(map(q._event_key, old)))]))
    events = old + [dict(id='large', head='a', text='x' * 2990)]
    fake.prs[iid] = dict(pr_state='open', head_sha='a', feedback_events=events)
    fetched = []

    async def fetch(r):
        fetched.append(r['id'])
        return 'c' * 40

    monkeypatch.setattr(q.adapter('github'), 'fetch_base', fetch)
    row = await act(h, it, 'refresh')
    assert '393 feedback observations omitted' in row['feedback'] and row['pr_url'] in row['feedback']
    await tick(h)
    await tick(h)
    held = await by_title(h, 'Review')
    assert held['status'] == 'held' and 'large' in held['detail'] and not fetched
    events.extend(dict(id=str(i), text='review', head='a') for i in range(600, 740))
    events.extend([dict(id='ci', text='check failed', head='a', priority=True), dict(id='base:b', text='behind', head='a', priority=True)])
    await act(h, it, 'refresh')
    await act(h, it, 'queue')
    await tick(h)
    sent, = fake.launches
    assert 'behind\n\ncheck failed' in sent['feedback'] and len(sent['feedback']) <= 3000 and 'old ' not in sent['feedback']
    assert len(fetched) == 1 and len(q._handled(db_item(h, iid))) > 520


async def test_feedback_claim_and_withdrawal(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    events = [dict(id=str(i), head='a', text=str(i) * 2000) for i in range(2)]
    pr = fake.prs[it['id']] = dict(pr_state='open', head_sha='a', feedback='both', feedback_events=events)
    for change in ({'merge_queued': True}, {'feedback': '', 'feedback_events': []}):
        pr.update(feedback='both', feedback_events=events, merge_queued=False)
        await act(h, it, 'refresh')
        q._auto_revise(h.ctx, it['id'])
        pr.update(change)
        await tick(h)
        row = db_item(h, it['id'])
        assert row.status == 'review' and not q._handled(row) and not fake.launches
    pr.update(feedback='both', feedback_events=events)
    await act(h, it, 'refresh')
    await tick(h)
    assert fake.launches[-1]['feedback'] == events[0]['text']
    row = db_item(h, it['id'])
    assert len(q._handled(row)) == 1 and q._feedback_selection(row)[0] == events[1]['text']
    fake.finish(await by_title(h, 'Review'), status='failed')
    await act(h, it, 'refresh')
    await act(h, it, 'revise', {'feedback': 'owner text'})
    await tick(h)
    assert fake.launches[-1]['feedback'] == 'owner text' and q._handled(db_item(h, it['id'])) == q._handled(row)


async def test_repository_pass_isolation_and_bounded_sync(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    slow = await add_repo(h, tmp_path, 'a/slow')
    fast = await add_repo(h, tmp_path, 'a/fast')
    await task(h, slow, 'slow')
    await task(h, fast, 'fast')
    entered, release, progressed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def fetch(r):
        calls.append(r['slug'])
        if r['id'] == slow['id']:
            entered.set()
            await release.wait()
        else:
            progressed.set()
        return 'b45e'

    gh = q.adapter('github')
    monkeypatch.setattr(gh, 'fetch_base', fetch)
    pending = asyncio.create_task(q.tick(h.app))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(progressed.wait(), 5)
        await q.tick(h.app, wait=False)
        assert calls.count('a/slow') == 1
    finally:
        release.set()
        await pending
    fake.issues = [dict(number=i, title=str(i)) for i in range(1, 31)]
    await q.sync_repo(h.app, slow['id'])
    fake.issues = []
    observed = []

    async def check(r, n):
        observed.append(n)
        if len(observed) == 1:
            raise ApiError(429, 'GH_RATE_LIMITED', 'stop')
        return False

    monkeypatch.setattr(gh, 'issue_closed', check)
    await q.sync_repo(h.app, slow['id'])
    assert observed == [1]
    await q.sync_repo(h.app, slow['id'])
    assert observed == list(range(1, q.PASS_LIMIT + 2))


async def test_fast_inspection_never_awaits_pr(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    await act(h, it, 'revise', {'feedback': 'change'})
    await tick(h)
    fake.finish(await by_title(h, 'Review'), commit='b')
    checks = []
    fake.on_check = lambda *args: checks.append(args)
    await q._inspect_running(h.app)
    assert not checks and (await by_title(h, 'Review'))['status'] == 'verified'
    await tick(h)
    assert checks


async def test_legacy_verification_and_usage_fail_closed(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, token_limit=1000)
    it = await review(h, repo)
    for op, status, state in [('publish', 'verified', 'open'), ('ready', 'review', 'draft'), ('merge', 'review', 'open')]:
        set_item(h, it['id'], status=status, pr_state=state, verified_base='')
        assert (await act(h, it, op, status=409))['error']['code'] == 'UNVERIFIED_WORK'
        assert (await by_title(h, 'Review'))['held_from'] == 'queued'
    assert not fake.merged and not fake.published and not fake.readied
    set_item(h, it['id'], missions=json.dumps([{'mission_id': 'legacy'}]))
    monkeypatch.setattr(q.engineering_usage, 'usage', lambda *a, **k: pytest.fail('must not guess a project'))
    usage = (await h.api.get(f"/api/v1/engineering/repos/{repo['id']}/usage")).json()['items'][it['id']]
    assert not usage['tokens_complete'] and usage['tokens'] is None
    await act(h, it, 'queue')
    await tick(h)
    assert 'Mission project unknown' in (await by_title(h, 'Review'))['detail'] and not fake.launches


def test_engineering_timestamp_constraints(settings):
    import sqlalchemy as sa
    from backend.app.db import Database

    settings.state_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.db_path)
    try:
        db.migrate()
        for table in ('engineering_items', 'engineering_repos'):
            columns = {c['name']: c for c in sa.inspect(db.engine).get_columns(table)}
            assert all(not columns[k]['nullable'] for k in ('created_at', 'updated_at'))
    finally:
        db.engine.dispose()


@pytest.mark.parametrize('change', [{'paused': True}, {'mode': 'manual'}])
async def test_guard_after_reads_and_between_writes(running_app, tmp_path, fake, monkeypatch, change):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='automatic')
    it = await review(h, repo)
    set_item(h, it['id'], status='verified', pr_number=None)
    steps = []

    async def publish(r, item):
        r['_guard']('push')
        steps.append('push')
        q.update_repo(h.ctx, r['id'], change)
        r['_guard']('create')
        steps.append('create')

    monkeypatch.setattr(q.adapter('github'), 'publish', publish)
    await tick(h)
    assert steps == ['push'] and (await by_title(h, 'Review'))['intent'] == 'publish'


async def test_refresh_reserves_item(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    enter, release = asyncio.Event(), asyncio.Event()

    async def check(repo, item):
        enter.set()
        await release.wait()
        return {'pr_state': 'open', 'head_sha': 'a', 'pr_base': 'main'}

    monkeypatch.setattr(q.adapter('github'), 'check_pr', check)
    pending = asyncio.create_task(q.refresh_item(h.app, it['id']))
    try:
        await asyncio.wait_for(enter.wait(), 5)
        for op in ('merge', 'revise', 'refresh'):
            assert (await act(h, it, op, status=409))['error']['code'] == 'ITEM_BUSY'
    finally:
        release.set()
        await pending
    assert not fake.merged


async def test_merge_queue_blocks_feedback_until_removed(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='automatic'))
    pr = fake.prs[it['id']] = {'pr_state': 'open', 'head_sha': 'a', 'merge_queued': True,
                               'feedback': 'Set limit to 42', 'ci': 'failed'}
    assert (await act(h, it, 'refresh'))['merge_queued']
    await tick(h)
    await act(h, it, 'revise', status=409)
    assert not fake.launches and not fake.published
    pr['merge_queued'] = False
    await act(h, it, 'refresh')
    await tick(h)
    assert len(fake.launches) == 1


@pytest.mark.parametrize('state,head', [('merged', 'a'), ('closed', 'a'), ('open', 'other')])
async def test_revision_reconciles_before_dispatch(running_app, tmp_path, fake, state, head):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path))
    await act(h, it, 'revise', {'feedback': 'fix'})
    fake.prs[it['id']] = {'pr_state': state, 'head_sha': head}
    await tick(h)
    row = await by_title(h, 'Review')
    assert row['status'] == ('merged' if state == 'merged' else 'held') and not fake.launches
    if state == 'closed':
        fake.prs[it['id']]['pr_state'] = 'open'
        row = await act(h, it, 'abandon')
        assert row['held_from'] == 'queued' and 'reopened' in row['detail']
        row = await act(h, it, 'queue')
        assert row['status'] == 'queued' and row['pr_number'] == 10 and row['published_sha'] == 'a'
        await tick(h)
        assert fake.launches[-1]['feedback'] == 'fix'


async def test_failed_replay_keeps_slot_and_input(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='maintenance')
    it = await task(h, repo, 'First')
    force = q.adapter('force')
    launch = force.launch
    sent = []

    async def lost(*args):
        sent.append(q._dump(args[1:]))
        raise TimeoutError

    monkeypatch.setattr(force, 'launch', lost)
    await tick(h)
    raw = db_item(h, it['id']).launch_input
    await task(h, repo, 'Second')
    q.update_repo(h.ctx, repo['id'], {'setup': 'changed during recovery'})

    async def replay(*args):
        sent.append(q._dump(args[1:]))
        if len(sent) == 2:
            raise ApiError(409, 'request_conflict', 'frozen input conflict')
        return await launch(*args)

    monkeypatch.setattr(force, 'launch', replay)
    await tick(h)
    await tick(h)
    assert raw and db_item(h, it['id']).launch_input == raw and sent == [raw, raw]
    blocked = await by_title(h, 'First')
    assert blocked['status'] == 'running' and blocked['missions'][-1]['status'] == 'recovery_blocked'
    assert 'frozen input conflict' in blocked['detail'] and not fake.launches
    row = await act(h, it, 'refresh')
    assert sent == [raw] * 3
    assert row['attempt'] == 1 and row['mission_id'] in fake.missions and len(fake.missions) == 1


@pytest.mark.parametrize('kind', ['revise', 'retry'])
async def test_automatic_revision_requires_eligibility(running_app, tmp_path, fake, kind):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    set_item(h, it['id'], source='github', number=1, feedback='fix', status='failed' if kind == 'retry' else 'review')
    fake.eligible[1] = False
    fake.prs[it['id']] = {'pr_state': 'open', 'head_sha': 'a', 'feedback': 'fix'}
    await act(h, it, 'refresh')
    await tick(h)
    assert fake.eligibility == [1] and not fake.launches
    assert (await by_title(h, 'Review'))['status'] == 'held'
    await act(h, it, 'revise', {'feedback': 'owner request'})
    await tick(h)
    assert fake.eligibility == [1, 1] and not fake.launches
    fake.eligible[1] = True
    await act(h, it, 'revise', {'feedback': 'owner request'})
    await tick(h)
    assert fake.launches[0]['feedback'] == 'owner request' and fake.eligibility == [1, 1, 1]


async def test_short_sync_preserves_hold(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path, mode='maintenance')
    url = f"/api/v1/engineering/repos/{repo['id']}/sync"
    issue = {'number': 5, 'title': 'Missing'}
    fake.issues = [issue]
    await h.api.post(url)
    it = await act(h, await by_title(h, 'Missing'), 'hold')
    fake.issues = []

    async def check(repo, number):
        assert number == 5
        if result is None:
            raise TimeoutError
        return result

    monkeypatch.setattr(q.adapter('github'), 'issue_closed', check)
    for result in (False, None, True):
        await h.api.post(url)
        assert (await by_title(h, 'Missing'))['status'] == ('closed' if result else 'held')
    fake.issues = [issue]
    await h.api.post(url)
    await tick(h)
    row = await by_title(h, 'Missing')
    assert row['status'] == 'held' and row['held_from'] == it['held_from'] and not fake.launches


async def test_event_identity_across_revisions(running_app, tmp_path, fake):
    h = await start(running_app, tmp_path)
    it = await review(h, await add_repo(h, tmp_path, mode='maintenance'))
    request = {'id': 'review1', 'head': 'a', 'text': 'Set limit to 12'}
    pr = fake.prs[it['id']] = {'pr_state': 'open', 'head_sha': 'a', 'feedback': 'Set limit to 12\nCheck failed',
                               'feedback_events': [request, {'id': 'check1', 'head': 'a', 'text': 'Check failed'}]}
    await act(h, it, 'refresh')
    await tick(h)
    fake.finish(await by_title(h, 'Review'), commit='b')
    await tick(h)
    pr.update(head_sha='b', feedback='Set limit to 12', feedback_events=[request])
    await act(h, it, 'refresh')
    await tick(h)
    assert len(fake.launches) == 1
    pr.update(feedback='Set limit to 42', feedback_events=[dict(request, text='Set limit to 42')])
    await act(h, it, 'refresh')
    await tick(h)
    assert len(fake.launches) == 2 and '42' in fake.launches[-1]['feedback']


async def test_team_and_project_usage(running_app, tmp_path, fake, monkeypatch):
    h = await start(running_app, tmp_path)
    repo = await add_repo(h, tmp_path)
    url = f"/api/v1/engineering/repos/{repo['id']}"
    assert (await h.api.post(url, json={'project_id': ''})).status_code == 400
    it = await task(h, repo, 'Team')
    await tick(h)
    row = await by_title(h, 'Team')
    assert row['missions'][0]['project_id'] == 'p1'
    fake.finish(row, status='failed')
    await tick(h)
    await h.api.post(url, json={'project_id': 'p2', 'token_limit': 50})
    calls = []

    async def measured(app, project, ids, *, store=None):
        calls.append((store, project, ids))
        return {'tokens': 10, 'cost_usd': None, 'complete': False, 'detail': {'tokensComplete': True, 'reasons': []}}

    monkeypatch.setattr(q.engineering_usage, 'usage', measured)
    await h.api.get(url + '/usage')
    await act(h, it, 'retry')
    await tick(h)
    assert calls == [('default', 'p1', [row['mission_id']])] * 2
    assert (await by_title(h, 'Team'))['attempt'] == 1
    fake.teams[0]['project_id'] = 'p2'
    await act(h, it, 'queue')
    await tick(h)
    assert (await by_title(h, 'Team'))['missions'][-1]['project_id'] == 'p2'


async def test_team_of_another_workspace(running_app, tmp_path, fake, monkeypatch):
    """A repository's team can be in any Agent Studio workspace; each attempt stays in the workspace it started in."""
    h = await start(running_app, tmp_path)
    fake.teams = [dict(fake.teams[0], team_id='mine'), dict(fake.teams[0], store='other')]
    repo = await add_repo(h, tmp_path)
    assert repo['studio_store'] == ''  # the configured workspace
    url = f"/api/v1/engineering/repos/{repo['id']}"
    for bad in (None, 3, 'Other', '-x', 'a' * 49, '../x', 'a b'):
        assert (await h.api.post(url, json={'studio_store': bad})).status_code == 400, bad
    it = await task(h, repo, 'Elsewhere')
    await tick(h)
    held = await by_title(h, 'Elsewhere')  # p1/t1 is a team of "other", not of the configured workspace
    assert held['status'] == 'held' and 'Choose an available team' in held['detail'] and not fake.launches
    assert (await h.api.post(url, json={'studio_store': 'other'})).json()['studio_store'] == 'other'
    launched = []
    fake.on_launch = lambda app, repo, item: launched.append(repo['studio_store'])
    await act(h, it, 'queue')
    await tick(h)
    first = await by_title(h, 'Elsewhere')
    assert first['status'] == 'running' and launched == ['other'] and first['missions'][-1]['store'] == 'other'
    assert json.loads(db_item(h, it['id']).launch_input)[0]['studio_store'] == 'other'
    inspected = []
    inspect = q.adapter('force').inspect_mission

    async def recorded(app, repo, item):
        inspected.append(repo.get('studio_store'))
        return await inspect(app, repo, item)

    monkeypatch.setattr(q.adapter('force'), 'inspect_mission', recorded)
    # the repository moves to the configured workspace: the running attempt stays in "other"
    await h.api.post(url, json={'studio_store': '', 'team_id': 'mine'})
    await act(h, it, 'refresh')
    set_item(h, it['id'], launch_input='')  # without its launch input: the workspace of its history entry
    await act(h, it, 'refresh')
    assert inspected == ['other', 'other']
    fake.finish(first, status='failed')
    await act(h, it, 'refresh')
    await act(h, it, 'retry')
    await tick(h)
    second = await by_title(h, 'Elsewhere')
    assert second['attempt'] == 2 and launched == ['other', 'default'] and second['missions'][-1]['store'] == 'default'
    calls = []

    async def measured(app, project, ids, *, store=None):
        calls.append((store, project, ids))
        return {'tokens': 10, 'cost_usd': None, 'complete': False, 'detail': {'tokensComplete': True, 'reasons': []}}

    monkeypatch.setattr(q.engineering_usage, 'usage', measured)
    # an attempt from before repositories chose a workspace names none: measured with the configured one's
    set_item(h, it['id'], missions=json.dumps([{'mission_id': 'old', 'project_id': 'p1'}, *second['missions']]))
    usage = (await h.api.get(url + '/usage')).json()['items'][it['id']]
    assert calls == [('default', 'p1', ['old', second['mission_id']]), ('other', 'p1', [first['mission_id']])]
    assert usage['tokens'] == 20


@pytest.mark.parametrize('case', ['workspace', 'legacy', 'moved'])
async def test_lost_launch_is_resent_to_its_workspace(running_app, tmp_path, fake, case):
    """A launch the server lost is looked up, and sent again unchanged, in the workspace it was claimed in. Launch
    input from before repositories chose a workspace names none: the configured one."""
    h = await start(running_app, tmp_path)
    fake.teams.append(dict(fake.teams[0], store='other'))
    repo = await add_repo(h, tmp_path, studio_store='' if case == 'legacy' else 'other')
    it = await task(h, repo, 'Lost')
    iid = it['id']
    entry = {'authority': 'owner', 'attempt': 1, 'run_key': f'{iid}:1', 'mission_id': '', 'status': 'launching'}
    frozen = {**repo, 'base_sha': 'b45e'}
    if case == 'legacy':
        del frozen['studio_store']
    else:
        frozen['studio_store'] = entry['store'] = 'other'
    set_item(h, iid, status='running', attempt=1, run_key=f'{iid}:1', mission_id='', missions=json.dumps([entry]))
    set_item(h, iid, launch_input=json.dumps([frozen, await by_title(h, 'Lost')]))
    if case == 'moved':
        await h.api.post(f"/api/v1/engineering/repos/{repo['id']}", json={'studio_store': ''})
    sent = []
    fake.on_launch = lambda app, repo, item: sent.append(repo)
    await tick(h)
    row = await by_title(h, 'Lost')
    assert fake.lookups == ['default' if case == 'legacy' else 'other']
    if case == 'moved':
        # the claim was for "other": not sent elsewhere
        assert row['status'] == 'held' and 'settings changed' in row['detail'] and not sent
        return
    assert sent == [frozen] and row['status'] == 'running' and row['mission_id'] == f'm-{iid}:1'
