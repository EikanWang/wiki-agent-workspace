"""PRs waiting for their author to fix Copilot's must-fix comments, and automatic agent reviews of new / changed PRs."""

from __future__ import annotations

import asyncio
import re
import time

from backend.app import auto_review, batch_review, github_hub
from backend.app.errors import ApiError
from backend.app.kv import kv_get

from test_batch_review import _drain, multi_pr_detail
from test_github_hub import as_github, pr

OWNER = "EikanWang"
P1 = "[P1] `in_data` is no longer declared in this function: the refactor removed it."
P2 = "[P2] Enumerating every block size makes cold planning slow."


def thread(body, *, resolved=False, outdated=False, login="copilot-pull-request-reviewer", url="u"):
    return {"isResolved": resolved, "isOutdated": outdated, "path": "a.cpp", "line": 3,
            "comments": {"nodes": [{"author": {"login": login}, "body": body, "url": url}]}}


def test_copilot_must_fix_rule():
    assert github_hub.must_fix(P1) and github_hub.must_fix("  \n[P0] crash") and github_hub.must_fix("[p1] lower case")
    assert github_hub.must_fix("When a work-group … Must fix: these BF16 cases are never executed") and github_hub.must_fix("must fix: x")
    assert not github_hub.must_fix(P2) and not github_hub.must_fix("This looks fine. [P1] later in the text") and not github_hub.must_fix(None)
    for login in ("copilot-pull-request-reviewer", "copilot-pull-request-reviewer[bot]", "Copilot"):
        assert github_hub.is_copilot({"__typename": "Bot", "login": login})
    assert not github_hub.is_copilot({"login": "alice"}) and not github_hub.is_copilot(None)
    norm = github_hub._copilot_threads({"reviewThreads": {"nodes": [
        thread(P1, url="t1"), thread(P2, url="t2"), thread("[P0] gone", resolved=True, url="t3"),
        thread("Must fix: outdated but open", outdated=True, url="t4", login="copilot-pull-request-reviewer[bot]"),
        thread("[P1] a person's own tag", login="alice", url="t5"), None]}})
    got = github_hub.copilot_blocking(norm)
    assert [b["url"] for b in got] == ["t1", "t4"]
    assert got[0]["text"] == P1 and got[1]["outdated"] is True and got[0]["path"] == "a.cpp"


def test_classify_copilot_follow_up_is_cached():
    def node(n, **kw):
        p = pr(n)
        p.update(kw)
        return p

    copilot = {"copilot": {"totalCount": 1}}
    cases = {
        1: node(1, **copilot),                      # an unresolved [P1]: blocked
        2: node(2, **copilot),                      # only [P2] open: not blocked
        3: node(3, **copilot),                      # all must-fix resolved
        4: node(4, **copilot),                      # outdated, unresolved: blocked
        5: node(5),                                 # Copilot never reviewed: not read
        6: node(6, others={"nodes": [{"submittedAt": "2026-11-07T00:00:00Z", "author": {"__typename": "Bot", "login": "copilot-pull-request-reviewer"}}]}),
        7: node(7, **copilot),                      # could not be read: not blocked
    }
    threads = {1: [thread(P1), thread(P2)], 2: [thread(P2)], 3: [thread("Must fix: x", resolved=True)],
               4: [thread("[P0] y", outdated=True)], 6: [thread("Must fix: z")], 7: None}
    calls = []

    def graphql(q, v):
        assert "query CopilotThreads" in q
        nums = sorted(int(n) for n in re.findall(r"pullRequest\(number: (\d+)\)", q))
        calls.append(nums)
        return {"repository": {f"p{n}": None if threads[n] is None else {"reviewThreads": {"nodes": threads[n]}} for n in nums}}

    items = [github_hub.normalize(p, OWNER) for p in cases.values()]
    assert [p["copilot_reviews"] for p in items] == [1, 1, 1, 1, 0, 1, 1]
    known = github_hub.classify_copilot(graphql, OWNER, items, {}, now=1000.0)
    assert calls == [[1, 2, 3, 4, 6, 7]]  # one batch, only the PRs Copilot reviewed
    by = {p["number"]: p for p in items}
    assert {n: p["copilot_blocked"] for n, p in by.items()} == {1: True, 2: False, 3: False, 4: True, 5: False, 6: True, 7: False}
    assert by[1]["copilot_blocking"] == 1 and by[1]["copilot_threads"][0]["text"] == P1
    # unchanged: not read again; a blocked one is read again after a while; a changed one at once
    again = [github_hub.normalize(p, OWNER) for p in cases.values()]
    github_hub.classify_copilot(graphql, OWNER, again, known, now=1010.0)
    assert calls[1:] == [[7]] and [p["copilot_blocked"] for p in again] == [True, False, False, True, False, True, False]  # (7: unread, tried again)
    threads[1] = [{**thread(P1), "isResolved": True}]
    cases[2]["updatedAt"] = "2026-11-09T00:00:00Z"
    later = [github_hub.normalize(p, OWNER) for p in cases.values()]
    github_hub.classify_copilot(graphql, OWNER, later, known, now=1000.0 + github_hub.COPILOT_RECHECK_SECONDS + 1)
    assert calls[2] == [1, 2, 4, 6, 7]
    assert later[0]["copilot_blocked"] is False  # all must-fix comments resolved: back in its category

    def limited(q, v):
        raise ApiError(429, "GH_RATE_LIMITED", "rate limited")
    fresh = [github_hub.normalize(cases[1], OWNER)]
    assert github_hub.classify_copilot(limited, OWNER, fresh, {}) == {} and fresh[0]["copilot_blocked"] is False


def _item(n, *, activity="todo", since=(), head="h1", draft=False, blocked=False, state="OPEN", rank=2, updated="2026-11-08T00:00:00Z", author="alice"):
    return {"repo": "pytorch/pytorch", "number": n, "my_activity": activity, "since_mine": list(since), "head_sha": head, "draft": draft,
            "copilot_blocked": blocked, "state": state, "level_rank": rank, "updated_at": updated, "author": author}


def test_auto_review_picks_new_and_changed_prs():
    conf = dict(auto_review.DEFAULTS)
    items = [
        _item(1),                                                      # not reviewed, no agent review: new
        _item(2),                                                      # the agent reviewed it already
        _item(3, activity="news", since=["new commits"], head="h2"),   # you reviewed, new commits since: changed
        _item(4, activity="news", since=["new commits"], head="h1"),   # the agent reviewed this head already
        _item(5, activity="news", since=["mentions you"]),             # no new commits
        _item(6, activity="quiet"),                                    # nothing new
        _item(7, draft=True),
        _item(8, blocked=True),
        _item(9, state="CLOSED"),
        _item(10),                                                     # being reviewed
        _item(11, author=OWNER),                                       # your own PR
        _item(12, activity="news", since=["new commits"], head="h5"),  # the auto review queued this head already
    ]
    reviewed = {"pytorch/pytorch#2": ["h0"], "pytorch/pytorch#3": ["h1"], "pytorch/pytorch#4": ["h0", "h1"]}
    heads = {"pytorch/pytorch#12": {"head": "h5"}}
    kw = dict(owner=OWNER, reviewed=reviewed, queued_heads=heads, busy={"pytorch/pytorch#10"})
    got, skipped = auto_review.pick(items, conf, room=10, **kw)
    assert [c["number"] for c in got] == [1, 3, 7]
    assert got[0]["kind"] == "new" and got[1]["kind"] == "changed" and got[1]["since"] == "h1"
    assert skipped == {"closed": 1, "draft": 0, "copilot": 1, "busy": 1, "limit": 0, "no_wiki": 0}
    assert "focus on what changed since that commit" in auto_review.question(got[1]) and "h1" in auto_review.question(got[1])
    # drafts off, Copilot-blocked on
    got, skipped = auto_review.pick(items, {**conf, "drafts": False, "copilot_blocked": True}, room=10, **kw)
    assert [c["number"] for c in got] == [1, 3, 8] and skipped["draft"] == 1 and skipped["copilot"] == 0
    # the hourly limit: the most urgent level first, then the most recently updated
    items2 = [_item(20, rank=2, updated="2026-11-09T00:00:00Z"), _item(21, rank=0), _item(22, rank=2, updated="2026-11-10T00:00:00Z")]
    got, skipped = auto_review.pick(items2, conf, room=2, owner=OWNER, reviewed={}, queued_heads={}, busy=set())
    assert [c["number"] for c in got] == [21, 22] and skipped["limit"] == 1
    assert auto_review.pick(items2, conf, room=0, owner=OWNER, reviewed={}, queued_heads={}, busy=set())[0] == []


def test_auto_review_settings_are_validated():
    assert auto_review.settings(None) == {"enabled": True, "drafts": True, "copilot_blocked": False, "per_hour": 6}
    assert auto_review.settings({"enabled": "yes", "per_hour": 0, "drafts": False}) == {**auto_review.DEFAULTS, "drafts": False}
    assert auto_review.clean({"per_hour": 3}, {"enabled": False})["enabled"] is False
    for bad in ({"per_hour": 0}, {"per_hour": 61}, {"per_hour": "3"}, {"per_hour": True}, {"enabled": 1}, {"nope": True}, []):
        try:
            auto_review.clean(bad)
        except ApiError as exc:
            assert exc.code == "INVALID_AUTO_REVIEW"
        else:
            raise AssertionError(bad)


def queue_node(n, *, head="h1", mine=None, copilot=0, draft=False, title=None):
    p = pr(n, user=OWNER, draft=draft)
    p.update(headRefOid=head, title=title or f"PR {n}", copilot={"totalCount": copilot})
    p["commits"] = {"nodes": [{"commit": {"committedDate": "2026-11-01T00:00:00Z", "statusCheckRollup": {"state": "SUCCESS"}}}]}
    if mine:
        p["mine"] = {"nodes": [{"state": "COMMENTED", "submittedAt": "2026-11-05T00:00:00Z", "commit": {"oid": mine}}]}
    return p


async def _setup(running_app, nodes, threads=None):
    github_hub.reset_cache()
    calls: list = []
    h = await running_app()
    as_github(h, OWNER)
    h.ctx.extra["gh_owner"] = lambda: OWNER
    detail = multi_pr_detail(calls)

    def graphql(q, v):
        if "query ReviewQueue" in q:
            found = list(nodes) if "review-requested" in v["q"] else []
            return {"rateLimit": {"remaining": 4999}, "search": {"issueCount": len(found), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": found}}
        if "query CopilotThreads" in q:
            return {"repository": {f"p{n}": {"reviewThreads": {"nodes": (threads or {}).get(int(n), [])}}
                                   for n in re.findall(r"pullRequest\(number: (\d+)\)", q)}}
        try:
            return detail(q, v)
        except AssertionError:
            return {}
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [
        {"filename": "aten/gemm.cpp", "status": "modified", "additions": 3, "deletions": 1, "patch": "@@ -1,2 +1,4 @@\n-old\n+fast\n+tiled\n+done"}]
    return h


async def _refresh(h):
    github_hub._cache.clear()
    r = await h.api.get("/api/v1/github/reviews")
    assert r.status_code == 200, r.text
    return r.json()


async def test_copilot_blocked_prs_in_the_queue_and_the_pr_tab(running_app, workspace, fake_env):
    nodes = [queue_node(7, copilot=1), queue_node(8, copilot=1), queue_node(9)]
    threads = {7: [thread(P1, url="https://github.com/pytorch/pytorch/pull/7#discussion_r1"), thread(P2)], 8: [thread(P2)]}
    h = await _setup(running_app, nodes, threads)
    q = await _refresh(h)
    by = {p["number"]: p for p in q["items"]}
    assert by[7]["copilot_blocked"] is True and by[7]["copilot_blocking"] == 1 and by[7]["copilot_threads"][0]["text"] == P1
    assert by[8]["copilot_blocked"] is False and by[9]["copilot_blocked"] is False
    assert kv_get(h.ctx, github_hub.copilot_key(OWNER), {})["pytorch/pytorch#7"]["blocking"]
    # a hard rule can use it
    from backend.app import review_priority as rp

    assert rp._match(by[7], {"field": "copilot_blocked", "op": "is", "value": True})
    # the PR tab reads its threads: once the thread is resolved the list follows at once (before the next refresh)
    gh = h.ctx.extra["gh_graphql"]
    resolved = {7: False, 8: True}

    def with_threads(q, v):
        if "query PrThreads" in q:
            return {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": [
                {"id": "T1", "isResolved": resolved[v["number"]], "isOutdated": False, "path": "a.cpp", "line": 3, "subjectType": "LINE",
                 "comments": {"totalCount": 1, "nodes": [{"databaseId": 1, "author": {"login": "copilot-pull-request-reviewer"}, "body": P1, "url": "x"}]}}]}}}}
        return gh(q, v)
    h.ctx.extra["gh_graphql"] = with_threads
    c = (await h.api.get("/api/v1/github/pr/pytorch/pytorch/8/comments")).json()
    assert c["copilot"] == {"blocking": 0, "threads": []}
    c = (await h.api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()
    assert c["copilot"]["blocking"] == 1 and c["copilot"]["threads"][0]["text"] == P1
    resolved[7] = True
    c = (await h.api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()
    assert c["copilot"]["blocking"] == 0
    q = (await h.api.get("/api/v1/github/reviews")).json()
    assert next(p for p in q["items"] if p["number"] == 7)["copilot_blocked"] is False
    q = (await h.api.get("/api/v1/github/reviews")).json()
    assert next(p for p in q["items"] if p["number"] == 7)["copilot_blocked"] is False


async def test_automatic_reviews_through_the_batch_queue(running_app, workspace, fake_env):
    nodes = [queue_node(7), queue_node(8, head="h2", mine="h1"), queue_node(9, draft=True), queue_node(10, copilot=1), queue_node(11, mine="h1")]
    threads = {10: [thread(P1)]}
    h = await _setup(running_app, nodes, threads)
    # tests: off unless asked (the product's default is on)
    q = await _refresh(h)
    assert q["prefs"]["auto_review"] == auto_review.DEFAULTS and q["auto_review"]["active"] is False
    assert batch_review.status()["queued"] == [] and batch_review.status()["started"] == 0
    h.ctx.extra["gh_auto_review"] = True
    await _refresh(h)
    # 7: not reviewed yet; 8: new commits since your review; 9: a draft (drafts on by default); not 10 (waiting for
    # the author: Copilot), not 11 (nothing new)
    await _drain()
    assert batch_review.status()["failed"] == {} and batch_review.status()["auto"] == {}
    states = github_hub.agent_review_states(h.ctx)
    assert {k for k, v in states.items() if v["state"] == "waiting"} == {"pytorch/pytorch#7", "pytorch/pytorch#8", "pytorch/pytorch#9"}
    st = kv_get(h.ctx, auto_review.state_key(OWNER), {})
    assert st["heads"]["pytorch/pytorch#8"]["head"] == "h2" and st["heads"]["pytorch/pytorch#8"]["kind"] == "changed"
    assert st["last"]["skipped"] == {"copilot": 1} and len(st["started"]) == 3
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        prompts = [j.prompt for j in s.query(Job).all()]
    assert sum("fenced block tagged waw-review" in p for p in prompts) == 3
    # the same heads are not reviewed again
    q = await _refresh(h)
    assert batch_review.status()["queued"] == [] and q["auto_review"]["last"]["queued"] == []
    assert [x["pr"] for x in q["auto_review"]["recent"]][:3] and q["auto_review"]["started_last_hour"] == 3
    # 8 changes again: reviewed again, asked to focus on what changed; the hourly limit holds the rest back
    nodes[1]["headRefOid"] = "h3"
    nodes[4]["headRefOid"] = "h9"  # (11: new commits since your review too)
    nodes[4]["commits"]["nodes"][0]["commit"]["committedDate"] = "2026-11-06T00:00:00Z"
    r = await h.api.put("/api/v1/github/prefs", json={"auto_review": {"per_hour": 4}})
    assert r.status_code == 200 and r.json()["auto_review"]["per_hour"] == 4
    q = await _refresh(h)
    assert q["auto_review"]["last"]["queued"] == ["pytorch/pytorch#8"] and q["auto_review"]["last"]["skipped"].get("limit") == 1
    await _drain()
    with h.ctx.db.read() as s:
        assert sum("focus on what changed since that commit" in j.prompt for j in s.query(Job).all()) == 1
    # Copilot-blocked PRs on request; settings checked; turned off: nothing more
    assert (await h.api.put("/api/v1/github/prefs", json={"auto_review": {"per_hour": 0}})).status_code == 400
    assert (await h.api.put("/api/v1/github/prefs", json={"auto_review": {"bogus": True}})).status_code == 400
    r = await h.api.put("/api/v1/github/prefs", json={"auto_review": {"enabled": False, "copilot_blocked": True, "per_hour": 10}})
    assert r.json()["auto_review"] == {"enabled": False, "drafts": True, "copilot_blocked": True, "per_hour": 10}
    await _refresh(h)
    assert batch_review.status()["queued"] == [] and not batch_review._running
    r = await h.api.put("/api/v1/github/prefs", json={"auto_review": {"enabled": True}})  # on again: the list as it is, at once
    assert "pytorch/pytorch#10" in set(batch_review._queue) | set(batch_review._running)
    await _drain()


async def test_automatic_reviews_need_a_wiki(running_app, workspace, fake_env, monkeypatch):
    h = await _setup(running_app, [queue_node(7)])
    h.ctx.extra["gh_auto_review"] = {"pytorch/pytorch#7"}
    monkeypatch.setattr(auto_review, "default_wiki", lambda ctx: None)
    q = await _refresh(h)
    assert q["auto_review"]["last"]["skipped"] == {"no_wiki": 1} and batch_review.status()["queued"] == []
    monkeypatch.undo()
    start = time.monotonic()
    q = await _refresh(h)
    assert q["auto_review"]["last"]["queued"] == ["pytorch/pytorch#7"]
    await _drain()
    assert time.monotonic() - start < 60 and github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]["state"] == "waiting"
    await asyncio.sleep(0)
