"""GitHub review hub: owner-only access, the review queue from a fake GitHub GraphQL API, caching, errors."""

from __future__ import annotations

import re

from backend.app import github_hub
from backend.app import review_priority as rp
from backend.app.errors import ApiError
from backend.app.models import LoginSession
from conftest import fake_conversation


def pr(n, repo="pytorch/pytorch", *, draft=False, ci="SUCCESS", team=None, user="EikanWang"):
    reqs = [{"requestedReviewer": {"__typename": "User", "login": user}}] if user else []
    if team:
        reqs.append({"requestedReviewer": {"__typename": "Team", "slug": team, "name": team}})
    return {"number": n, "title": f"PR {n}", "url": f"https://github.com/{repo}/pull/{n}", "isDraft": draft,
            "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-08T00:00:00Z", "additions": 10, "deletions": 2,
            "changedFiles": 1, "reviewDecision": "REVIEW_REQUIRED", "author": {"login": "someone"},
            "repository": {"nameWithOwner": repo, "isPrivate": repo.endswith("private")},
            "labels": {"nodes": [{"name": "xpu", "color": "ff0000"}]},
            "reviewRequests": {"nodes": reqs},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": ci} if ci else None}}]}}


def fake_github(pages, calls):
    def graphql(query, variables):
        if "MentionWho" in query:  # who mentioned you (not counted: `calls` are the searches)
            return {"repository": {}}
        calls.append(variables)
        i = 0 if variables.get("after") is None else int(variables["after"])
        nodes, more = pages[i], i + 1 < len(pages)
        return {"rateLimit": {"remaining": 4999}, "search": {"issueCount": sum(len(p) for p in pages),
                "pageInfo": {"hasNextPage": more, "endCursor": str(i + 1) if more else None}, "nodes": nodes}}
    return graphql


def as_github(h, login):
    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = f"github:{login}"


async def test_review_queue_owner_only_paginated_and_cached(running_app):
    github_hub.reset_cache()
    calls: list = []
    h = await running_app()
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_github([[pr(1), pr(2, draft=True, ci="FAILURE")], [pr(3, "intel/torch-xpu-ops", team="xpu-reviewers", user=None)]], calls)
    api = h.api
    # token login: no access to the queue (it can include private repos)
    st = (await api.get("/api/v1/github/hub")).json()
    assert st == {"available": False, "owner": "EikanWang", "reason": "not_owner"}
    assert (await api.get("/api/v1/github/reviews")).json()["error"]["code"] == "NOT_GITHUB_OWNER"
    as_github(h, "someone-else")
    assert (await api.get("/api/v1/github/reviews")).status_code == 403
    # the owner, signed in with GitHub (login compared case-insensitively)
    as_github(h, "eikanwang")
    assert (await api.get("/api/v1/github/hub")).json()["available"] is True
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["total"] == 3 and len(r["items"]) == 3 and r["truncated"] is False and r["refreshing"] is False
    assert len(calls) == 6 and calls[0]["q"].startswith("is:pr is:open")
    by = {i["number"]: i for i in r["items"]}
    assert by[1]["requested"] == "you" and by[1]["ci"] == "SUCCESS" and by[1]["labels"][0]["name"] == "xpu"
    assert by[2]["draft"] is True and by[2]["ci"] == "FAILURE"
    assert by[3]["requested"] == "team" and by[3]["teams"] == ["xpu-reviewers"] and by[3]["repo"] == "intel/torch-xpu-ops"
    # cached: no new GitHub call; a refresh right after is also served from the cache (search quota)
    assert (await api.get("/api/v1/github/reviews")).json()["refreshing"] is False
    assert (await api.get("/api/v1/github/reviews?refresh=true")).json()["refreshing"] is False
    assert len(calls) == 6
    # an old result is returned at once while a fresh one loads in the background
    import asyncio

    owner = "EikanWang"
    ts, data = github_hub._cache[owner]
    github_hub._cache[owner] = (ts - 1000, data)
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["refreshing"] is True and len(r["items"]) == 3 and r["age_seconds"] >= 1000
    await asyncio.wait_for(github_hub._tasks[owner], 5)
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["refreshing"] is False and r["age_seconds"] < 5 and len(calls) == 12

    # a restart (nothing in memory): the list saved by the last refresh is shown at once while a new one loads
    github_hub._cache.clear()
    github_hub._restored.clear()
    from backend.app.kv import kv_get, kv_put

    saved = kv_get(h.ctx, github_hub.saved_key(owner), None)
    kv_put(h.ctx, github_hub.saved_key(owner), {**saved, "at": saved["at"] - 3600})
    gate = asyncio.Event()
    slow = h.ctx.extra["gh_graphql"]

    def held(q, v):
        while not gate.is_set():
            import time

            time.sleep(0.01)
        return slow(q, v)

    h.ctx.extra["gh_graphql"] = held
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["refreshing"] is True and len(r["items"]) == 3 and r["age_seconds"] >= 3600 and len(calls) == 12
    gate.set()
    await asyncio.wait_for(github_hub._tasks[owner], 5)
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["refreshing"] is False and r["age_seconds"] < 5 and len(calls) == 18
    assert kv_get(h.ctx, github_hub.saved_key(owner), None)["at"] > saved["at"]  # (saved again)
    # dropped later (after an action on a PR): fetched again, waiting for it, as before
    github_hub._cache.clear()
    assert (await api.get("/api/v1/github/reviews")).json()["refreshing"] is False and len(calls) == 24
    # another account's list is never shown
    github_hub._cache.clear()
    github_hub._restored.clear()
    assert github_hub._restore(h.ctx, "someone-else") is False


def _who(diffs=(), body=None, author="rajfirke", comments=(), reviews=(), total=None):
    edits = [{"diff": d, "editor": {"__typename": "Bot" if e.endswith("bot") else "User", "login": e}} for e, d in diffs]
    user = lambda login: {"__typename": "Bot" if login.endswith("bot") else "User", "login": login}  # noqa: E731
    return {"body": body if body is not None else (diffs[-1][1] if diffs else ""), "author": user(author),
            "userContentEdits": {"totalCount": total if total is not None else len(edits), "nodes": list(reversed(edits))},
            "comments": {"nodes": [{"body": t, "author": user(a)} for a, t in comments]},
            "reviews": {"nodes": [{"body": t, "author": user(a), "comments": {"nodes": []}} for a, t in reviews]}}


def test_mention_by_tells_a_person_from_a_bot_cc_line():
    bot_cc = "Fix it\n\ncc @voznesenskym @EikanWang @jgong5"
    # pytorch-bot replaced the author's cc line with the label's subscribers (twice): a bot mention
    node = _who([("rajfirke", "Fix it\n\ncc @ezyang"), ("pytorch-bot", bot_cc), ("rajfirke", "Fix it\n\ncc @ezyang"), ("pytorch-bot", bot_cc)])
    assert github_hub.mention_by(node, "EikanWang") == {"by": "bot"}
    # a person editing the description afterwards only keeps the bot's line: still the bot's
    assert github_hub.mention_by(_who([("rajfirke", "x"), ("pytorch-bot", bot_cc), ("rajfirke", bot_cc + "\nmore")]), "EikanWang") == {"by": "bot"}
    # the author wrote it (never edited: no history), or added it in an edit
    assert github_hub.mention_by(_who(body="@eikanwang please review"), "EikanWang") == {"by": "person", "who": "rajfirke"}
    assert github_hub.mention_by(_who([("rajfirke", "x"), ("alice", "x\ncc @EikanWang")]), "EikanWang") == {"by": "person", "who": "alice"}
    # a comment or review by a person; bots, quotes and other names do not count
    assert github_hub.mention_by(_who(body=bot_cc, author="pytorch-bot", comments=[("pytorchmergebot", "@EikanWang merged")]), "EikanWang") == {"by": "bot"}
    assert github_hub.mention_by(_who(body="x", comments=[("bob", "> cc @EikanWang"), ("bob", "@EikanWang2 hi")]), "EikanWang") == {"by": "bot"}
    assert github_hub.mention_by(_who(body="x", reviews=[("bob", "@EikanWang thoughts?")]), "EikanWang") == {"by": "person", "who": "bob"}


def test_mention_by_ghstack_bringing_back_the_bot_cc_line():
    # pytorch/pytorch#203717: ghstack rewrites the description on each push, dropping pytorch-bot's cc line; a later
    # push by the author brings the same line back — still the bot's
    bot_cc = "cc @voznesenskym @penguinwu @EikanWang @jgong5"
    stack = "Stack from ghstack:\n* #2\n* __->__ #1\n\nFix it"
    hist = [("mlazos", stack), ("pytorch-bot", f"{stack}\n\n{bot_cc}"), ("mlazos", stack + " v2"), ("pytorch-bot", f"{stack} v2\n\n{bot_cc}"),
            ("mlazos", f"{stack} v3\n\n{bot_cc}"), ("mlazos", stack + " v4"), ("mlazos", f"{stack} v5\n\n{bot_cc}"), ("mlazos", f"{stack} v6\n\n{bot_cc}")]
    assert github_hub.mention_by(_who(hist), "EikanWang") == {"by": "bot"}
    # the bot rewrote its line when the labels changed; an older one of its lines coming back is still the bot's
    assert github_hub.mention_by(_who([*hist, ("pytorch-bot", f"{stack} v6\n\ncc @EikanWang @other"), ("mlazos", f"{stack} v7\n\n  {bot_cc} ")]),
                                 "EikanWang") == {"by": "bot"}
    # the author really mentions you: a line of their own, or their own cc line
    assert github_hub.mention_by(_who([*hist, ("mlazos", f"{stack} v7\n\n{bot_cc}\n\n@EikanWang could you check the XPU part?")]),
                                 "EikanWang") == {"by": "person", "who": "mlazos"}
    assert github_hub.mention_by(_who([("mlazos", stack), ("pytorch-bot", f"{stack}\n\n{bot_cc}"), ("mlazos", f"{stack}\n\ncc @EikanWang")]),
                                 "EikanWang") == {"by": "person", "who": "mlazos"}
    # older versions not read: the first one read counts as new (a person's line is shown, as before)
    assert github_hub.mention_by(_who([("mlazos", f"{stack}\n\n@EikanWang ptal")], total=60), "EikanWang") == {"by": "person", "who": "mlazos"}


def test_mention_answers_from_older_rules_are_worked_out_again():
    p = {"repo": "pytorch/pytorch", "number": 7, "mentioned": True, "review_requested": False, "updated_at": "t1"}
    node = _who([("mlazos", "x"), ("pytorch-bot", "x\ncc @EikanWang"), ("mlazos", "y"), ("mlazos", "y\ncc @EikanWang")])
    calls: list = []

    def graphql(query, variables):
        calls.append(query)
        return {"repository": {"p7": node}}

    old = {"pytorch/pytorch#7": {"by": "person", "who": "mlazos", "updated_at": "t1"}}  # kept before MENTION_RULES
    out = github_hub.classify_mentions(graphql, "EikanWang", [dict(p)], old)
    assert len(calls) == 1 and out["pytorch/pytorch#7"]["by"] == "bot"
    # an answer from the current rules is reused while the PR has not changed
    item = dict(p)
    github_hub.classify_mentions(graphql, "EikanWang", [item], out)
    assert len(calls) == 1 and item["mention_by"] == "bot"


def test_who_mentioned_you_also_in_review_requests_for_the_priority_rules():
    # a review asked by someone else, and two people @-mention you (a bot's cc line and your own text do not count)
    p = {"repo": "pytorch/pytorch", "number": 8, "mentioned": True, "review_requested": True, "updated_at": "t1"}
    node = _who(body="x", author="alice", comments=[("pytorch-bot", "cc @EikanWang"), ("bob", "@EikanWang ptal"), ("EikanWang", "@EikanWang note"),
                                                    ("carol", "cc @eikanwang"), ("bob", "@EikanWang again")])
    item = dict(p)
    github_hub.classify_mentions(lambda q, v: {"repository": {"p8": node}}, "EikanWang", [item], {})
    assert item["mentioned_by"] == ["bob", "carol"] and "mention_by" not in item  # (asked for your review: not a "mention only" PR)
    prefs = rp.normalize({**github_hub.DEFAULT_PREFS, "priority_meta": False,
                          "priority_rules": [{"id": "m", "enabled": True, "level": "P1", "conditions": [{"field": "mentioned_by", "op": "in", "value": ["Carol"]}]}]})
    assert rp.hard_level(item, prefs)[0] == "P1"


async def test_review_queue_keeps_bot_cc_mentions_apart(running_app):
    github_hub.reset_cache()
    who_calls: list = []
    who = {5: _who([("rajfirke", "x"), ("pytorch-bot", "x\ncc @EikanWang")]), 6: _who(body="@EikanWang can you look?", author="alice")}

    def graphql(query, variables):
        if "MentionWho" in query:
            who_calls.append(query)
            nums = [n for n in who if f"pullRequest(number: {n})" in query]
            return {"repository": {f"p{n}": who[n] for n in nums}}
        if "mentions:@me" in (variables.get("q") or ""):
            nodes = [pr(1), pr(5, user=None), pr(6, user=None)]
        elif "in:comments" in (variables.get("q") or ""):
            nodes = []
        else:
            nodes = [pr(1)]
        return {"search": {"issueCount": len(nodes), "pageInfo": {"hasNextPage": False}, "nodes": nodes}}

    h = await running_app()
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = graphql
    as_github(h, "EikanWang")
    r = (await h.api.get("/api/v1/github/reviews")).json()
    assert sorted(p["number"] for p in r["items"]) == [1, 6]
    by = {p["number"]: p for p in r["items"]}
    assert by[6]["mention_by"] == "person" and by[6]["mention_who"] == "alice" and "mention_by" not in by[1]
    assert [p["number"] for p in r["bot_cc"]] == [5] and r["bot_cc"][0]["mention_by"] == "bot"
    assert len(who_calls) == 1
    # the answers are kept: an unchanged PR is not read again
    github_hub.reset_cache()
    await h.api.get("/api/v1/github/reviews")
    assert len(who_calls) == 1


def test_review_queue_survives_github_timing_out_on_the_mention_search():
    from backend.app import gh_limits
    from backend.app.gh_limits import GhResult

    sizes = []

    def graphql(query, variables):
        if "mentions:@me" in variables["q"] or "in:comments" in variables["q"]:
            sizes.append(variables["n"])
            gh_limits.raise_for(GhResult(1, "", "unexpected end of JSON input", 504))  # GitHub's empty 504
        nodes = [pr(1)]
        return {"search": {"issueCount": 1, "pageInfo": {"hasNextPage": False}, "nodes": nodes}}

    data = github_hub.fetch_queue(graphql, "EikanWang")
    assert [p["number"] for p in data["items"]] == [1] and "timing out" in data["note"] and data["truncated"]
    assert sizes[:3] == [40, 20, 10]  # smaller pages first


def test_review_queue_includes_mentions_and_deduplicates_requests():
    calls = []

    def graphql(query, variables):
        calls.append(variables)
        if "mentions:@me" in variables["q"] or "in:comments" in variables["q"]:
            closed = {**pr(4, user=None), "state": "CLOSED"}
            nodes = [pr(2), pr(3, user=None), closed]
        else:
            nodes = [pr(1), pr(2)]
        return {"search": {"issueCount": len(nodes), "pageInfo": {"hasNextPage": False}, "nodes": nodes}}

    data = github_hub.fetch_queue(graphql, "EikanWang")
    items = {item["number"]: item for item in data["items"]}
    assert set(items) == {1, 2, 3}
    assert items[1]["review_requested"] and not items[1]["mentioned"]
    assert items[2]["review_requested"] and items[2]["mentioned"]
    assert not items[3]["review_requested"] and items[3]["mentioned"]
    assert items[3]["requested"] is None
    assert len(calls) == 3


def test_saml_protected_prs_are_hidden_with_an_explanation():
    def graphql(q, v):
        return {"search": {"issueCount": 2, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [pr(1), None]},
                "_errors": [{"type": "FORBIDDEN", "message": "Resource protected by organization SAML enforcement."}]}

    d = github_hub.fetch_queue(graphql, "EikanWang")
    assert len(d["items"]) == 1 and d["hidden"] == 3 and "SAML" in d["note"] and d["truncated"] is False


def test_busy_github_is_retried_with_smaller_pages():
    calls: list = []

    def graphql(q, v):
        calls.append(v["n"])
        if v["n"] > 20:
            raise ApiError(502, "GH_BUSY", "GitHub took too long")
        return {"search": {"issueCount": 1, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [pr(1)]}}

    d = github_hub.fetch_queue(graphql, "EikanWang")
    assert len(d["items"]) == 1 and calls == [40, 20, 40, 20, 40, 20]


async def test_review_queue_errors_are_reported(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"

    def limited(q, v):
        raise ApiError(429, "GH_RATE_LIMITED", "GitHub's rate limit is reached; try again in a minute")

    h.ctx.extra["gh_graphql"] = limited
    r = await h.api.get("/api/v1/github/reviews")
    assert r.status_code == 429 and r.json()["error"]["code"] == "GH_RATE_LIMITED"
    # gh missing / logged out: the hub reports it, nothing to show
    h.ctx.extra["gh_owner"] = lambda: ""
    assert (await h.api.get("/api/v1/github/hub")).json() == {"available": False, "owner": None, "reason": "gh_unavailable"}
    assert (await h.api.get("/api/v1/github/reviews")).json()["error"]["code"] == "GH_UNAVAILABLE"


def test_gh_errors_are_classified(monkeypatch):
    import subprocess

    class P:
        def __init__(self, err):
            self.returncode, self.stdout, self.stderr = 1, "", err

    monkeypatch.setattr(github_hub.shutil, "which", lambda n: "/usr/bin/gh")
    for err, code in [("API rate limit exceeded for user", "GH_RATE_LIMITED"), ("HTTP 401: Bad credentials", "GH_AUTH"), ("<html>... oauth ...</html> HTTP 502", "GH_BUSY"),
                      ("dial tcp: could not resolve host api.github.com", "GH_UNREACHABLE"), ("something else", "GH_ERROR")]:
        monkeypatch.setattr(subprocess, "run", lambda *a, _e=err, **k: P(_e))
        try:
            github_hub._run_gh(["api", "x"])
        except ApiError as e:
            assert e.code == code, (err, e.code)
        else:
            raise AssertionError("no error")


def fake_pr_detail(calls, gh=None):
    """Fake GitHub GraphQL for one PR. `gh` (optional dict) holds threads/conversation/viewed state and records
    mutations, so review features can be checked end to end."""
    gh = gh if gh is not None else {}
    gh.setdefault("viewed", {})
    gh.setdefault("threads", [])
    gh.setdefault("conversation", {"reviews": [], "comments": [], "pending": []})
    gh.setdefault("mutations", [])

    def graphql(q, v):
        calls.append(v)
        if q.lstrip().startswith("mutation"):
            name = q.split()[1].split("(")[0]
            gh["mutations"].append((name, v))
            if gh.get("refuse") == name:
                return {name and "x": None, "_errors": [{"message": "Line could not be resolved"}]}
            key = {"MarkViewed": "markFileAsViewed", "MarkUnviewed": "unmarkFileAsViewed", "Resolve": "resolveReviewThread",
                   "Unresolve": "unresolveReviewThread", "AddReview": "addPullRequestReview", "AddThread": "addPullRequestReviewThread",
                   "Submit": "submitPullRequestReview", "DeleteReview": "deletePullRequestReview",
                   "MarkReady": "markPullRequestReadyForReview", "ToDraft": "convertPullRequestToDraft"}[name]
            if name in ("MarkViewed", "MarkUnviewed"):
                gh["viewed"][v["path"]] = "VIEWED" if name == "MarkViewed" else "UNVIEWED"
            res = {"AddReview": {"pullRequestReview": {"id": "PRR_new"}}, "Submit": {"pullRequestReview": {"url": "https://github.com/pytorch/pytorch/pull/7#pullrequestreview-1"}},
                   "Resolve": {"thread": {"id": v.get("id"), "isResolved": True}}, "Unresolve": {"thread": {"id": v.get("id"), "isResolved": False}}}.get(name, {"clientMutationId": None, "thread": {"id": "T"}})
            return {key: res}
        if "query PrFiles" in q:
            return {"repository": {"pullRequest": {"files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": k, "viewerViewedState": x} for k, x in gh["viewed"].items()]}}}}
        if "query PrThreads" in q:
            return {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": False}, "nodes": gh["threads"]}}}}
        if "query PrConversation" in q or "query PrTimeline" in q:
            return fake_conversation(gh["conversation"], q, v)
        if "query PrDetail" in q:
            return {"repository": {"nameWithOwner": "pytorch/pytorch", "isPrivate": False, "pullRequest": {
                "id": "PR_node7", "number": 7, "title": "[xpu] Faster GEMM", "url": "https://github.com/pytorch/pytorch/pull/7", "body": "Speeds up **GEMM**.",
                "state": "OPEN", "isDraft": False, "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-08T00:00:00Z", "mergeable": "MERGEABLE",
                "mergeStateStatus": "BLOCKED", "allCommits": {"totalCount": 2}, "authorAssociation": "CONTRIBUTOR",
                "additions": 3, "deletions": 1, "changedFiles": 2, "baseRefName": "main", "headRefName": "gemm", "reviewDecision": "REVIEW_REQUIRED",
                "author": {"__typename": "User", "login": "alice", "avatarUrl": "https://avatars.example/alice"}, "labels": {"nodes": [{"name": "module: xpu", "color": "0e8a16"}]},
                "latestReviews": {"nodes": [{"author": {"login": "bob"}, "state": "APPROVED", "submittedAt": "2026-11-07T00:00:00Z", "url": "u"}]},
                "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": "EikanWang"}}]},
                "commits": {"nodes": [{"commit": {"oid": "abc", "statusCheckRollup": {"state": "FAILURE", "contexts": {"nodes": [
                    {"__typename": "CheckRun", "name": "lint", "conclusion": "SUCCESS", "status": "COMPLETED", "detailsUrl": "x"},
                    {"__typename": "CheckRun", "name": "xpu-test", "conclusion": "FAILURE", "status": "COMPLETED", "detailsUrl": "y"}]}}}}]},
            }}}
        raise AssertionError(q[:60])
    return graphql


async def test_pull_request_tab_wiki_mapping_and_discussion(running_app, workspace, fake_env):
    github_hub.reset_cache()
    calls: list = []
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail(calls)
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [
        {"filename": "aten/gemm.cpp", "status": "modified", "additions": 3, "deletions": 1, "patch": "@@ -1,2 +1,4 @@\n-old\n+fast\n+tiled\n+done"},
        {"filename": "model.bin", "status": "added", "additions": 0, "deletions": 0, "patch": None}]
    api = h.api
    r = (await api.get("/api/v1/github/pr/pytorch/pytorch/7")).json()
    assert r["pr"]["title"] == "[xpu] Faster GEMM" and r["pr"]["ci"] == "FAILURE" and r["pr"]["checks"][0]["name"] == "xpu-test"  # failures first
    assert r["pr"]["reviews"][0]["state"] == "APPROVED" and r["files"][0]["unified"].startswith("--- a/aten/gemm.cpp\n+++ b/aten/gemm.cpp\n@@")
    assert r["files"][1]["binary_or_large"] is True and r["wiki_workspace_id"] is None
    assert r["doc_path"] == ".waw-github/pytorch/pytorch/7.md"
    # choose the wiki for pytorch/pytorch once
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    assert (await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})).status_code == 200
    assert (await api.get("/api/v1/github/pr/pytorch/pytorch/7")).json()["wiki_workspace_id"] == ws
    assert (await api.get("/api/v1/github/repo-wikis")).json()["repos"] == [{"repo": "pytorch/pytorch", "workspace_id": ws}]
    # the PR is a read-only document of that wiki (never a file in it, never in the file tree)
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    assert d["format"] == "markdown" and d["editable"] is False and "+tiled" in d["text"] and "Speeds up **GEMM**." in d["text"]
    assert not (workspace / ".waw-github").exists()
    assert (await api.put(f"/api/v1/documents/{d['document_id']}/content", json={"text": "x", "base_sha256": d["sha256"]})).json()["error"]["code"] == "NOT_EDITABLE"
    # ask about the whole PR, then about selected diff lines; the agent gets the PR and works in the wiki
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"], "question": "Is this safe?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"version_sha256": d["sha256"], "question": "why tiled?",
                       "quote": "+fast\n+tiled", "target": {"kind": "text", "label": "aten/gemm.cpp"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        prompts = [j.prompt for j in s.query(Job).order_by(Job.created_at).all()]
    assert "review the GitHub pull request pytorch/pytorch#7: [xpu] Faster GEMM" in prompts[0] and "+tiled" in prompts[0]
    assert f"working directory is the user's wiki ({workspace.resolve()})" in prompts[0] and "never comment on, approve, push" in prompts[0]
    assert "lines of aten/gemm.cpp" in prompts[1] and "<<<SELECTED_PASSAGE\n+fast\n+tiled" in prompts[1]
    recent = (await api.get("/api/v1/recent")).json()["items"]
    assert any(i["path"] == ".waw-github/pytorch/pytorch/7.md" for i in recent)
    # a token login can reach none of it: the PR document, its discussions, Recent, the mapping
    as_github(h, "")
    with h.ctx.db.write() as s:
        from backend.app.models import LoginSession

        for row in s.query(LoginSession).all():
            row.identity = "token"
    assert (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).status_code == 403
    assert (await api.get(f"/api/v1/documents/{d['document_id']}/threads")).status_code == 403
    assert not any(i["path"].startswith(".waw-github/") for i in (await api.get("/api/v1/recent")).json()["items"])
    assert (await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})).status_code == 403
    assert (await api.get("/api/v1/github/pr/pytorch/pytorch/7")).status_code == 403
    assert (await api.get("/api/v1/github/pr/..%2Fx/y/1")).status_code in (400, 403, 404)


async def test_pr_review_threads_conversation_viewed_drafts_and_publish(running_app, settings):
    github_hub.reset_cache()
    calls: list = []
    gh = {"viewed": {"a.cpp": "DISMISSED", "b.md": "UNVIEWED"},
          "threads": [
              {"id": "PRRT_t1", "isResolved": False, "isOutdated": False, "path": "a.cpp", "line": 1, "originalLine": 1, "startLine": None,
               "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "LINE", "resolvedBy": None,
               "comments": {"totalCount": 2, "nodes": [{"databaseId": 11, "author": {"login": "bob"}, "body": "why?", "createdAt": "2026-11-07T00:00:00Z", "url": "u", "diffHunk": "@@ -1 +1 @@\n-x\n+y"},
                                                        {"databaseId": 12, "author": {"login": "alice"}, "body": "because", "createdAt": "2026-11-07T01:00:00Z", "url": "u2", "diffHunk": "@@"}]}},
              {"id": "PRRT_t2", "isResolved": True, "isOutdated": True, "path": "a.cpp", "line": None, "originalLine": 5, "startLine": None,
               "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "LINE", "resolvedBy": {"login": "bob"},
               "comments": {"totalCount": 1, "nodes": [{"databaseId": 13, "author": {"login": "bob"}, "body": "old", "createdAt": "2026-11-06T00:00:00Z", "url": "u3", "diffHunk": "@@"}]}},
              {"id": "PRRT_t3", "isResolved": False, "isOutdated": False, "path": "b.md", "line": None, "originalLine": None, "startLine": None,
               "diffSide": "RIGHT", "startDiffSide": None, "subjectType": "FILE", "resolvedBy": None,
               "comments": {"totalCount": 1, "nodes": [{"databaseId": 14, "author": {"login": "carol"}, "body": "rename this file", "createdAt": "2026-11-08T00:00:00Z", "url": "u4", "diffHunk": None}]}}],
          "conversation": {"reviews": [{"databaseId": 21, "author": {"login": "bob"}, "state": "CHANGES_REQUESTED", "body": "Needs tests", "submittedAt": "2026-11-07T02:00:00Z", "url": "r",
                                        "comments": {"totalCount": 1, "nodes": [{"databaseId": 11, "path": "a.cpp", "line": 1, "originalLine": 1, "body": "why?", "diffHunk": "@@ -1 +1 @@\n-x\n+y", "outdated": False, "url": "u", "replyTo": None}]}}],
                           "comments": [{"databaseId": 31, "author": {"login": "pytorch-bot"}, "body": "CI started", "createdAt": "2026-11-06T00:00:00Z", "url": "c"}],
                           "pending": []}}
    sent: list = []
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail(calls, gh)
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "a.cpp", "status": "modified", "additions": 1, "deletions": 1, "patch": "@@ -1 +1 @@\n-x\n+y"},
                                                  {"filename": "b.md", "status": "added", "additions": 1, "deletions": 0, "patch": "@@ -0,0 +1 @@\n+hi"}]

    def rest(method, path, body=None):
        sent.append((method, path, body))
        if path.endswith("/replies"):
            return {"id": 15, "body": body["body"], "user": {"login": "EikanWang"}}
        if path.endswith("/issues/7/comments"):
            return {"id": 32, "body": body["body"], "user": {"login": "EikanWang"}, "html_url": "c2", "created_at": "2026-11-09T00:00:00Z"}
        raise AssertionError(path)

    h.ctx.extra["gh_rest"] = rest
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    files = {f["path"]: f for f in (await api.get(base)).json()["files"]}
    assert files["a.cpp"]["viewed"] == "DISMISSED" and files["b.md"]["viewed"] == "UNVIEWED"  # viewed state from GitHub
    c = (await api.get(f"{base}/comments")).json()
    t = {x["id"]: x for x in c["threads"]}
    assert [m["author"] for m in t["PRRT_t1"]["comments"]] == ["bob", "alice"] and t["PRRT_t1"]["resolved"] is False and t["PRRT_t1"]["diff_hunk"].startswith("@@")
    assert t["PRRT_t2"]["resolved"] is True and t["PRRT_t2"]["outdated"] is True and t["PRRT_t2"]["resolved_by"] == "bob"
    assert t["PRRT_t3"]["subject"] == "FILE" and t["PRRT_t3"]["path"] == "b.md"
    assert [x["kind"] for x in c["conversation"]] == ["comment", "review"] and c["conversation"][1]["state"] == "CHANGES_REQUESTED"
    # a review's line comments are part of it in the conversation (like GitHub), with their code
    lc = c["conversation"][1]["comments"]
    assert lc == [{"id": 11, "path": "a.cpp", "line": 1, "outdated": False, "body": "why?", "url": "u", "reply": False, "reply_to": None, "author": "bob", "avatar": None, "created_at": "2026-11-07T02:00:00Z", "hunk": "@@ -1 +1 @@\n-x\n+y"}]
    assert c["pending_on_github"] is None and c["drafts"] == []
    # the agent gets the discussion with the PR
    disc = (settings.snapshots_dir / "github" / "pytorch" / "pytorch" / "7.discussion.md").read_text()
    assert "bob (review: changes requested): Needs tests" in disc and "b.md [" not in disc and "rename this file" in disc and "[resolved, outdated]" in disc
    # viewed, resolve, general comment, reply — straight to GitHub
    assert (await api.put(f"{base}/viewed", json={"path": "a.cpp", "viewed": True})).json()["viewed"] == "VIEWED"
    assert ("MarkViewed", {"pr": "PR_node7", "path": "a.cpp"}) in gh["mutations"]
    assert (await api.put(f"{base}/viewed", json={"path": "a.cpp", "viewed": False})).json()["viewed"] == "UNVIEWED"
    assert (await api.post(f"{base}/threads/PRRT_t1/resolve", json={"resolved": True})).json()["resolved"] is True
    assert (await api.post(f"{base}/threads/PRRT_t2/resolve", json={"resolved": False})).json()["resolved"] is False
    assert (await api.post(f"{base}/threads/bad%20id/resolve", json={"resolved": True})).status_code == 400
    cm = (await api.post(f"{base}/conversation", json={"body": "LGTM overall"})).json()
    assert cm["author"] == "EikanWang" and sent[-1][1] == "repos/pytorch/pytorch/issues/7/comments"
    assert (await api.post(f"{base}/comments/11/reply", json={"body": "agreed"})).status_code == 201
    # drafts: line, range from the old side, whole file
    d1 = (await api.post(f"{base}/drafts", json={"path": "a.cpp", "side": "RIGHT", "line": 1, "line_text": "y", "body": "nit: name"})).json()
    await api.post(f"{base}/drafts", json={"path": "a.cpp", "side": "RIGHT", "line": 1, "start_side": "LEFT", "start_line": 1, "body": "range"})
    fd = (await api.post(f"{base}/drafts", json={"path": "b.md", "subject": "file", "body": "add a license header"})).json()
    assert fd["subject"] == "file" and fd["line"] == 0
    assert (await api.post(f"{base}/drafts", json={"path": "a.cpp", "side": "MIDDLE", "line": 1, "body": "x"})).status_code == 400
    assert (await api.patch(f"{base}/drafts/{d1['id']}", json={"body": "nit: rename"})).json()["body"] == "nit: rename"
    assert (await api.post(f"{base}/review", json={"event": "WHATEVER"})).status_code == 400
    # GitHub refusing a comment: the unfinished review is deleted there, drafts stay here
    gh["refuse"] = "AddThread"
    r = await api.post(f"{base}/review", json={"event": "COMMENT"})
    assert r.status_code == 502 and "could not be resolved" in r.json()["error"]["message"] and "(comment on a.cpp line 1)" in r.json()["error"]["message"]
    assert gh["mutations"][-1][0] == "DeleteReview"
    assert len((await api.get(f"{base}/comments")).json()["drafts"]) == 3
    gh.pop("refuse")
    gh["mutations"].clear()
    r = (await api.post(f"{base}/review", json={"event": "REQUEST_CHANGES", "body": "Please fix"})).json()
    assert r["published"] == 3 and r["url"].endswith("pullrequestreview-1")
    names = [m[0] for m in gh["mutations"]]
    assert names == ["AddReview", "AddThread", "AddThread", "AddThread", "Submit"]
    assert gh["mutations"][0][1]["commit"] == "abc"  # the diff the user saw
    th = [m[1] for m in gh["mutations"] if m[0] == "AddThread"]
    assert th[0] == {"review": "PRR_new", "path": "a.cpp", "body": "nit: rename", "line": 1, "side": "RIGHT", "subject": "LINE"}
    assert th[1]["startLine"] == 1 and th[1]["startSide"] == "LEFT"
    assert th[2] == {"review": "PRR_new", "path": "b.md", "body": "add a license header", "subject": "FILE"}
    assert gh["mutations"][-1][1] == {"review": "PRR_new", "event": "REQUEST_CHANGES", "body": "Please fix"}
    assert (await api.get(f"{base}/comments")).json()["drafts"] == []
    # a pending review started on github.com is reused (and announced)
    gh["conversation"]["pending"] = [{"id": "PRR_web", "comments": {"totalCount": 2}}]
    assert (await api.get(f"{base}/comments")).json()["pending_on_github"] == 2
    gh["mutations"].clear()
    r = (await api.post(f"{base}/review", json={"event": "COMMENT"})).json()
    assert r["from_github"] == 2 and [m[0] for m in gh["mutations"]] == ["Submit"] and gh["mutations"][0][1]["review"] == "PRR_web"
    # owner only
    from backend.app.models import LoginSession

    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = "token"
    assert (await api.get(f"{base}/comments")).status_code == 403
    assert (await api.put(f"{base}/viewed", json={"path": "a.cpp", "viewed": True})).status_code == 403
    assert (await api.post(f"{base}/review", json={"event": "APPROVE"})).status_code == 403


def _ev(t, at, actor="alice", **kw):
    return {"__typename": t, "createdAt": at, "actor": {"__typename": "Bot" if actor.endswith("-bot") else "User", "login": actor, "avatarUrl": f"https://a/{actor}"}, **kw}


def _commit(sha, msg, at, login="alice", ci="SUCCESS"):
    return {"__typename": "PullRequestCommit", "commit": {"oid": sha * 8, "abbreviatedOid": sha, "messageHeadline": msg, "committedDate": at,
                                                         "url": f"https://github.com/pytorch/pytorch/commit/{sha}", "statusCheckRollup": {"state": ci},
                                                         "author": {"name": login.title(), "avatarUrl": None, "user": {"login": login}}}}


def test_timeline_items_like_github_conversation():
    """Each timeline node as the Conversation tab shows it; consecutive commits and one person's label changes (and
    review requests) close together become one line; MentionedEvent / pending reviews are not shown."""
    nodes = [
        _commit("aaa1111", "First step", "2026-11-01T00:00:00Z"), _commit("bbb2222", "Second step", "2026-11-01T00:05:00Z", ci="FAILURE"),
        _ev("ReviewRequestedEvent", "2026-11-01T01:00:00Z", requestedReviewer={"__typename": "User", "login": "bob"}),
        _ev("ReviewRequestedEvent", "2026-11-01T01:00:01Z", requestedReviewer={"__typename": "Team", "slug": "xpu-team"}),
        _ev("LabeledEvent", "2026-11-01T01:01:00Z", "pytorch-bot", label={"name": "triaged", "color": "006b75"}),
        _ev("LabeledEvent", "2026-11-01T01:01:01Z", "pytorch-bot", label={"name": "ciflow/xpu", "color": "fbca04"}),
        _ev("UnlabeledEvent", "2026-11-01T01:01:02Z", "pytorch-bot", label={"name": "in progress", "color": "FF8400"}),
        _ev("LabeledEvent", "2026-11-03T00:00:00Z", "pytorch-bot", label={"name": "merged", "color": "0e8a16"}),  # much later: its own line
        {"__typename": "MentionedEvent", "createdAt": "2026-11-01T02:00:00Z"},
        {"__typename": "PullRequestReview", "id": "PRR_p", "databaseId": 1, "state": "PENDING", "author": {"login": "me"}, "body": "", "comments": {"nodes": []}},
        _ev("HeadRefForcePushedEvent", "2026-11-02T00:00:00Z", beforeCommit={"abbreviatedOid": "bbb2222", "url": "u1"}, afterCommit={"abbreviatedOid": "ccc3333", "url": "u2"}, ref={"name": "fix"}),
        _ev("CrossReferencedEvent", "2026-11-02T01:00:00Z", "carol", willCloseTarget=False, isCrossRepository=True,
            source={"__typename": "PullRequest", "number": 5, "title": "Use it", "url": "https://github.com/intel/x/pull/5", "state": "OPEN", "repository": {"nameWithOwner": "intel/x"}}),
        _ev("RenamedTitleEvent", "2026-11-02T02:00:00Z", previousTitle="WIP", currentTitle="[xpu] Faster GEMM"),
        _ev("ReviewDismissedEvent", "2026-11-02T03:00:00Z", "github-actions", dismissalMessage="stale", review={"author": {"login": "bob"}}),
        {"__typename": "IssueComment", "id": "IC_1", "databaseId": 9, "author": {"__typename": "Bot", "login": "pytorch-bot", "avatarUrl": "https://a/b"},
         "authorAssociation": "NONE", "body": "Dr. CI", "createdAt": "2026-11-02T04:00:00Z", "url": "c", "isMinimized": True, "minimizedReason": "OUTDATED"},
        _ev("MergedEvent", "2026-11-04T00:00:00Z", "pytorchmergebot", mergeRefName="main", commit={"abbreviatedOid": "ddd4444", "url": "u3"}),
        _ev("AssignedEvent", "2026-11-04T01:00:00Z", assignee={"__typename": "User", "login": "alice"}),
        _ev("DeployedEvent", "2026-11-04T02:00:00Z"),
    ]
    items = github_hub.timeline_items(nodes)
    kinds = [x["kind"] for x in items]
    assert kinds == ["commits", "review_requested", "labels", "labels", "force_pushed", "cross_referenced", "renamed", "review_dismissed",
                     "comment", "merged", "assigned"]
    c = items[0]
    assert c["author"] == "alice" and [(x["short"], x["message"], x["ci"]) for x in c["commits"]] == [("aaa1111", "First step", "SUCCESS"), ("bbb2222", "Second step", "FAILURE")]
    assert c["commits"][0]["url"].endswith("/commit/aaa1111")
    assert items[1]["people"] == ["bob", "xpu-team"] and items[1]["author"] == "alice" and items[1]["avatar"] == "https://a/alice"
    lb = items[2]
    assert lb["author"] == "pytorch-bot" and lb["bot"] is True and [x["name"] for x in lb["added"]] == ["triaged", "ciflow/xpu"]
    assert lb["removed"] == [{"name": "in progress", "color": "FF8400"}] and items[3]["added"][0]["name"] == "merged"
    assert (items[4]["before"], items[4]["after"], items[4]["ref"]) == ("bbb2222", "ccc3333", "fix")
    assert items[5]["source"] == {"kind": "pr", "repo": "intel/x", "number": 5, "title": "Use it", "url": "https://github.com/intel/x/pull/5", "state": "OPEN", "draft": False}
    assert (items[6]["previous"], items[6]["current"]) == ("WIP", "[xpu] Faster GEMM")
    assert items[7]["reviewer"] == "bob" and items[7]["message"] == "stale"
    assert items[8]["minimized"] == "outdated" and items[8]["bot"] is True and items[8]["association"] == "NONE" and items[8]["id"] == 9
    assert (items[9]["commit"], items[9]["base"]) == ("ddd4444", "main") and items[10]["people"] == ["alice"]


async def test_pr_conversation_timeline_load_more_and_side_column(running_app, settings):
    """The Overview's timeline: the first and the last items with "Load more…" between (pages of the hidden middle
    by cursor), the side column's assignees, milestone, linked issues and participants; the merge box's numbers."""
    github_hub.reset_cache()
    calls: list = []
    events = [_commit(f"{i:07x}", f"commit {i}", f"2026-11-02T{i // 60:02d}:{i % 60:02d}:00Z") for i in range(140)]  # 140 commits: one line…
    for i in range(0, 140, 2):  # …broken by a comment every other commit
        events.append({"__typename": "IssueComment", "id": f"IC_x{i}", "databaseId": 1000 + i, "author": {"login": "bob"}, "authorAssociation": "MEMBER",
                       "body": f"note {i}", "createdAt": f"2026-11-02T{i // 60:02d}:{i % 60:02d}:30Z", "url": None})
    gh = {"conversation": {"reviews": [], "comments": [], "pending": [], "events": events,
                           "assignees": [{"login": "alice", "avatarUrl": "https://a/alice"}], "milestone": {"title": "2.10", "url": "https://m"},
                           "closing": [{"number": 166209, "title": "Muon for 3D", "url": "https://github.com/pytorch/pytorch/issues/166209", "state": "OPEN",
                                        "repository": {"nameWithOwner": "pytorch/pytorch"}}],
                           "participants": [{"login": "alice", "avatarUrl": "https://a/alice"}, {"login": "bob", "avatarUrl": None}]}}
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail(calls, gh)
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    pr = (await api.get(base)).json()["pr"]
    assert (pr["commits"], pr["merge_state"], pr["author_avatar"], pr["author_association"]) == (2, "BLOCKED", "https://avatars.example/alice", "CONTRIBUTOR")
    assert pr["check_counts"] == {"failing": 1, "successful": 1, "skipped": 0, "pending": 0, "total": 2}  # (from the listed checks)
    c = (await api.get(f"{base}/comments")).json()
    tl = c["timeline"]
    more = [x for x in tl if x["kind"] == "more"]
    assert len(more) == 1 and more[0]["count"] == 210 - 30 - 60 == c["older_hidden"]
    i = tl.index(more[0])
    assert sum(len(x.get("commits", [])) + (x["kind"] == "comment") for x in tl[:i]) == 30 and tl[0]["kind"] == "commits"
    assert sum(len(x.get("commits", [])) + (x["kind"] == "comment") for x in tl[i + 1:]) == 60
    assert all(x["kind"] == "comment" for x in c["conversation"]) and len(c["conversation"]) == sum(x["kind"] == "comment" for x in tl)
    assert c["details"] == {"assignees": [{"login": "alice", "avatar": "https://a/alice"}], "milestone": {"title": "2.10", "url": "https://m"},
                            "closing": [{"kind": "issue", "repo": "pytorch/pytorch", "number": 166209, "title": "Muon for 3D",
                                         "url": "https://github.com/pytorch/pytorch/issues/166209", "state": "OPEN", "draft": False}],
                            "participants": {"total": 2, "people": [{"login": "alice", "avatar": "https://a/alice"}, {"login": "bob", "avatar": None}]}}
    # Load more: 60 at a time, up to the last items shown
    p1 = (await api.get(f"{base}/timeline", params={"after": more[0]["after"], "before": more[0]["before"]})).json()
    assert p1["loaded"] == 60 and p1["more"] is True and p1["after"] == "c89"
    p2 = (await api.get(f"{base}/timeline", params={"after": p1["after"], "before": more[0]["before"]})).json()
    assert p2["loaded"] == 60 and p2["more"] is False and p2["after"] is None
    shown = [x["id"] for part in (tl[:i], p1["items"], p2["items"], tl[i + 1:]) for x in part if x["kind"] == "comment"]
    assert shown == [1000 + k for k in range(0, 140, 2)]  # every comment once, in order
    assert (await api.get(f"{base}/timeline", params={"after": "c1;x"})).status_code == 400
    # the agent's copy of the discussion says that the middle is only on GitHub
    disc = (settings.snapshots_dir / "github" / "pytorch" / "pytorch" / "7.discussion.md").read_text()
    assert "(… 120 more items of the conversation in between: only on GitHub)" in disc
    # a short timeline: everything at once
    gh["conversation"]["events"] = events[:5]
    github_hub.reset_cache()
    c = (await api.get(f"{base}/comments")).json()
    assert [x["kind"] for x in c["timeline"]] == ["commits"] and len(c["timeline"][0]["commits"]) == 5 and c["older_hidden"] == 0


def requested_by(p, login, *, company=None, email=None, owner="EikanWang"):
    p["timelineItems"] = {"nodes": [{"actor": {"login": login, "company": company, "email": email},
                                     "requestedReviewer": {"__typename": "User", "login": owner}}]}
    return p


async def test_review_prefs_priority_hidden_and_watched_repos(running_app):
    import asyncio

    github_hub.reset_cache()
    calls: list = []
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    closed = pr(5)
    closed["state"] = "MERGED"
    queue = [requested_by(pr(1), "metaguy", company="@Meta"), requested_by(pr(2), "fbdev", email="x@fb.com"),
             requested_by(pr(3), "chosen"), requested_by(pr(4, "intel/torch-xpu-ops"), "other", company="Intel"), closed]
    watched = [pr(1), pr(9, "intel/torch-xpu-ops", user=None)]  # #1 is already in the queue: not repeated

    def graphql(q, v):
        calls.append(v["q"])
        nodes = watched if "repo:" in v["q"] else queue
        return {"search": {"issueCount": len(nodes), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}

    h.ctx.extra["gh_graphql"] = graphql
    api = h.api
    r = (await api.get("/api/v1/github/reviews")).json()
    by = {i["number"]: i for i in r["items"]}
    assert 5 not in by  # closed / merged meanwhile: dropped
    assert by[1]["priority"] and by[2]["priority"] and not by[3]["priority"] and not by[4]["priority"]
    assert by[1]["requested_by"] == "metaguy" and by[1]["requested_by_company"] == "@Meta"
    assert {k: r["prefs"][k] for k in ("hidden_repos", "watched_repos", "priority_requesters", "priority_meta", "show_approved", "starred", "unstarred")} == \
        {"hidden_repos": [], "watched_repos": [], "priority_requesters": [], "priority_meta": True, "show_approved": False, "starred": [], "unstarred": []}
    assert [lv["id"] for lv in r["prefs"]["priority_levels"]] == ["P0", "P1", "P2", "P3"] and r["prefs"]["priority_default"] == "P2"
    assert r["prefs"]["priority_rules"][0]["conditions"] == [{"field": "requested_by_meta", "op": "is", "value": True}] and r["watched"] == []
    # priority people, no Meta rule; hide a repository; watch one
    assert (await api.put("/api/v1/github/prefs", json={"priority_requesters": ["chosen"], "priority_meta": False})).status_code == 200
    r = (await api.get("/api/v1/github/reviews")).json()
    assert [i["number"] for i in r["items"] if i["priority"]] == [3]
    assert (await api.put("/api/v1/github/prefs", json={"hidden_repos": ["Intel/Torch-XPU-Ops"]})).status_code == 200
    r = (await api.get("/api/v1/github/reviews")).json()
    assert sorted(i["number"] for i in r["items"]) == [1, 2, 3] and r["hidden_count"] == 1
    assert (await api.put("/api/v1/github/prefs", json={"hidden_repos": [], "watched_repos": ["intel/torch-xpu-ops", "pytorch/pytorch"]})).status_code == 200
    await asyncio.wait_for(github_hub._tasks["EikanWang"], 5)
    r = (await api.get("/api/v1/github/reviews")).json()
    assert [(i["number"], i["requested"], i["watched"]) for i in r["watched"]] == [(9, None, True)]
    assert any("repo:intel/torch-xpu-ops" in q for q in calls) and any("repo:pytorch/pytorch" in q for q in calls)
    # stored in the database (kv_settings), validated
    assert (await api.put("/api/v1/github/prefs", json={"watched_repos": ["no-slash"]})).json()["error"]["code"] == "INVALID_REPO"
    assert (await api.put("/api/v1/github/prefs", json={"priority_requesters": ["bad login!"]})).json()["error"]["code"] == "INVALID_LOGIN"
    github_hub.reset_cache()
    assert (await api.get("/api/v1/github/reviews")).json()["prefs"]["watched_repos"] == ["intel/torch-xpu-ops", "pytorch/pytorch"]
    # only the owner
    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = "token"
    assert (await api.put("/api/v1/github/prefs", json={"hidden_repos": []})).status_code == 403


async def test_extra_context_folders_reach_the_agent_prompt(running_app, workspace, tmp_path):
    h = await running_app()
    api = h.api
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    ref = tmp_path / "refs"
    ref.mkdir()
    assert (await api.get(f"/api/v1/agent-context?scope=ws:{ws}")).json() == {"scope": f"ws:{ws}", "dirs": []}
    r = await api.put(f"/api/v1/agent-context?scope=ws:{ws}", json={"dirs": [str(ref), str(ref)]})
    assert r.status_code == 200 and r.json()["dirs"] == [str(ref.resolve())]
    assert (await api.put(f"/api/v1/agent-context?scope=ws:{ws}", json={"dirs": ["relative/x"]})).json()["error"]["code"] == "INVALID_PATH"
    assert (await api.put(f"/api/v1/agent-context?scope=ws:{ws}", json={"dirs": [str(tmp_path / "nope")]})).json()["error"]["code"] == "FOLDER_NOT_FOUND"
    assert (await api.get("/api/v1/agent-context?scope=bad")).json()["error"]["code"] == "INVALID_SCOPE"
    # a repository's folders: only the GitHub owner may set them
    github_hub.reset_cache()
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    assert (await api.put("/api/v1/agent-context?scope=repo:pytorch/pytorch", json={"dirs": [str(ref)]})).status_code == 403
    # a question about a document names the folders
    (workspace / "ctx.md").write_text("# Ctx\n\nSome text here.\n")
    d = (await api.get("/api/v1/documents/open?path=ctx.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"], "question": "Q?"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        prompt = s.query(Job).order_by(Job.created_at.desc()).first().prompt
    assert "Additional reference folders the user added for more accurate answers" in prompt and str(ref.resolve()) in prompt


def test_rate_guard_waits_or_refuses_near_the_limit():
    """(RateGuard is now gh_limits.Limiter, behind the same RATE.before / RATE.status.) A person waiting: a reset that
    is near is waited for, a far one is refused with 429; mutations are spaced out."""
    from backend.app.gh_limits import Bucket, Limiter

    now = [1_000_000.0]
    slept: list = []
    g = Limiter(clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    g.checked = now[0]
    g.buckets[g.key("graphql")] = Bucket(5000, 5000, 0, now[0] + 3000, now[0], "headers")
    g.before("graphql")
    assert slept == [] and g.buckets[g.key("graphql")].remaining == 4999
    g.buckets[g.key("graphql")] = Bucket(5000, 50, 4950, now[0] + 30, now[0], "headers")
    g.before("graphql")  # reset is near: wait for it
    assert slept and 25 < sum(slept) <= 40
    g.buckets[g.key("graphql")] = Bucket(5000, 50, 4950, now[0] + 1800, now[0], "headers")
    try:
        g.before("graphql")
    except ApiError as e:
        assert e.status == 429 and e.code == "GH_RATE_LIMITED"
    else:
        raise AssertionError("not refused")
    slept.clear()
    g.before("core", mutation=True)
    g.before("core", mutation=True)  # mutations are spaced out
    assert slept and slept[-1] > 0.5


async def test_pr_contributors_roles_affiliation_and_details(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    meta = {"login": "mdev", "name": "M Dev", "company": None, "location": None, "bio": None, "websiteUrl": None, "twitterUsername": None,
            "url": "https://github.com/mdev", "avatarUrl": None, "createdAt": None, "organizations": {"nodes": [{"login": "meta-pytorch", "name": None}]},
            "followers": {"totalCount": 1}}
    calls: list = []

    def graphql(q, v):
        calls.append(q)
        assert "email" not in q.split("authors")[0].split("author")[1].split("}")[0]  # needs a token scope gh lacks
        return {"repository": {"pullRequest": {"author": meta, "commits": {"totalCount": 3, "nodes": [
            {"commit": {"authors": {"nodes": [{"name": "M Dev", "email": "m@fb.com", "user": meta}, {"name": "X", "email": "x@intel.com", "user": None}]}}},
            {"commit": {"authors": {"nodes": [{"name": "M Dev", "email": "123+mdev@users.noreply.github.com", "user": meta}]}}},
            {"commit": {"authors": {"nodes": [{"name": "Other", "email": "o@nvidia.com", "user": None}]}}}]}}}}

    rest_calls: list = []
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_rest"] = lambda m, p, b=None: rest_calls.append(p) or {"email": "public@meta.com", "blog": "m.dev", "hireable": True}
    r = (await h.api.get("/api/v1/github/pr/pytorch/pytorch/5/contributors")).json()
    by = {(c["login"] or c["name"]): c for c in r["contributors"]}
    assert list(by) == ["mdev", "Other", "X"] and r["commits_total"] == 3
    assert by["mdev"]["roles"] == ["author", "commit author"] and by["mdev"]["commits"] == 2
    assert by["mdev"]["commit_emails"] == ["m@fb.com"] and by["mdev"]["affiliation"] == ["Meta"]  # noreply hidden
    assert by["X"]["roles"] == ["co-author"] and by["X"]["affiliation"] == ["Intel"] and by["Other"]["affiliation"] == ["NVIDIA"]
    assert rest_calls == [] and by["mdev"]["public_email"] is None
    r = (await h.api.get("/api/v1/github/pr/pytorch/pytorch/5/contributors?details=true")).json()
    mdev = r["contributors"][0]
    assert mdev["public_email"] == "public@meta.com" and mdev["website"] == "m.dev" and rest_calls == ["users/mdev"] and len(calls) == 1  # cached


async def test_agent_review_suggestions_apply_discard_and_publish(running_app, workspace, fake_env):
    github_hub.reset_cache()
    calls: list = []
    gh: dict = {}
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail(calls, gh)
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [
        {"filename": "aten/gemm.cpp", "status": "modified", "additions": 3, "deletions": 1, "patch": "@@ -1,2 +1,4 @@\n-old\n+fast\n+tiled\n+done"}]
    api = h.api
    assert (await api.get("/api/v1/github/pr/pytorch/pytorch/7")).status_code == 200
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Review this pull request.", "pr_review": True})
    assert r.status_code == 201, r.text
    thread_id = r.json()["thread_id"]
    await api.wait_job(r.json()["job_id"])
    from backend.app.models import Job, Message

    with h.ctx.db.read() as s:
        prompt = s.query(Job).order_by(Job.created_at.desc()).first().prompt
    assert "fenced block tagged waw-review" in prompt and "          1 |+fast" in prompt and "    1       |-old" in prompt
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    # the review queue: reviewed by the agent, waiting for you (even before the PR is opened again)
    assert github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]["state"] == "waiting"
    c = (await api.get(f"{base}/comments")).json()
    assert github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"] == {"state": "waiting", "proposed": 2}
    assert c["agent_reviews"][0]["state"] == "done" and c["agent_reviews"][0]["added"] == 2 and "not/in/pr.cpp" in c["agent_reviews"][0]["problem"]
    ds = {x["subject"]: x for x in c["drafts"]}
    line, filec = ds["line"], ds["file"]
    assert line["origin"] == "agent" and line["decision"] == "proposed" and line["thread_id"] == thread_id
    assert (line["path"], line["side"], line["line"], line["line_text"]) == ("aten/gemm.cpp", "RIGHT", 1, "+fast")
    assert filec["body"] == "Line 9999: Agent: consider a test."
    # imported once; the discussion shows a note instead of the JSON
    assert len((await api.get(f"{base}/comments")).json()["drafts"]) == 2
    with h.ctx.db.read() as s:
        msg = s.query(Message).filter_by(thread_id=thread_id, role="agent").one().content
    assert "waw-review" not in msg and "2 suggested comment(s) were added to the diff" in msg
    # nothing undecided is published: apply one, discard the other
    assert (await api.patch(f"{base}/drafts/{line['id']}", json={"decision": "maybe"})).status_code == 400
    assert (await api.patch(f"{base}/drafts/{line['id']}", json={"decision": "accepted"})).json()["decision"] == "accepted"
    assert (await api.patch(f"{base}/drafts/{filec['id']}", json={"decision": "discarded"})).json()["decision"] == "discarded"
    assert "pytorch/pytorch#7" not in github_hub.agent_review_states(h.ctx)  # all decided: no longer waiting
    r = (await api.post(f"{base}/review", json={"event": "COMMENT"})).json()
    assert r["published"] == 1 and r["undecided"] == 0
    threads = [v for n, v in gh["mutations"] if n == "AddThread"]
    assert len(threads) == 1 and threads[0]["body"] == "Agent: is this guard needed?" and threads[0]["line"] == 1
    assert (await api.get(f"{base}/comments")).json()["drafts"] == []


async def test_a_new_agent_review_replaces_undecided_suggestions_and_deleting_agent_comments(running_app):
    from backend.app.models import GithubPrDraft

    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    files = [{"path": "a.py", "unified": "@@ -1,1 +1,3 @@\n-x\n+y\n+z\n+w"}]
    mk = {"r": 0}

    def put(**kw):
        mk["r"] += 1
        d = {"id": f"d{mk['r']}", "repo": "pytorch/pytorch", "number": 9, "path": "a.py", "side": "RIGHT", "line": 1, "body": "b",
             "origin": "agent", "decision": "proposed", "original_body": "b", **kw}
        with h.ctx.db.write() as s:
            s.add(GithubPrDraft(**d))
        return d["id"]

    still_open, resolved, renewed, plain = put(finding="F-open"), put(finding="F-res"), put(finding="F-new"), put()
    applied, edited, mine = put(decision="accepted"), put(body="my words"), put(origin="user", decision="accepted", original_body=None)
    # a later round: F-open is still open and gets no new comment (its earlier one stays), F-res is resolved, F-new is reported again
    rnd = {"findings": [{"id": "F-open", "state": "open"}, {"id": "F-res", "state": "resolved"}, {"id": "F-new", "state": "open"}],
           "previous_round": "R1", "changes": {}, "target_commit": "c" * 40}
    drafts, bad, replaced = github_hub.add_agent_drafts(h.ctx, "pytorch", "pytorch", 9, [{"path": "a.py", "line": 2, "body": "again", "finding": "F-new"}],
                                                        files, rnd, None)
    assert (len(drafts), bad, replaced) == (1, [], 3)
    with h.ctx.db.read() as s:
        ids = {d.id for d in s.query(GithubPrDraft).filter_by(number=9)}
    assert {still_open, applied, edited, mine} <= ids and not ids & {resolved, renewed, plain} and len(ids) == 5
    # an empty review (or one that failed) replaces nothing
    assert github_hub.add_agent_drafts(h.ctx, "pytorch", "pytorch", 9, [], files, None, None)[2] == 0
    # delete agent comments, of one or several PRs: the undecided ones, or all (applied and edited too); yours stay
    other = put(number=10)
    url = "/api/v1/github/agent-comments/delete"
    for bad in ({"prs": [], "scope": "all"}, {"prs": [{"repo": "x", "number": 1}]}, {"prs": [{"repo": "a/b", "number": 1}], "scope": "some"}):
        assert (await h.api.post(url, json=bad)).status_code == 400, bad
    r = await h.api.post(url, json={"prs": [{"repo": "pytorch/pytorch", "number": 9}]})
    assert r.status_code == 200 and r.json() == {"removed": {"pytorch/pytorch#9": 2}, "total": 2}
    with h.ctx.db.read() as s:
        assert {d.id for d in s.query(GithubPrDraft).filter_by(number=9)} == {applied, edited, mine}
    r = await h.api.post(url, json={"prs": [{"repo": "pytorch/pytorch", "number": 9}, {"repo": "pytorch/pytorch", "number": 10}], "scope": "all"})
    assert r.json() == {"removed": {"pytorch/pytorch#9": 2, "pytorch/pytorch#10": 1}, "total": 3}
    with h.ctx.db.read() as s:
        assert {d.id for d in s.query(GithubPrDraft).filter(GithubPrDraft.number.in_([9, 10]))} == {mine} and other
    from backend.app.models import ReviewCase

    with h.ctx.db.read() as s:
        assert s.query(ReviewCase).filter_by(number=9).count() == 0
    as_github(h, "someone-else")
    assert (await h.api.post(url, json={"prs": [{"repo": "pytorch/pytorch", "number": 9}]})).status_code in (401, 403)


async def test_deleting_agent_comments_before_they_are_brought_in(running_app, workspace, fake_env):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([], {})
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [
        {"filename": "aten/gemm.cpp", "status": "modified", "additions": 3, "deletions": 1, "patch": "@@ -1,2 +1,4 @@\n-old\n+fast\n+tiled\n+done"}]
    api = h.api
    assert (await api.get("/api/v1/github/pr/pytorch/pytorch/7")).status_code == 200
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "Review this pull request.", "pr_review": True})
    await api.wait_job(r.json()["job_id"])
    assert github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]["state"] == "waiting"  # finished, not brought in yet
    r = await api.post("/api/v1/github/agent-comments/delete", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "scope": "all"})
    assert r.json()["total"] == 0
    c = (await api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()
    assert c["drafts"] == [] and c["agent_reviews"][-1]["state"] == "done" and "deleted" in c["agent_reviews"][-1]["problem"]
    assert "pytorch/pytorch#7" not in github_hub.agent_review_states(h.ctx)


def test_review_block_parsing_and_diff_lines():
    items, problem = github_hub.parse_review_block("x\n```waw-review\n[{\"path\": \"a\", \"line\": 2, \"body\": \"b\"}]\n```")
    assert problem is None and items[0]["path"] == "a"
    assert github_hub.parse_review_block("no block")[1] and github_hub.parse_review_block("```waw-review\nnot json\n```")[1]
    # a review tagged json is still read (a real agent did that); other json blocks are not taken for one
    tagged_json = "steps:\n```json\n{\"cmd\": \"ls\"}\n```\nreview:\n```json\n{\"comments\": [{\"path\": \"a\", \"line\": 2, \"body\": \"b\"}]}\n```"
    items, problem = github_hub.parse_review_block(tagged_json)
    assert problem is None and items[0]["body"] == "b"
    assert github_hub.parse_review_block("```json\n{\"cmd\": \"ls\"}\n```")[1]
    assert github_hub.parse_review_block("```json\n[1]\n```\n```waw-review\n[{\"body\": \"w\"}]\n```")[0][0]["body"] == "w"
    assert github_hub._replace_review_blocks(tagged_json, "NOTE").endswith("review:\nNOTE") and "ls" in github_hub._replace_review_blocks(tagged_json, "NOTE")
    m = github_hub.diff_line_map("@@ -3,3 +3,3 @@\n ctx\n-gone\n+new\n tail")
    assert m == {("RIGHT", 3): " ctx", ("LEFT", 3): " ctx", ("LEFT", 4): "-gone", ("RIGHT", 4): "+new", ("RIGHT", 5): " tail", ("LEFT", 5): " tail"}
    drafts, bad = github_hub.agent_drafts([{"path": "f", "side": "RIGHT", "line": 5, "start_line": 3, "body": "range"},
                                           {"path": "f", "side": "LEFT", "line": 4, "start_line": 9, "body": "bad start"}],
                                          [{"path": "f", "unified": "@@ -3,3 +3,3 @@\n ctx\n-gone\n+new\n tail"}])
    assert drafts[0]["start_line"] == 3 and drafts[0]["line_text"] == " ctx\n+new\n tail" and drafts[1]["start_line"] is None and not bad
    # files in dot folders (".github/…") keep their dot; "./", "a/" / "b/", ":line" and a checkout's absolute path are understood
    wf = {"path": ".github/workflows/xpu.yml", "unified": "@@ -1,1 +1,2 @@\n on:\n+  push:"}
    drafts, bad = github_hub.agent_drafts([{"path": p, "line": 2, "body": "x"} for p in (
        ".github/workflows/xpu.yml", "./.github/workflows/xpu.yml", "b/.github/workflows/xpu.yml", ".github/workflows/xpu.yml:2",
        "/home/me/pytorch/.github/workflows/xpu.yml")] + [{"path": "github/workflows/xpu.yml", "line": 2, "body": "y"}], [wf])
    assert [d["path"] for d in drafts] == [".github/workflows/xpu.yml"] * 5 and bad == ["github/workflows/xpu.yml: not a file of this PR"]


async def test_local_checkout_fetches_the_pr_and_is_the_agents_reference(running_app, tmp_path):
    import asyncio
    import subprocess

    def g(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    up = tmp_path / "upstream"
    up.mkdir()
    g(up, "init", "-q", "-b", "main")
    g(up, "config", "user.email", "t@e")
    g(up, "config", "user.name", "T")
    (up / "gemm.cpp").write_text("old\n")
    g(up, "add", "-A")
    g(up, "commit", "-qm", "base")
    local = tmp_path / "checkout"
    g(tmp_path, "clone", "-q", str(up), str(local))
    (up / "gemm.cpp").write_text("old\nnewer main\n")
    g(up, "commit", "-qam", "main moves on")
    g(up, "checkout", "-qb", "pr7")
    (up / "gemm.cpp").write_text("old\nnewer main\nfast\n")
    g(up, "commit", "-qam", "the PR")
    pr_sha = g(up, "rev-parse", "HEAD")
    g(up, "update-ref", "refs/pull/7/head", pr_sha)
    g(up, "checkout", "-q", "main")

    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([])
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "gemm.cpp", "status": "modified", "additions": 1, "deletions": 0, "patch": "@@ -1,2 +1,3 @@\n old\n newer main\n+fast"}]
    api = h.api
    assert (await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": "relative"})).json()["error"]["code"] == "INVALID_PATH"
    assert (await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": str(tmp_path)})).json()["error"]["code"] == "NOT_A_GIT_REPO"
    r = (await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": str(local), "remote": str(up)})).json()
    assert r["link"] == {"path": str(local), "update": True, "remote": str(up)}
    assert (await api.get("/api/v1/github/local-repo?repo=pytorch/pytorch")).json()["link"]["path"] == str(local)
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    assert (await api.post(f"{base}/local-sync")).json()["state"] == "running"
    for _ in range(100):
        st = (await api.get(f"{base}/local-sync")).json()
        if st["state"] != "running":
            break
        await asyncio.sleep(0.1)
    assert st["state"] == "done" and st["sha"] == pr_sha and st["ref"] == "refs/waw/pr/7", st
    assert st["base_updated"] is True and "main fast-forwarded" in st["notes"]  # update is on by default; clean, on main
    assert (local / "gemm.cpp").read_text() == "old\nnewer main\n"  # the PR is never checked out
    assert g(local, "show", "refs/waw/pr/7:gemm.cpp").endswith("fast")
    # the agent is told about the checkout and the PR ref
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    assert (await api.get(base)).status_code == 200  # writes the PR copy
    d = (await api.get("/api/v1/documents/open?path=.waw-github/pytorch/pytorch/7.md")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"], "question": "ok?"})
    await api.wait_job(r.json()["job_id"])
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        prompt = s.query(Job).order_by(Job.created_at.desc()).first().prompt
    assert f"checked out locally at {local}" in prompt and f"git -C {local} show refs/waw/pr/7:<path>" in prompt and "read-only" in prompt
    # not fetched in this run of the app (e.g. after a restart): the earlier ref, or how to fetch it; never the working tree
    from backend.app import local_repos

    local_repos._sync.pop("pytorch/pytorch#7", None)
    text = local_repos.local_repo_prompt(h.ctx, "pytorch/pytorch", 7)
    assert f"`refs/waw/pr/7` at {pr_sha[:12]}" in text and "+refs/pull/7/head:refs/waw/pr/7" in text and "working tree is not the PR" in text
    text = local_repos.local_repo_prompt(h.ctx, "pytorch/pytorch", 8)
    assert "not fetched there yet" in text and "+refs/pull/8/head:refs/waw/pr/8" in text
    # with update off and local changes, nothing in the working tree moves
    (up / "gemm.cpp").write_text("old\nnewer main\nmain again\n")
    g(up, "commit", "-qam", "main again")
    (local / "gemm.cpp").write_text("my local edit\n")
    await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": str(local), "remote": str(up)})
    await api.post(f"{base}/local-sync")
    for _ in range(100):
        st = (await api.get(f"{base}/local-sync")).json()
        if st["state"] != "running":
            break
        await asyncio.sleep(0.1)
    assert st["state"] == "done" and st["base_updated"] is False and "local changes" in st["notes"][0]
    assert (local / "gemm.cpp").read_text() == "my local edit\n"
    await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": str(local), "remote": str(up), "update": False})
    await api.post(f"{base}/local-sync")
    for _ in range(100):
        st = (await api.get(f"{base}/local-sync")).json()
        if st["state"] != "running":
            break
        await asyncio.sleep(0.1)
    assert st["state"] == "done" and st["base_updated"] is None and st["notes"] == []
    # summarize the repository's changes over a period from the checkout's git log: a chat in the repo's wiki
    assert (await api.post("/api/v1/github/repo-summary", json={"repo": "pytorch/pytorch", "period": "fortnight"})).json()["error"]["code"] == "INVALID_PERIOD"
    r = await api.post("/api/v1/github/repo-summary", json={"repo": "pytorch/pytorch", "period": "week", "focus": "XPU",
                                                            "agent_config": {"provider": "opencode", "model": "prov/summary"}})
    assert r.status_code == 201, r.text
    summ = r.json()
    assert summ["path"].startswith(".waw-chat/pytorch-pytorch-changes-week-") and summ["commits"] == 3 and summ["workspace_id"] == ws
    await api.wait_job(summ["job_id"])
    assert (await api.get(f"/api/v1/jobs/{summ['job_id']}")).json()["agent_config"]["model"] == "prov/summary"  # the agent chosen
    with h.ctx.db.read() as s:
        prompt = s.query(Job).order_by(Job.created_at.desc()).first().prompt
    assert "Summarize the key changes of pytorch/pytorch in the week" in prompt and "Focus: XPU" in prompt
    assert "Material: the git history of pytorch/pytorch" in prompt and "\tmain again" in prompt and "\tthe PR" not in prompt
    assert "(top level)" in prompt and f"git -C {local} show --stat <hash>" in prompt
    chats = (await api.get("/api/v1/chats")).json()["chats"]
    assert any(c["path"] == summ["path"] and c["title"].startswith("pytorch/pytorch changes · week") for c in chats)
    assert (await api.delete("/api/v1/github/local-repo?repo=pytorch/pytorch")).json()["link"] is None
    assert (await api.get(f"{base}/local-sync")).json() == {"state": "none"}


async def test_mention_candidates_participants_first_then_repository(running_app):
    github_hub.reset_cache()
    calls: list = []
    gh: dict = {"conversation": {"reviews": [], "comments": [{"databaseId": 1, "author": {"login": "carol"}, "body": "x", "createdAt": "2026-11-01T00:00:00Z", "url": None},
                                                            {"databaseId": 2, "author": {"login": "pytorch-bot[bot]"}, "body": "y", "createdAt": "2026-11-01T00:00:00Z", "url": None}],
                                 "pending": []}}
    base_graphql = fake_pr_detail(calls, gh)

    def graphql(q, v):
        if "query Mentionable" in q:
            calls.append(("mention", v["q"]))
            return {"repository": {"mentionableUsers": {"nodes": [{"login": "albanD", "name": "Alban"}, {"login": "alice", "name": "Alice"}]}}}
        return base_graphql(q, v)

    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    await api.get(base)
    await api.get(f"{base}/comments")
    r = (await api.get(f"{base}/mentions?q=")).json()["candidates"]
    assert [(c["login"], c["source"]) for c in r] == [("alice", "author"), ("bob", "reviewer"), ("EikanWang", "requested"), ("carol", "commenter")]
    r = (await api.get(f"{base}/mentions?q=al")).json()["candidates"]
    assert [c["login"] for c in r] == ["alice", "albanD"]  # the author first, then the repository's users (deduplicated)
    assert (await api.get(f"{base}/mentions?q=al")).json()["candidates"] == r and calls.count(("mention", "al")) == 1  # cached
    assert (await api.get(f"{base}/mentions?q=a%20b")).json()["candidates"] == []


def approved(p, *, at="2026-11-05T00:00:00Z", commit="h1", head="h1", others=(), comments=(), rerequest=None):
    p["headRefOid"] = head
    p["mine"] = {"nodes": [{"state": "APPROVED", "submittedAt": at, "commit": {"oid": commit}}]}
    p["others"] = {"nodes": [{"submittedAt": t, "author": a} for t, a in others]}
    p["comments"] = {"nodes": [{"createdAt": t, "author": a} for t, a in comments]}
    if rerequest:
        p["timelineItems"] = {"nodes": [{"createdAt": rerequest, "actor": {"login": "x"}, "requestedReviewer": {"__typename": "User", "login": "EikanWang"}}]}
    return p


def test_approved_prs_without_news_are_left_out():
    late = "2026-11-06T00:00:00Z"
    human, bot, app, me = {"__typename": "User", "login": "bob"}, {"__typename": "User", "login": "pytorchmergebot"}, \
        {"__typename": "Bot", "login": "github-actions"}, {"__typename": "User", "login": "eikanwang"}
    cases = {
        1: approved(pr(1)),                                                        # approved, nothing since
        2: approved(pr(2), head="h2"),                                             # new commits
        3: approved(pr(3), comments=[(late, human)]),                              # a person commented
        4: approved(pr(4), comments=[(late, bot), (late, app), (late, me)], others=[(late, {"__typename": "Bot", "login": "x[bot]"})]),  # only bots / me
        5: approved(pr(5), others=[(late, human)]),                                # a person reviewed
        6: approved(pr(6), comments=[("2026-11-04T00:00:00Z", human)]),            # comment before the approval
        7: approved(pr(7), rerequest=late),                                        # your review requested again
        8: pr(8),                                                                  # never reviewed
    }
    got = {n: github_hub.normalize(p, "EikanWang") for n, p in cases.items()}
    assert {n for n, x in got.items() if x["approved_no_news"]} == {1, 4, 6}
    assert got[2]["since_approval"] == ["new commits"] and got[7]["since_approval"] == ["review requested again"]
    data = {"items": list(got.values()), "watched": []}
    shown = github_hub.apply_prefs(data, {**github_hub.DEFAULT_PREFS})
    assert sorted(p["number"] for p in shown["items"]) == [2, 3, 5, 7, 8] and shown["approved_hidden"] == 3
    assert len(github_hub.apply_prefs(data, {**github_hub.DEFAULT_PREFS, "show_approved": True})["items"]) == 8


def test_standing_approval_ignores_pending_and_later_plain_comments():
    p = approved(pr(9))
    p["mine"]["nodes"] += [{"state": "COMMENTED", "submittedAt": "2026-11-07T00:00:00Z", "commit": {"oid": "h1"}},
                           {"state": "PENDING", "submittedAt": None, "commit": {"oid": "h1"}}]
    x = github_hub.normalize(p, "EikanWang")
    assert x["my_review"] == "APPROVED" and x["approved_no_news"] is True


async def test_request_reviewers_with_suggestions(running_app):
    github_hub.reset_cache()
    calls: list = []
    base_graphql = fake_pr_detail(calls)

    def graphql(q, v):
        if "query ReviewerCandidates" in q:
            calls.append(("cand", v["q"]))
            return {"repository": {"pullRequest": {"suggestedReviewers": [{"isAuthor": False, "isCommenter": True, "reviewer": {"login": "ezyang", "name": "Edward"}},
                                                                          {"isAuthor": False, "isCommenter": False, "reviewer": {"login": "EikanWang", "name": "me"}}]},
                                   "assignableUsers": {"nodes": [{"login": "albanD", "name": "Alban"}, {"login": "ezyang", "name": "Edward"}]}}}
        return base_graphql(q, v)

    rest_calls: list = []
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    h.ctx.extra["gh_rest"] = lambda m, p, b=None: rest_calls.append((m, p, b)) or {}
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    await api.get(base)
    c = (await api.get(f"{base}/reviewer-candidates?q=")).json()["candidates"]
    assert [(x["login"], x["source"]) for x in c] == [("ezyang", "suggested (commented)"), ("albanD", "repository")]  # not yourself, no duplicates
    assert [x["login"] for x in (await api.get(f"{base}/reviewer-candidates?q=ez")).json()["candidates"]] == ["ezyang", "albanD"]
    r = await api.post(f"{base}/reviewers", json={"add": ["ezyang"], "remove": ["bob"]})
    assert r.status_code == 200, r.text
    assert rest_calls == [("POST", "repos/pytorch/pytorch/pulls/7/requested_reviewers", {"reviewers": ["ezyang"]}),
                          ("DELETE", "repos/pytorch/pytorch/pulls/7/requested_reviewers", {"reviewers": ["bob"]})]
    assert (await api.post(f"{base}/reviewers", json={"add": ["bad login"]})).json()["error"]["code"] == "INVALID_LOGIN"
    assert (await api.post(f"{base}/reviewers", json={})).json()["error"]["code"] == "INVALID_REVIEWERS"


async def test_ci_failure_logs_are_downloaded_for_the_agent(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([])
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    pages = [{"total_count": 3, "check_runs": [
        {"id": 11, "name": "xpu-test", "conclusion": "failure", "html_url": "https://x/11", "app": {"slug": "github-actions"}},
        {"id": 12, "name": "lint", "conclusion": "success", "html_url": "https://x/12", "app": {"slug": "github-actions"}}]},
        {"total_count": 3, "check_runs": [{"id": 13, "name": "circleci: build", "conclusion": "failure", "html_url": "https://x/13", "app": {"slug": "circleci"}}]}]
    h.ctx.extra["gh_rest"] = lambda m, p, b=None: pages
    log = "\n".join([f"2026-11-10T00:00:00.0000000Z line {i}" for i in range(500)] + ["2026-11-10T00:00:00.0000000Z E   AssertionError: tensors differ",
                    "2026-11-10T00:00:00.0000000Z ##[error]Process completed with exit code 1."] + ["2026-11-10T00:00:00.0000000Z cleanup"] * 50)
    h.ctx.extra["gh_job_log"] = lambda o, r, jid: log
    r = (await h.api.post("/api/v1/github/pr/pytorch/pytorch/7/ci-failures", json={})).json()
    by = {f["name"]: f for f in r["failures"]}
    assert r["total_failed"] == 2 and set(by) == {"xpu-test", "circleci: build"}
    x = by["xpu-test"]
    from pathlib import Path

    assert x["lines"] == 552 and Path(x["log_path"]).read_text() == log
    assert "AssertionError: tensors differ" in x["excerpt"] and "##[error]Process completed" in x["excerpt"] and "2026-11-10T" not in x["excerpt"]
    assert "line 499" in x["excerpt"] and "line 400\n" not in x["excerpt"] and "cleanup\ncleanup" not in x["excerpt"]  # the output leading to the error
    assert by["circleci: build"]["log_path"] is None and "circleci" in by["circleci: build"]["error"]
    r = (await h.api.post("/api/v1/github/pr/pytorch/pytorch/7/ci-failures", json={"checks": ["xpu-test"]})).json()
    assert [f["name"] for f in r["failures"]] == ["xpu-test"]


async def test_star_unstar_search_pr_state_and_issues(running_app):
    github_hub.reset_cache()
    calls: list = []
    base = fake_pr_detail(calls)
    merged = pr(8)
    merged["state"] = "MERGED"

    def graphql(q, v):
        if "query Issue" in q:
            if v["number"] == 99:
                return {"repository": {"nameWithOwner": "pytorch/pytorch", "issue": None}}
            return {"repository": {"nameWithOwner": "pytorch/pytorch", "issue": {
                "number": v["number"], "title": "XPU OOM", "url": "u", "body": "boom", "state": "OPEN", "stateReason": None, "createdAt": "x", "updatedAt": "x",
                "author": {"login": "carol"}, "labels": {"nodes": []}, "assignees": {"nodes": []},
                "comments": {"totalCount": 1, "nodes": [{"databaseId": 1, "author": {"login": "dan"}, "body": "same here", "createdAt": "y", "url": None}]}}}}
        if "search(" in q:
            calls.append(("search", v["q"]))
            found = [] if "is:issue" in v["q"] else [requested_by(pr(1), "metaguy", company="Meta"), merged]
            if "is:pr" not in v["q"]:  # issues are found too: one of the Issues list (XPU), an RFC that is not, a closed one
                issue = lambda n, title, st="OPEN": {
                    "__typename": "Issue", "number": n, "title": title, "url": f"https://github.com/pytorch/pytorch/issues/{n}", "state": st,
                    "createdAt": "2026-11-01T00:00:00Z", "updatedAt": "2026-11-02T00:00:00Z", "author": {"login": "carol"},
                    "repository": {"nameWithOwner": "pytorch/pytorch", "isPrivate": False}, "labels": {"nodes": [{"name": "triaged", "color": "ededed"}]},
                    "assignees": {"nodes": [{"login": "EikanWang"}]}, "replies": {"totalCount": 3}}
                found += [issue(5, "XPU OOM"), issue(6, "[RFC] A new dispatch key"), issue(9, "Old crash", "CLOSED")]
            return {"search": {"issueCount": len(found), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": found}}
        return base(q, v)

    rest_calls: list = []
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    h.ctx.extra["gh_rest"] = lambda m, p, b=None: rest_calls.append((m, p, b)) or {"state": "closed", "state_reason": (b or {}).get("state_reason")}
    api = h.api
    # search: pull requests and issues, open ones by default (a merged PR and a closed issue are left out), closed on request
    r = (await api.get("/api/v1/github/search?q=xpu%20repo:pytorch/pytorch")).json()
    assert [(x["kind"], x["number"]) for x in r["items"]] == [("pr", 1), ("issue", 5), ("rfc", 6)]
    assert r["query"] == "xpu repo:pytorch/pytorch is:open" and r["items"][0]["priority"] is True and r["total"] == 5
    i5, i6 = r["items"][1], r["items"][2]
    assert i5["xpu"] is True and i5["comments"] == 3 and i5["assigned"] is True and i5["labels"] == [{"name": "triaged", "color": "ededed"}]
    assert i6["xpu"] is False and i6["why"] == [] and i6["state"] == "OPEN" and "level" not in i6
    r = (await api.get("/api/v1/github/search?q=xpu&state=closed")).json()
    assert [x["number"] for x in r["items"]] == [8, 9] and "is:closed" in r["query"]
    # only pull requests / only issues: the choice, or is:pr / is:issue in the text (which decides)
    r = (await api.get("/api/v1/github/search?q=xpu&kind=pr")).json()
    assert r["query"] == "is:pr xpu is:open" and [x["number"] for x in r["items"]] == [1]
    r = (await api.get("/api/v1/github/search?q=xpu&kind=issue&state=all")).json()
    assert r["query"] == "is:issue xpu" and [x["number"] for x in r["items"]] == [5, 6, 9]
    r = (await api.get("/api/v1/github/search?q=xpu%20is:issue&kind=pr")).json()
    assert r["query"] == "xpu is:issue is:open" and [x["number"] for x in r["items"]] == [5, 6]
    assert (await api.get("/api/v1/github/search?q=xpu&kind=nope")).json()["error"]["code"] == "INVALID_KIND"
    # a link or owner/repo#number finds that pull request or issue
    r = (await api.get("/api/v1/github/search?q=https://github.com/pytorch/pytorch/pull/1")).json()
    assert r["query"].startswith("is:pr repo:pytorch/pytorch 1") and [x["number"] for x in r["items"]] == [1]
    r = (await api.get("/api/v1/github/search?q=https://github.com/pytorch/pytorch/issues/5")).json()
    assert r["query"].startswith("is:issue repo:pytorch/pytorch 5") and [x["number"] for x in r["items"]] == [5]
    r = (await api.get("/api/v1/github/search", params={"q": "pytorch/pytorch#6"})).json()
    assert r["query"] == "repo:pytorch/pytorch 6 is:open" and [(x["kind"], x["number"]) for x in r["items"]] == [("rfc", 6)]
    # un-star a priority PR: never priority; star another: always
    assert (await api.put("/api/v1/github/prefs", json={"unstar": "pytorch/pytorch#1"})).json()["unstarred"] == ["pytorch/pytorch#1"]
    assert (await api.get("/api/v1/github/search?q=xpu")).json()["items"][0]["priority"] is False
    p = (await api.put("/api/v1/github/prefs", json={"star": "pytorch/pytorch#1"})).json()
    assert p["starred"] == ["pytorch/pytorch#1"] and p["unstarred"] == []
    assert (await api.put("/api/v1/github/prefs", json={"star": "nope"})).json()["error"]["code"] == "INVALID_PR"
    # close / reopen / ready / draft
    await api.get("/api/v1/github/pr/pytorch/pytorch/7")
    assert (await api.post("/api/v1/github/pr/pytorch/pytorch/7/state", json={"action": "close"})).status_code == 200
    assert rest_calls[-1] == ("PATCH", "repos/pytorch/pytorch/pulls/7", {"state": "closed"})
    await api.post("/api/v1/github/pr/pytorch/pytorch/7/state", json={"action": "draft"})
    assert any(c.get("id") == "PR_node7" for c in calls if isinstance(c, dict))
    assert (await api.post("/api/v1/github/pr/pytorch/pytorch/7/state", json={"action": "merge"})).json()["error"]["code"] == "INVALID_ACTION"
    # an issue: details, close as not planned, comment
    i = (await api.get("/api/v1/github/issue/pytorch/pytorch/5")).json()
    assert i["title"] == "XPU OOM" and i["comments"][0]["author"] == "dan"
    assert (await api.get("/api/v1/github/issue/pytorch/pytorch/99")).json()["error"]["code"] == "ISSUE_NOT_FOUND"
    r = (await api.post("/api/v1/github/issue/pytorch/pytorch/5/state", json={"action": "close", "reason": "not_planned"})).json()
    assert r["state"] == "CLOSED" and rest_calls[-1] == ("PATCH", "repos/pytorch/pytorch/issues/5", {"state": "closed", "state_reason": "not_planned"})
    assert (await api.post("/api/v1/github/issue/pytorch/pytorch/5/comments", json={"body": "thanks"})).status_code == 201


async def test_trigger_ci_rerun_cancel_dispatch_and_ciflow_labels(running_app):
    github_hub.reset_cache()
    rest_calls: list = []

    def rest(m, p, b=None):
        rest_calls.append((m, p, b))
        if "actions/runs?head_sha=" in p:
            return [{"workflow_runs": [{"id": 1, "name": "pull", "status": "completed", "conclusion": "failure", "html_url": "u1", "run_number": 5, "run_attempt": 1, "event": "pull_request"},
                                       {"id": 2, "name": "pull", "status": "completed", "conclusion": "failure", "html_url": "u2", "run_number": 5, "run_attempt": 2, "event": "pull_request"},
                                       {"id": 3, "name": "lint", "status": "in_progress", "conclusion": None, "html_url": "u3", "run_number": 9, "run_attempt": 1, "event": "pull_request"}]}]
        if "actions/workflows?" in p:
            return [{"workflows": [{"id": 77, "name": "trunk", "path": ".github/workflows/trunk.yml", "state": "active"},
                                   {"id": 78, "name": "old", "path": "x", "state": "disabled_manually"}]}]
        if "/labels?" in p:
            return [{"name": "ciflow/trunk"}, {"name": "ciflow/xpu"}, {"name": "module: xpu"}]
        return {}

    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([])
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    h.ctx.extra["gh_rest"] = rest
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    w = (await api.get(f"{base}/workflows")).json()
    assert [(r["name"], r["id"], r["attempt"]) for r in w["runs"]] == [("lint", 3, 1), ("pull", 2, 2)]  # newest attempt per workflow
    assert w["workflows"] == [{"id": 77, "name": "trunk", "path": ".github/workflows/trunk.yml"}] and w["ciflow_labels"] == ["ciflow/trunk", "ciflow/xpu"]
    for body, call in [({"action": "rerun_failed", "run_id": 2}, ("POST", "repos/pytorch/pytorch/actions/runs/2/rerun-failed-jobs", {})),
                       ({"action": "rerun", "run_id": 2}, ("POST", "repos/pytorch/pytorch/actions/runs/2/rerun", {})),
                       ({"action": "cancel", "run_id": 3}, ("POST", "repos/pytorch/pytorch/actions/runs/3/cancel", {})),
                       ({"action": "dispatch", "workflow_id": 77}, ("POST", "repos/pytorch/pytorch/actions/workflows/77/dispatches", {"ref": "gemm"})),
                       ({"action": "label", "label": "ciflow/xpu"}, ("POST", "repos/pytorch/pytorch/issues/7/labels", {"labels": ["ciflow/xpu"]})),
                       ({"action": "unlabel", "label": "ciflow/xpu"}, ("DELETE", "repos/pytorch/pytorch/issues/7/labels/ciflow%2Fxpu", None))]:
        r = await api.post(f"{base}/ci", json=body)
        assert r.status_code == 200, r.text
        assert rest_calls[-1] == call
    assert (await api.post(f"{base}/ci", json={"action": "label", "label": "module: xpu"})).json()["error"]["code"] == "INVALID_LABEL"
    assert (await api.post(f"{base}/ci", json={"action": "rerun"})).json()["error"]["code"] == "INVALID_RUN"


async def test_workflow_runs_awaiting_approval_and_merging(running_app):
    github_hub.reset_cache()
    rest_calls: list = []

    def rest(m, p, b=None):
        rest_calls.append((m, p, b))
        if "status=action_required" in p:
            return [{"workflow_runs": [{"id": 9, "name": "pull", "status": "action_required", "conclusion": None, "html_url": "u9"},
                                       {"id": 8, "name": "lint", "status": "completed", "conclusion": "success", "html_url": "u8"}]}]
        if p.endswith("/merge"):
            return {"merged": True, "sha": "m1", "message": "Pull Request successfully merged"}
        return {}

    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([])
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: []
    h.ctx.extra["gh_rest"] = rest
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    pr = (await api.get(base)).json()["pr"]
    assert pr["merge_methods"] == ["MERGE", "SQUASH", "REBASE"]
    assert (await api.get(f"{base}/workflow-approvals")).json() == {"runs": [{"id": 9, "name": "pull", "url": "u9"}]}
    assert "head_sha=abc&status=action_required" in rest_calls[-1][1]
    assert (await api.post(f"{base}/ci", json={"action": "approve", "run_id": 9})).status_code == 200
    assert rest_calls[-1] == ("POST", "repos/pytorch/pytorch/actions/runs/9/approve", {})
    r = await api.post(f"{base}/merge", json={"method": "squash", "title": "Fix it (#7)", "message": ""})
    assert r.status_code == 200, r.text
    assert r.json()["merged"] is True
    assert rest_calls[-1] == ("PUT", "repos/pytorch/pytorch/pulls/7/merge", {"merge_method": "squash", "sha": "abc", "commit_title": "Fix it (#7)"})
    assert (await api.post(f"{base}/merge", json={"method": "fast-forward"})).json()["error"]["code"] == "INVALID_METHOD"


async def test_pr_file_content_for_expanding_the_diff(running_app, settings):
    import base64

    github_hub.reset_cache()  # (the PR is cached in this process by the tests before: its files would be theirs)
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    h.ctx.extra["gh_graphql"] = fake_pr_detail([], {})
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "a.cpp", "status": "modified", "additions": 1, "deletions": 1, "patch": "@@ -1 +1 @@\n-x\n+y"}]
    seen = []

    def rest(method, path, body=None):
        seen.append(path)
        return {"size": 6, "sha": "b", "content": base64.b64encode(b"y\nz\nw\n").decode()}

    h.ctx.extra["gh_rest"] = rest
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    await h.api.get(base)
    r = await h.api.get(f"{base}/file", params={"path": "a.cpp"})
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == ["y", "z", "w"] and "contents/a.cpp?ref=" in seen[-1]
    assert (await h.api.get(f"{base}/file", params={"path": "other.cpp"})).status_code == 404
    assert (await h.api.get(f"{base}/file", params={"path": "../etc"})).status_code == 400


def test_review_categories_by_your_latest_activity():
    """1 todo: never reviewed / commented; 2 news: after your latest review or comment, new commits, your review
    requested again, or a person addressing you (a reply in your review thread, an @mention, a quote of your text);
    3 quiet: nothing of that since — other people's reviews and comments that do not address you included."""
    me, bob, bot = {"__typename": "User", "login": "EikanWang"}, {"__typename": "User", "login": "bob"}, {"__typename": "Bot", "login": "github-actions"}
    t1, t2, t3 = "2026-11-05T00:00:00Z", "2026-11-06T00:00:00Z", "2026-11-07T00:00:00Z"

    def with_(p, *, mine=(), comments=(), others=(), head="h1", head_at="2026-11-01T00:00:00Z", rerequest=None):
        p["headRefOid"] = head
        p["mine"] = {"nodes": [{"state": st, "submittedAt": at, "commit": {"oid": oid}} for st, at, oid in mine]}
        p["comments"] = {"nodes": [{"createdAt": at, "author": a} for at, a in comments]}
        p["others"] = {"nodes": [{"submittedAt": at, "author": a} for at, a in others]}
        p["commits"] = {"nodes": [{"commit": {"committedDate": head_at, "statusCheckRollup": {"state": "SUCCESS"}}}]}
        if rerequest:
            p["timelineItems"] = {"nodes": [{"createdAt": rerequest, "actor": {"login": "x"}, "requestedReviewer": {"__typename": "User", "login": "EikanWang"}}]}
        return p

    def c(a, body, at):
        return {"author": a, "body": body, "createdAt": at}

    def r(a, body, at):
        return {"author": a, "body": body, "submittedAt": at}

    mine_thread = [c(me, "Is `ok` ever false here?", t1)]
    texts = {  # what the follow-up query reads: top-level comments, reviews, review threads
        4: {"comments": [c(me, "Please rebase on main.", t1), c(bob, "Thanks for the fix!", t2)]},       # unrelated: quiet
        5: {"reviews": [r(me, "", t1), r(bob, "", t2)], "threads": [mine_thread + [c(bob, "Only without a driver.", t2)]]},  # reply to you
        11: {"reviews": [r(me, "", t1), r(bob, "LGTM", t2)], "threads": [mine_thread, [c(bob, "nit: typo", t2)]]},  # another thread
        12: {"comments": [c(me, "Looks fine.", t1), c(bob, "@EikanWang can you take another look?", t2)]},  # mention
        13: {"comments": [c(me, "This leaks the handle on the error path.", t1),
                          c(bob, "> This leaks the handle on the **error path**.\n\nFixed, thanks.", t2)]},  # quote of yours
        14: {"comments": [c(me, "LGTM", t1), c(bob, "> cc @EikanWang\n\nI agree with the above.", t2)]},  # mention only in a quote
        15: {"reviews": [r(me, "", t1)], "threads": [mine_thread + [c(bot, "@EikanWang CI is green", t2)]]},  # a bot replies
        16: None,  # could not be read: shown as news
    }
    cases = {
        1: with_(pr(1)),                                                                   # nothing from you
        2: with_(pr(2), comments=[(t1, bob)], others=[(t2, bob)]),                         # others talk, you never did
        3: with_(pr(3), comments=[(t1, me)]),                                              # you commented, quiet
        4: with_(pr(4), comments=[(t1, me), (t2, bob)]),                                   # someone commented after you
        5: with_(pr(5), mine=[("COMMENTED", t1, "h1")], others=[(t2, bob)]),               # a reply after your review
        6: with_(pr(6), mine=[("COMMENTED", t1, "h1")], head="h2"),                        # new commits since your review
        7: with_(pr(7), comments=[(t1, me)], head_at=t2),                                  # a commit after your comment
        8: with_(pr(8), mine=[("CHANGES_REQUESTED", t1, "h1")], comments=[(t2, bot), (t3, me)]),  # only a bot, then you again
        9: with_(pr(9), mine=[("COMMENTED", t1, "h1")], rerequest=t2),                     # your review requested again
        10: with_(pr(10), comments=[(t2, me), (t1, bob)], mine=[("PENDING", t3, "h1")]),   # a pending review is not yours yet
        11: with_(pr(11), mine=[("COMMENTED", t1, "h1")], others=[(t2, bob)]),             # a review that is not about yours
        12: with_(pr(12), comments=[(t1, me), (t2, bob)]),
        13: with_(pr(13), comments=[(t1, me), (t2, bob)]),
        14: with_(pr(14), comments=[(t1, me), (t2, bob)]),
        15: with_(pr(15), mine=[("COMMENTED", t1, "h1")], others=[(t2, bob)]),
        16: with_(pr(16), comments=[(t1, me), (t2, bob)]),
        17: with_(pr(17), comments=[(t1, me), (t2, bob)], head="h2", head_at=t2),         # commits decide: not read
    }
    calls = []

    def graphql(q, v):
        assert "query AddressedToYou" in q
        calls.append(sorted(int(n) for n in re.findall(r"pullRequest\(number: (\d+)\)", q)))
        out = {}
        for n in calls[-1]:
            t = texts[n]
            out[f"p{n}"] = None if t is None else {
                "comments": {"nodes": t.get("comments", [])}, "reviews": {"nodes": t.get("reviews", [])},
                "reviewThreads": {"nodes": [{"comments": {"nodes": cs}} for cs in t.get("threads", [])]}}
        return {"repository": out}

    got = {n: github_hub.normalize(p, "EikanWang") for n, p in cases.items()}
    assert got[4]["my_activity"] == "news" and got[4]["talk_since_mine"]  # until the follow-up says
    known = github_hub.classify_addressed(graphql, "EikanWang", list(got.values()), {})
    assert calls == [[4, 5, 11, 12, 13, 14, 15, 16]]  # one batch, only the PRs where people wrote after you
    assert {n: x["my_activity"] for n, x in got.items()} == {
        1: "todo", 2: "todo", 3: "quiet", 4: "quiet", 5: "news", 6: "news", 7: "news", 8: "quiet", 9: "news", 10: "quiet",
        11: "quiet", 12: "news", 13: "news", 14: "quiet", 15: "quiet", 16: "news", 17: "news"}
    assert got[5]["since_mine"] == ["replies to you"] and got[12]["since_mine"] == ["mentions you"]
    assert got[13]["since_mine"] == ["quotes you"] and got[16]["since_mine"] == ["new comments"]
    assert got[6]["since_mine"] == ["new commits"] and got[9]["since_mine"] == ["review requested again"]
    assert got[17]["since_mine"] == ["new commits"] and got[4]["since_mine"] == []
    assert got[3]["my_last_at"] == t1 and got[8]["my_last_at"] == t3
    assert "talk_since_mine" not in got[4] and got[16]["talk_since_mine"]
    # unchanged PRs are not read again; a changed one (or newer activity of yours) is
    again = {n: github_hub.normalize(cases[n], "EikanWang") for n in (4, 5, 12, 16)}
    cases[12]["updatedAt"] = "2026-11-09T00:00:00Z"
    again[12] = github_hub.normalize(cases[12], "EikanWang")
    github_hub.classify_addressed(graphql, "EikanWang", list(again.values()), known)
    assert calls[1:] == [[12, 16]] and again[4]["my_activity"] == "quiet" and again[5]["since_mine"] == ["replies to you"]
    # GitHub busy: smaller batches; rate limited: no more reads, shown as news
    busy = []

    def flaky(q, v):
        busy.append(q.count("pullRequest("))
        if busy[-1] > 2:
            raise ApiError(502, "GH_BUSY", "busy")
        return graphql(q, v)
    fresh = {n: github_hub.normalize(cases[n], "EikanWang") for n in (4, 5, 11, 12, 13)}
    github_hub.classify_addressed(flaky, "EikanWang", list(fresh.values()), {})
    assert busy[:5] == [5, 5, 2, 2, 1] and {n: x["my_activity"] for n, x in fresh.items()} == {4: "quiet", 5: "news", 11: "quiet", 12: "news", 13: "news"}

    def limited(q, v):
        busy.append("limited")
        raise ApiError(429, "GH_RATE_LIMITED", "rate limited")
    other = [github_hub.normalize(cases[4], "EikanWang"), github_hub.normalize({**cases[13], "repository": {"nameWithOwner": "intel/x"}}, "EikanWang")]
    n = len(busy)
    assert github_hub.classify_addressed(limited, "EikanWang", other, {}) == {}
    assert busy[n:] == ["limited"] and [x["my_activity"] for x in other] == ["news", "news"]


def test_quotes_and_mentions_addressed_to_you():
    mine = [github_hub._plain("This leaks the handle on the `error` path.\nAlso: rename it."), github_hub._plain("LGTM")]
    assert github_hub._quotes("> This leaks the handle\n\nok", mine)
    assert github_hub._quotes("> > Also: rename it.\nDone", mine)  # nested quote, one line of yours
    assert github_hub._quotes("> LGTM\n\nme too", mine)  # short, but the whole of your comment
    assert not github_hub._quotes("> ok\n\nok", mine) and not github_hub._quotes("This leaks the handle on the error path.", mine)
    node = {"comments": {"nodes": [{"author": {"__typename": "User", "login": "eikanwang"}, "body": "cc @bob", "createdAt": "2026-11-05T00:00:00Z"},
                                   {"author": {"__typename": "User", "login": "bob"}, "body": "ping @EikanWang-bot and email@EikanWang", "createdAt": "2026-11-06T00:00:00Z"}]}}
    assert github_hub.addressed(node, "EikanWang", "2026-11-05T00:00:00Z") == []  # not you (another login / an address)
    node["comments"]["nodes"][1]["body"] = "ping @eikanwang"
    assert github_hub.addressed(node, "EikanWang", "2026-11-05T00:00:00Z") == ["mentions you"]
    assert github_hub.addressed(node, "EikanWang", "2026-11-06T00:00:00Z") == []  # not after your latest activity


async def test_defer_a_review_until_a_time_or_new_activity(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    nodes = [pr(1), pr(2), pr(3)]

    def graphql(q, v):
        page = [] if "repo:" in v["q"] else nodes
        return {"search": {"issueCount": len(page), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": page}}
    h.ctx.extra["gh_graphql"] = graphql
    api = h.api
    assert len((await api.get("/api/v1/github/reviews")).json()["items"]) == 3
    soon = "2099-01-01T09:00:00Z"
    assert (await api.put("/api/v1/github/prefs", json={"defer": {"pr": "pytorch/pytorch#1", "until": soon, "note": "after the RFC"}})).status_code == 200
    assert (await api.put("/api/v1/github/prefs", json={"defer": {"pr": "pytorch/pytorch#2", "on_activity": True}})).status_code == 200
    r = (await api.get("/api/v1/github/reviews")).json()
    assert [p["number"] for p in r["items"]] == [3]
    d = {p["number"]: p["deferred"] for p in r["deferred"]}
    assert d[1]["until"] == soon and d[1]["note"] == "after the RFC" and not d[1]["on_activity"]
    assert d[2]["until"] is None and d[2]["on_activity"]
    # someone comments on #2 after it was deferred: back in the list, marked
    nodes[1]["comments"] = {"nodes": [{"createdAt": "2099-01-01T00:00:00Z", "author": {"__typename": "User", "login": "bob"}}]}
    github_hub._cache.clear()
    r = (await api.get("/api/v1/github/reviews")).json()
    back = {p["number"]: p for p in r["items"]}
    assert set(back) == {2, 3} and back[2]["deferred_ended"]["on_activity"] is True
    # a bot's comment would not have counted
    nodes[1]["comments"] = {"nodes": [{"createdAt": "2099-01-01T00:00:00Z", "author": {"__typename": "Bot", "login": "pytorch-bot"}}]}
    github_hub._cache.clear()
    assert 2 not in {p["number"] for p in (await api.get("/api/v1/github/reviews")).json()["items"]}
    # back now; a time that has passed ends a deferral
    assert (await api.put("/api/v1/github/prefs", json={"undefer": "pytorch/pytorch#1"})).status_code == 200
    from backend.app.kv import kv_get, kv_put

    prefs = kv_get(h.ctx, "github_hub_prefs", {})
    prefs["deferred"]["pytorch/pytorch#3"] = {"until": "2020-01-01T00:00:00Z", "on_activity": False, "at": "2019-12-31T00:00:00Z", "note": ""}
    kv_put(h.ctx, "github_hub_prefs", prefs)
    r = (await api.get("/api/v1/github/reviews")).json()
    assert {p["number"] for p in r["items"]} == {1, 3} and [p["number"] for p in r["deferred"]] == [2]
    for bad in ({"pr": "nope", "until": soon}, {"pr": "pytorch/pytorch#1"}, {"pr": "pytorch/pytorch#1", "until": "2001-01-01T00:00:00Z"},
                {"pr": "pytorch/pytorch#1", "until": "tomorrow"}):
        assert (await api.put("/api/v1/github/prefs", json={"defer": bad})).status_code == 400, bad


async def test_hide_a_pr_until_you_are_requested_or_mentioned_directly(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    user = lambda login: {"__typename": "Bot" if login.endswith("bot") else "User", "login": login}  # noqa: E731
    old, later = "2026-01-01T00:00:00Z", "2099-01-01T00:00:00Z"
    talk = {5: [("alice", "@EikanWang can you look?", old)], 2: [("bob", "cc @EikanWang", old)]}
    nodes = {1: pr(1), 2: pr(2), 5: pr(5, user=None)}

    def graphql(q, v):
        if "MentionWho" in q:
            return {"repository": {f"p{n}": {"body": "x", "author": user("someone"), "createdAt": old, "userContentEdits": {"totalCount": 0, "nodes": []},
                                             "comments": {"nodes": [{"body": b, "author": user(a), "createdAt": at} for a, b, at in talk[n]]},
                                             "reviews": {"nodes": []}}
                                   for n in talk if f"pullRequest(number: {n})" in q}}
        s = v.get("q") or ""
        page = [] if "repo:" in s or "in:comments" in s else [nodes[2], nodes[5]] if "mentions:@me" in s else [nodes[1], nodes[2]]
        return {"search": {"issueCount": len(page), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": page}}

    h.ctx.extra["gh_graphql"] = graphql
    api = h.api

    async def reviews(changed=()):
        for n in changed:  # GitHub's updatedAt moves on new activity: the mentions are read again
            nodes[n]["updatedAt"] = f"2099-01-01T00:00:{len(talk[n]) if n in talk else 0:02d}Z"
        github_hub._cache.clear()
        return (await api.get("/api/v1/github/reviews")).json()

    assert {p["number"] for p in (await reviews())["items"]} == {1, 2, 5}
    for n in (1, 2, 5):
        assert (await api.put("/api/v1/github/prefs", json={"hide_pr": {"pr": f"pytorch/pytorch#{n}", "title": f"PR {n}"}})).status_code == 200
    r = await reviews()
    assert r["items"] == [] and {p["number"] for p in r["hidden_prs"]} == {1, 2, 5}
    assert r["prefs"]["hidden_prs"]["pytorch/pytorch#5"]["title"] == "PR 5"
    # new activity that is not a review request or a direct mention: still hidden (a bot's cc, your own comment, a plain comment)
    talk[5] += [("pytorch-bot", "cc @EikanWang", later), ("EikanWang", "@EikanWang note to self", later), ("carol", "LGTM", later)]
    nodes[5]["comments"] = {"nodes": [{"createdAt": later, "author": user("carol")}]}
    assert (await reviews([5]))["items"] == []
    # someone mentions you directly: back, and says why — also on a PR that already requested your review
    talk[5].append(("alice", "@EikanWang ping", later))
    talk[2].append(("bob", "@EikanWang what do you think?", later))
    r = await reviews([2, 5])
    back = {p["number"]: p for p in r["items"]}
    assert set(back) == {2, 5} and back[5]["hidden_ended"]["why"] == ["@alice mentioned you"]
    assert back[2]["hidden_ended"]["why"] == ["@bob mentioned you"]
    # you are added as a reviewer after you hid it: back
    nodes[1]["timelineItems"] = {"nodes": [{"createdAt": later, "actor": {"login": "albanD"}, "requestedReviewer": {"__typename": "User", "login": "EikanWang"}}]}
    back = {p["number"]: p for p in (await reviews([1]))["items"]}
    assert back[1]["hidden_ended"]["why"] == ["your review was requested"]
    # hiding again starts over (a request from before does not bring it back); show again ends it
    nodes[1]["timelineItems"]["nodes"][0]["createdAt"] = "2026-01-02T00:00:00Z"
    assert (await api.put("/api/v1/github/prefs", json={"hide_pr": {"pr": "pytorch/pytorch#1"}})).status_code == 200
    assert 1 not in {p["number"] for p in (await reviews())["items"]}
    assert (await api.put("/api/v1/github/prefs", json={"unhide_pr": "pytorch/pytorch#1"})).status_code == 200
    r = await reviews()
    assert "hidden_ended" not in {p["number"]: p for p in r["items"]}[1] and "pytorch/pytorch#1" not in r["prefs"]["hidden_prs"]
    assert (await api.put("/api/v1/github/prefs", json={"hide_pr": {"pr": "nope"}})).status_code == 400


async def test_your_review_or_comment_moves_the_pr_to_commented_nothing_new_at_once(running_app):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    nodes = [pr(1), pr(2)]
    calls = []
    talk = {"body": "Thanks!"}

    def graphql(q, v):
        if "query AddressedToYou" in q:
            calls.append("addressed")
            me, bob = {"__typename": "User", "login": "EikanWang"}, {"__typename": "User", "login": "bob"}
            return {"repository": {"p1": {"comments": {"nodes": [{"author": me, "body": "x", "createdAt": "2099-01-01T00:00:00Z"},
                                                                 {"author": bob, "body": talk["body"], "createdAt": "2099-01-02T00:00:00Z"}]},
                                          "reviews": {"nodes": []}, "reviewThreads": {"nodes": []}}}}
        calls.append(v.get("q"))
        page = [] if "repo:" in (v.get("q") or "") else nodes
        return {"search": {"issueCount": len(page), "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": page}}
    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_rest"] = lambda m, p, b=None: {"id": 5, "user": {"login": "EikanWang"}, "body": (b or {}).get("body"), "created_at": "x", "html_url": "u"}
    api = h.api
    cat = lambda r: {p["number"]: p["my_activity"] for p in r["items"]}  # noqa: E731
    assert cat((await api.get("/api/v1/github/reviews")).json()) == {1: "todo", 2: "todo"}
    n = len(calls)
    assert (await api.post("/api/v1/github/pr/pytorch/pytorch/1/conversation", json={"body": "LGTM after the nit"})).status_code == 201
    r = (await api.get("/api/v1/github/reviews")).json()
    assert cat(r) == {1: "quiet", 2: "todo"} and len(calls) == n  # moved at once, from the list the server already had
    assert next(p for p in r["items"] if p["number"] == 1)["since_mine"] == []
    github_hub._cache.clear()  # GitHub's next answer does not know yet (search lag): it stays moved
    assert cat((await api.get("/api/v1/github/reviews")).json())[1] == "quiet"
    # GitHub knows newer activity of yours: GitHub's view wins — bob's later comment is not addressed to you
    nodes[0]["comments"] = {"nodes": [{"createdAt": "2099-01-01T00:00:00Z", "author": {"__typename": "User", "login": "EikanWang"}},
                                      {"createdAt": "2099-01-02T00:00:00Z", "author": {"__typename": "User", "login": "bob"}}]}
    github_hub._cache.clear()
    r = (await api.get("/api/v1/github/reviews")).json()
    assert cat(r)[1] == "quiet" and calls.count("addressed") == 1
    from backend.app.kv import kv_get

    assert kv_get(h.ctx, github_hub.addressed_key("EikanWang"), {})["pytorch/pytorch#1"]["labels"] == []
    github_hub._cache.clear()  # unchanged: not read again
    assert cat((await api.get("/api/v1/github/reviews")).json())[1] == "quiet" and calls.count("addressed") == 1
    talk["body"] = "@EikanWang does this look right now?"  # it changed (updatedAt moves): read again, a mention
    nodes[0]["updatedAt"] = "2099-01-02T00:00:00Z"
    github_hub._cache.clear()
    p1 = next(p for p in (await api.get("/api/v1/github/reviews")).json()["items"] if p["number"] == 1)
    assert p1["my_activity"] == "news" and p1["since_mine"] == ["mentions you"] and calls.count("addressed") == 2
    # the GitHub search box says the same
    found = (await api.get("/api/v1/github/search", params={"q": "xpu"})).json()["items"]
    assert next(p for p in found if p["number"] == 1)["since_mine"] == ["mentions you"] and calls.count("addressed") == 2
    # an approval: approved, nothing new (left out of the list unless "approved" is ticked)
    github_hub.note_mine("pytorch", "pytorch", 2, "APPROVED")
    r = (await api.get("/api/v1/github/reviews")).json()
    assert 2 not in cat(r) and r["approved_hidden"] == 1


def test_definition_patterns_find_definitions_not_uses():
    from backend.app import code_nav

    src = ["def gemm(a, b):", "    return gemm(a, b)", "class Gemm:", "GEMM_TILE = 16", "#define GEMM_TILE 16",
           "at::Tensor xpu_gemm(const at::Tensor& a) {", "at::Tensor xpu_gemm(const at::Tensor& a);", "  return xpu_gemm(a);",
           "Tensor& XpuOps::xpu_gemm(Tensor& out)", "struct Tile;", "struct Tile {", "- func: xpu_gemm(Tensor self) -> Tensor",
           "export function render<T>(x: T) {", "  if (render(x)) {"]
    hits = lambda s: [(r["line"], r["kind"]) for r in code_nav.definitions_in("f", enumerate(src, 1), s)]
    assert hits("gemm") == [(1, "def")]
    assert hits("Gemm") == [(3, "class")]
    assert hits("GEMM_TILE") == [(4, "variable"), (5, "macro")]
    assert [n for n, _ in hits("xpu_gemm")] == [6, 9, 12]
    assert hits("Tile") == [(11, "type")]
    assert hits("render") == [(13, "function")]
    ranked = code_nav.rank([{"path": p, "line": 1} for p in ("test/test_a.py", "torch/b.py", "torch/xpu/c.py", "torch/xpu/here.py")], "torch/xpu/here.py")
    assert [r["path"] for r in ranked] == ["torch/xpu/here.py", "torch/xpu/c.py", "torch/b.py", "test/test_a.py"]


async def test_go_to_definition_in_the_local_checkout_or_the_prs_files(running_app, tmp_path):
    import asyncio
    import subprocess

    from backend.app import github_cache

    def g(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    up = tmp_path / "upstream"
    (up / "lib").mkdir(parents=True)
    g(up, "init", "-q", "-b", "main")
    g(up, "config", "user.email", "t@e")
    g(up, "config", "user.name", "T")
    (up / "lib" / "util.py").write_text("def helper(x):\n    return x\n\ndef gone():\n    pass\n")
    (up / "gemm.py").write_text("from lib.util import helper\n")
    g(up, "add", "-A")
    g(up, "commit", "-qm", "base")
    g(up, "checkout", "-qb", "pr7")
    (up / "lib" / "util.py").write_text("def helper(x):\n    return x\n")
    (up / "gemm.py").write_text("from lib.util import helper\n\ndef fast(a):\n    return helper(a)\n")
    g(up, "commit", "-qam", "the PR")
    pr_sha = g(up, "rev-parse", "HEAD")
    g(up, "update-ref", "refs/pull/7/head", pr_sha)
    g(up, "checkout", "-q", "main")
    local = tmp_path / "checkout"
    g(tmp_path, "clone", "-q", str(up), str(local))

    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    detail = fake_pr_detail([])

    def graphql(q, v):
        r = detail(q, v)
        if "query PrDetail" in q:
            r["repository"]["pullRequest"]["commits"]["nodes"][0]["commit"]["oid"] = pr_sha
        return r

    h.ctx.extra["gh_graphql"] = graphql
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "gemm.py", "status": "modified", "additions": 3, "deletions": 0,
                                                   "patch": "@@ -1 +1,4 @@\n from lib.util import helper\n+\n+def fast(a):\n+    return helper(a)"}]
    api = h.api
    base = "/api/v1/github/pr/pytorch/pytorch/7"
    assert (await api.get(f"{base}/definition", params={"symbol": "a b"})).json()["error"]["code"] == "INVALID_SYMBOL"
    # no checkout: only the PR's changed files
    github_cache.file_put(h.ctx, "pytorch/pytorch", pr_sha, "gemm.py", g(up, "show", f"{pr_sha}:gemm.py") + "\n")
    r = (await api.get(f"{base}/definition", params={"symbol": "fast", "path": "gemm.py"})).json()
    assert r["scope"] == "pr-files" and [(x["path"], x["line"]) for x in r["results"]] == [("gemm.py", 3)] and "local checkout" in r["note"]
    assert (await api.get(f"{base}/definition", params={"symbol": "helper"})).json()["results"] == []
    # with the checkout: the whole repository at the PR's head; a name the PR removed: at the merge base
    await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": str(local), "remote": str(up)})
    await api.post(f"{base}/local-sync")
    for _ in range(100):
        if (await api.get(f"{base}/local-sync")).json()["state"] != "running":
            break
        await asyncio.sleep(0.1)
    r = (await api.get(f"{base}/definition", params={"symbol": "helper", "path": "gemm.py"})).json()
    assert r["scope"] == "repository" and r["note"] is None
    assert [(x["path"], x["line"], x["kind"], x["rev"]) for x in r["results"]] == [("lib/util.py", 1, "def", "head")]
    r = (await api.get(f"{base}/definition", params={"symbol": "gone"})).json()
    assert [(x["path"], x["line"], x["rev"]) for x in r["results"]] == [("lib/util.py", 4, "base")]
    # and the file to show it in
    s = (await api.get(f"{base}/source", params={"path": "lib/util.py"})).json()
    assert s["lines"] == ["def helper(x):", "    return x"]
    s = (await api.get(f"{base}/source", params={"path": "lib/util.py", "rev": "base"})).json()
    assert s["lines"][3] == "def gone():"
    assert (await api.get(f"{base}/source", params={"path": "../etc/passwd"})).json()["error"]["code"] == "INVALID_PATH"
