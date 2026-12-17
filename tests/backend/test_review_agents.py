"""The agent of review work: grouped diff reviews, PR agent reviews (single, batch, automatic), issue analyses (by
hand and automatic), review learning and the background priority turns run the agent chosen for the action or
configured for their feature, and report the configuration that ran."""

from __future__ import annotations

import json
import subprocess

import pytest
from pathlib import Path

from backend.app import batch_review, github_hub, issue_watch
from backend.app import review_learning as rl
from backend.app.models import AgentSession, Job

from test_auto_review import _refresh, queue_node
from test_auto_review import _setup as auto_setup
from test_batch_review import _drain
from test_batch_review import _setup as batch_setup
from test_github_hub import as_github, pr
from test_issue_watch import OWNER, issue_github
from test_review_priority import _queue_graphql, _settle

PREFS = "/api/v1/agent-preferences"
HEAD = "Additional instructions for this task"


def _turns(fake_env: Path) -> list[dict]:
    p = fake_env / "opencode_turns.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _model(t: dict) -> tuple[str | None, str | None]:
    """(model, variant) the fake CLI got: --variant, or the model's #variant suffix."""
    m = t.get("model")
    if m and "#" in m:
        m, v = m.split("#", 1)
        return m, v
    return m, t.get("variant")


def _jobs(ctx, **kw) -> list[tuple[Job, dict]]:
    with ctx.db.read() as s:
        return [(j, json.loads(j.context_json or "{}")) for j in s.query(Job).filter_by(**kw).order_by(Job.created_at).all()]


async def _feature(api, feature: str, config: dict) -> None:
    r = await api.put(PREFS, json={"feature": feature, "scope": "feature", "config": config})
    assert r.status_code == 200, r.text


async def test_grouped_diff_review_runs_the_chosen_agent_and_shows_it(api, workspace: Path, fake_env: Path):
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text().replace("- item two\n", "- item twoo\n"))
    await _feature(api, "diff", {"provider": "opencode", "model": "prov/diff"})
    c = (await api.post("/api/v1/reviews/comments", json={"path": "docs/guide.md", "line_no": 15, "line_text": "- item twoo",
                                                          "body": "Why this?"})).json()
    action = {"provider": "opencode", "model": "prov/once", "variant": "high", "instructions": "Answer in one sentence."}
    r = await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"agent_config": action})
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["agent_config"]["model"] == "prov/once" and out["agent_config"]["instructions"] == "Answer in one sentence."
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    t = _turns(fake_env)[-1]
    assert _model(t) == ("prov/once", "high") and HEAD in t["prompt"] and "Answer in one sentence." in t["prompt"]
    ctx = api.c._transport.app.state.ctx
    job, jc = next((j, x) for j, x in _jobs(ctx, kind="review") if j.id == out["job_id"])
    assert jc["_agent_feature"] == "diff" and jc["_agent_new"] is True and jc["_agent_action"] == action
    with ctx.db.read() as s:
        sess = s.get(AgentSession, job.session_id)
        assert (sess.model, sess.variant) == ("prov/once", "high")
    rv = (await api.get(f"/api/v1/reviews/{c['review_id']}")).json()
    assert rv["agent_config"]["model"] == "prov/once" and rv["agent_config"]["variant"] == "high"
    # no choice: the diff review preference, on a fresh session too
    c = (await api.post("/api/v1/reviews/comments", json={"path": "docs/guide.md", "line_no": 15, "line_text": "- item twoo",
                                                          "body": "Again?"})).json()
    out = (await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"agent_config": {"instructions": "Be brief."}})).json()
    await api.wait_job(out["job_id"])
    assert _model(_turns(fake_env)[-1])[0] == "prov/diff" and out["agent_config"]["model"] == "prov/diff"
    # a disabled provider is refused
    c = (await api.post("/api/v1/reviews/comments", json={"path": "docs/guide.md", "line_no": 15, "line_text": "x", "body": "?"})).json()
    r = await api.post(f"/api/v1/reviews/{c['review_id']}/submit", json={"agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"


async def test_single_and_batch_pr_reviews_run_the_chosen_agent(running_app, workspace, fake_env):
    h, ws = await batch_setup(running_app)
    api = h.api
    await _feature(api, "review", {"provider": "opencode", "model": "prov/review"})
    action = {"model": "prov/batch", "variant": "low", "instructions": "Look at the tests first.", "provider": "opencode"}
    r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws,
                                                           "agent_config": action})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/batch" and r.json()["agent_config"]["instructions"] == "Look at the tests first."
    st = r.json()["status"]
    assert st["agent_configs"].get("pytorch/pytorch#7") == action
    await _drain()
    assert batch_review.status()["failed"] == {} and batch_review.status()["agent_configs"] == {}
    t = next(x for x in _turns(fake_env) if "waw-review" in x["prompt"])
    assert _model(t) == ("prov/batch", "low") and "Look at the tests first." in t["prompt"]
    c = (await api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()
    run = c["agent_reviews"][-1]
    assert run["agent_config"]["model"] == "prov/batch" and run["agent_config"]["variant"] == "low"
    jc = json.loads(next(j for j, _ in _jobs(h.ctx) if j.id == run["job_id"]).context_json)
    assert jc["_agent_feature"] == "review"

    # the PR tab's Agent review with a choice of its own: at once, the review preference under it
    n = len(_turns(fake_env))
    r = await api.post("/api/v1/github/pr/pytorch/pytorch/8/agent-review", json={"workspace_id": ws, "agent_config": {"variant": "high"}})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/review" and r.json()["agent_config"]["variant"] == "high"
    await api.wait_job(r.json()["job_id"])
    assert _model(_turns(fake_env)[n]) == ("prov/review", "high")
    assert (await api.post("/api/v1/github/pr/pytorch/pytorch/8/agent-review", json={"agent_config": {"bogus": "x"}})).status_code in (400, 422)


async def test_automatic_reviews_use_the_review_preference(running_app, workspace, fake_env):
    h = await auto_setup(running_app, [queue_node(7)])
    await _feature(h.api, "review", {"provider": "opencode", "model": "prov/auto", "instructions": "Automatic: be terse."})
    q = await _refresh(h)
    assert q["auto_review"]["agent_config"]["model"] == "prov/auto"  # shown before any review starts
    h.ctx.extra["gh_auto_review"] = True
    await _refresh(h)
    await _drain()
    assert batch_review.status()["failed"] == {}
    t = next(x for x in _turns(fake_env) if "waw-review" in x["prompt"])
    assert _model(t)[0] == "prov/auto" and "Automatic: be terse." in t["prompt"]
    run = (kv := github_hub.import_agent_reviews(h.ctx, "pytorch", "pytorch", 7))[-1]
    assert kv and run["agent_config"]["model"] == "prov/auto"


async def test_issue_analyses_use_root_cause_by_hand_and_automatically(running_app, workspace, fake_env):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, OWNER)
    h.ctx.extra["gh_owner"] = lambda: OWNER
    h.ctx.extra["gh_graphql"] = issue_github([])
    h.ctx.extra["gh_issue_watch"] = True
    api = h.api
    await _feature(api, "root_cause", {"provider": "opencode", "model": "prov/rca"})
    await _feature(api, "review", {"provider": "opencode", "model": "prov/review"})
    r = (await api.get("/api/v1/github/reviews")).json()
    assert r["issues"]["auto"]["agent_config"]["model"] == "prov/rca"
    # by hand, with a choice of its own
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    r = await api.post("/api/v1/github/issue/pytorch/pytorch/4/analyze", json={"workspace_id": ws, "agent_config": {
        "variant": "high", "instructions": "Check the allocator."}})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/rca" and r.json()["agent_config"]["variant"] == "high"
    await _drain()
    t = next(x for x in _turns(fake_env) if "issue-4.md" in x["prompt"])
    assert _model(t) == ("prov/rca", "high") and "Check the allocator." in t["prompt"]
    st = issue_watch.analysis_states(h.ctx)["pytorch/pytorch#4"]
    assert st["state"] == "done" and st["agent_config"]["model"] == "prov/rca"
    jc = json.loads(next(j for j, _ in _jobs(h.ctx) if j.id == st["job_id"]).context_json)
    assert jc["_agent_feature"] == "root_cause"
    # automatic: the root-cause preference, not the review one
    h.ctx.extra["gh_issue_analysis"] = True
    await api.put("/api/v1/github/prefs", json={"issue_watch": {"per_hour": 1}})
    await _drain()
    auto = [v for v in issue_watch.analysis_states(h.ctx).values() if v.get("auto")]
    assert auto and all(v["agent_config"]["model"] == "prov/rca" for v in auto)


async def test_priority_turns_use_the_background_preference(running_app, fake_env):
    github_hub.reset_cache()
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    small = pr(1)
    small["title"] = "Fix prio-hint:P0"
    h.ctx.extra["gh_graphql"] = _queue_graphql({1: {"node": small, "body": "x"}})
    h.ctx.extra["gh_pr_files"] = lambda o, r, n: [{"filename": "a.cpp", "status": "modified", "additions": 1, "deletions": 1,
                                                    "patch": "@@ -1 +1 @@\n-a\n+b"}]
    api = h.api
    await _feature(api, "background", {"provider": "opencode", "model": "prov/bg", "variant": "low", "instructions": "Priority only."})
    levels = [dict(lv) for lv in (await api.get("/api/v1/github/reviews")).json()["prefs"]["priority_levels"]]
    levels[0]["descriptions"] = ["Crashes"]
    r = await api.put("/api/v1/github/prefs", json={"priority_levels": levels, "priority_agent": {
        "enabled": True, "summary": {}, "decision": {"provider": "opencode", "variant": "high"}}})
    assert r.status_code == 200, r.text
    await api.get("/api/v1/github/reviews")
    await _settle(api)
    t = next(x for x in _turns(fake_env) if x["prompt"].startswith("WAW-PRIORITY-DECISION"))
    assert _model(t) == ("prov/bg", "high") and "Priority only." in t["prompt"]
    res = (await api.get("/api/v1/github/priority/pr/pytorch/pytorch/1")).json()["result"]
    assert res["level"] == "P0" and res["agent_config"]["model"] == "prov/bg" and res["agent_config"]["variant"] == "high"
    jc = [x for _, x in _jobs(h.ctx, kind="priority")]
    assert jc and all(x["_agent_feature"] == "background" and x["_agent_new"] is True for x in jc)


async def test_learning_turns_use_the_learning_preference_and_the_actions_choice(running_app, workspace, fake_env):
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    api = h.api
    await _feature(api, "learning", {"provider": "opencode", "model": "prov/learn"})
    body = {"repo": "pytorch/pytorch", "body": "Check the guard.", "path": "a.cpp"}
    r = await api.post("/api/v1/review-learning/teach/draft", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["text"].startswith("Learned:") and r.json()["agent_config"]["model"] == "prov/learn"
    assert _model(_turns(fake_env)[-1])[0] == "prov/learn"
    r = await api.post("/api/v1/review-learning/teach/draft", json={**body, "agent_config": {
        "model": "prov/teach", "variant": "high", "provider": "opencode", "instructions": "One sentence."}})
    assert r.status_code == 200, r.text
    t = _turns(fake_env)[-1]
    assert _model(t) == ("prov/teach", "high") and t["prompt"].startswith("WAW-REVIEW-TEACH") and "One sentence." in t["prompt"]
    assert r.json()["agent_config"]["model"] == "prov/teach"
    jc = [x for _, x in _jobs(h.ctx, kind="priority")]
    assert jc and all(x["_agent_feature"] == "learning" for x in jc)
    # the settings' choice is the action over the preference
    await api.put("/api/v1/review-learning/settings", json={"model": {"mode": "agent", "provider": "opencode", "model": "prov/settings"}})
    r = await api.post("/api/v1/review-learning/teach/draft", json=body)
    assert r.json()["agent_config"]["model"] == "prov/settings"
    assert rl.load_settings(h.ctx)["model"]["model"] == "prov/settings"


async def test_a_one_off_agent_never_leaks_into_the_next_review_of_the_same_pr_or_issue(running_app, workspace, fake_env):
    h, ws = await batch_setup(running_app)
    api = h.api
    await _feature(api, "review", {"provider": "opencode", "model": "prov/review"})
    sessions = []
    for cfg, want in (({"provider": "opencode", "model": "prov/once", "variant": "high"}, ("prov/once", "high")), (None, ("prov/review", None)),
                      ({"instructions": "Again."}, ("prov/review", None))):
        n = len(_turns(fake_env))
        r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws,
                                                               **({"agent_config": cfg} if cfg else {})})
        assert r.status_code == 202, r.text
        await _drain()
        assert batch_review.status()["failed"] == {}
        t = next(x for x in _turns(fake_env)[n:] if "waw-review" in x["prompt"])
        assert _model(t) == want, (cfg, t["model"])
        run = (await api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()["agent_reviews"][-1]
        assert run["agent_config"]["model"] == want[0]
        with h.ctx.db.read() as s:
            sessions.append(s.get(Job, run["job_id"]).session_id)
    assert len(set(sessions)) == 3  # each review on its own session

    # an issue analysed again after a one-off choice: the root-cause preference again, on another session
    h.ctx.extra["gh_graphql"] = issue_github([])
    await _feature(api, "root_cause", {"provider": "opencode", "model": "prov/rca"})
    got = []
    for cfg in ({"provider": "opencode", "model": "prov/rca-once"}, None):
        n = len(_turns(fake_env))
        r = await api.post("/api/v1/github/issue/pytorch/pytorch/4/analyze", json={"workspace_id": ws, **({"agent_config": cfg} if cfg else {})})
        assert r.status_code == 202, r.text
        await _drain()
        st = issue_watch.analysis_states(h.ctx)["pytorch/pytorch#4"]
        assert st["state"] == "done", st
        t = next(x for x in _turns(fake_env)[n:] if "issue-4.md" in x["prompt"])
        with h.ctx.db.read() as s:
            got.append((_model(t)[0], s.get(Job, st["job_id"]).session_id))
    assert [m for m, _ in got] == ["prov/rca-once", "prov/rca"] and got[0][1] != got[1][1]


def test_learnings_action_over_its_settings_keeps_a_model_with_its_agent():
    saved = {"provider": "opencode", "model": "prov/a", "variant": "high"}
    assert rl.over(saved, {"provider": "codex"}) == {"provider": "codex"}
    assert rl.over(saved, {"provider": "codex", "model": "gpt-x"}) == {"provider": "codex", "model": "gpt-x"}
    assert rl.over(saved, {"model": "prov/b"}) == {"provider": "opencode", "model": "prov/b"}
    assert rl.over(saved, {"variant": "low", "instructions": "x"}) == {**saved, "variant": "low", "instructions": "x"}
    assert rl.over(saved, {"provider": "opencode"}) == saved
    assert rl.over(saved, {"model": ""}) == {"provider": "opencode", "model": ""}  # cleared: the agent's default model
    assert rl.over(saved, {}) == saved


async def test_learning_action_naming_another_agent_drops_the_settings_model(running_app, workspace, fake_env):
    h = await running_app()
    as_github(h, "EikanWang")
    h.ctx.extra["gh_owner"] = lambda: "EikanWang"
    api = h.api
    await api.put("/api/v1/review-learning/settings", json={"model": {"mode": "agent", "provider": "opencode", "model": "prov/settings", "variant": "high"}})
    body = {"repo": "pytorch/pytorch", "body": "Check the guard.", "path": "a.cpp"}
    r = await api.post("/api/v1/review-learning/teach/draft", json={**body, "agent_config": {"provider": "opencode", "model": "prov/other"}})
    assert r.status_code == 200, r.text
    assert _model(_turns(fake_env)[-1]) == ("prov/other", None) and "variant" not in r.json()["agent_config"]
    # the Insights endpoint: its receipt names it
    await api.put("/api/v1/review-learning/settings", json={"model": {"mode": "api"}})
    h.ctx.extra["insights_llm"] = lambda *a, **k: '{"text": "Learned: check guards."}'
    r = await api.post("/api/v1/review-learning/teach/draft", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["agent_config"] == {"endpoint": "insights"}


async def test_priority_caches_follow_the_resolved_summary_and_decision_agents(running_app, fake_env):
    from backend.app import review_priority as rp

    h = await running_app()
    api = h.api
    item = {"repo": "pytorch/pytorch", "number": 1, "updated_at": "u", "title": "t", "labels": []}
    prefs = {"priority_levels": [{"id": "P0", "name": "P0", "descriptions": ["x"]}], "priority_agent": {"decision": {}}}
    await _feature(api, "background", {"provider": "opencode", "model": "prov/bg"})
    k1 = rp.agent_key(h.ctx, {})
    f1 = rp.fingerprint(item, prefs, k1)
    await _feature(api, "background", {"provider": "opencode", "model": "prov/bg", "instructions": "Be strict."})
    k2 = rp.agent_key(h.ctx, {})
    assert k2 != k1 and rp.fingerprint(item, prefs, k2) != f1  # the saved instructions changed: decide again
    await _feature(api, "background", {"provider": "opencode", "model": "prov/bg2", "instructions": "Be strict."})
    assert rp.agent_key(h.ctx, {}) not in (k1, k2)
    assert rp.agent_key(h.ctx, {"model": "prov/bg2", "provider": "opencode"}) == rp.agent_key(h.ctx, {})  # the same resolved agent
    assert rp.agent_key(h.ctx, {"variant": "high"}) != rp.agent_key(h.ctx, {})


async def test_reviews_and_analyses_use_the_preferences_of_the_wiki_they_run_in(running_app, workspace, fake_env, tmp_path):
    from conftest import make_workspace

    h, primary = await batch_setup(running_app)
    api = h.api
    other = tmp_path / "second-wiki"
    make_workspace(other)
    second = (await api.post("/api/v1/workspaces", json={"root": str(other), "name": "Second"})).json()["id"]
    for feature in ("review", "root_cause"):
        for ws, model in ((primary, f"prov/{feature}-primary"), (second, f"prov/{feature}-second")):
            r = await api.put(PREFS, json={"feature": feature, "scope": "project", "project": ws, "config": {"provider": "opencode", "model": model}})
            assert r.status_code == 200, r.text
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": primary})
    looking = {"X-Workspace": second}  # the window's active wiki is not the repository's

    # the PR tab: the repository's wiki
    n = len(_turns(fake_env))
    r = await api.post("/api/v1/github/pr/pytorch/pytorch/7/agent-review", json={"workspace_id": primary}, headers=looking)
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/review-primary"
    await api.wait_job(r.json()["job_id"])
    assert _model(next(t for t in _turns(fake_env)[n:] if "waw-review" in t["prompt"]))[0] == "prov/review-primary"

    # a batch started from the second wiki: the PR runs in its repository's wiki, with that wiki's preferences
    n = len(_turns(fake_env))
    r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 8}], "workspace_id": second}, headers=looking)
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["agent_config"]["model"] == "prov/review-second"  # (the wiki the request named)
    assert out["agent_configs"]["pytorch/pytorch#8"]["model"] == "prov/review-primary"
    await _drain()
    assert batch_review.status()["failed"] == {}
    assert _model(next(t for t in _turns(fake_env)[n:] if "waw-review" in t["prompt"]))[0] == "prov/review-primary"
    # a repository without a wiki: the one given (the second)
    from backend.app.models import GithubRepoWiki

    with h.ctx.db.write() as s:
        s.query(GithubRepoWiki).filter_by(repo="pytorch/pytorch").delete()
    n = len(_turns(fake_env))
    r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 9}], "workspace_id": second}, headers=looking)
    assert r.status_code == 202, r.text
    assert r.json()["agent_configs"] == {} and r.json()["agent_config"]["model"] == "prov/review-second"
    await _drain()
    assert batch_review.status()["failed"] == {}
    assert _model(next(t for t in _turns(fake_env)[n:] if "waw-review" in t["prompt"]))[0] == "prov/review-second"

    # an issue's analysis: its repository's wiki, not the one the request names
    h.ctx.extra["gh_graphql"] = issue_github([])
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": primary})
    n = len(_turns(fake_env))
    r = await api.post("/api/v1/github/issue/pytorch/pytorch/4/analyze", json={"workspace_id": second}, headers=looking)
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/root_cause-primary"
    await _drain()
    assert _model(next(t for t in _turns(fake_env)[n:] if "issue-4.md" in t["prompt"]))[0] == "prov/root_cause-primary"


async def test_priority_summaries_are_part_of_the_fingerprint_and_keep_their_receipt(running_app, fake_env, monkeypatch):
    from backend.app import review_priority as rp

    h = await running_app()
    api = h.api
    await _feature(api, "background", {"provider": "opencode", "model": "prov/bg"})
    item = {"repo": "pytorch/pytorch", "number": 1, "updated_at": "u", "title": "t", "labels": []}
    prefs = {"priority_levels": [{"id": "P0", "name": "P0", "descriptions": ["x"]}],
             "priority_agent": {"decision": {}, "summary": {}}}
    f1 = rp.fingerprint(item, prefs, rp.agents_key(h.ctx, prefs))
    prefs["priority_agent"]["summary"] = {"model": "prov/sum", "provider": "opencode"}
    assert rp.fingerprint(item, prefs, rp.agents_key(h.ctx, prefs)) != f1  # another summary agent: decide again

    calls = []

    async def turn(ctx, choice, prompt, title, *, feature=None, receipt=None):
        calls.append(choice)
        if receipt is not None:
            receipt.clear()
            receipt.update({"provider": "opencode", "model": "prov/sum"})
        return json.dumps({"files": [{"id": "f0", "summary": "sum"}]})  # the one file

    monkeypatch.setattr(rp, "run_turn", turn)
    files = [{"path": "a.py", "status": "modified", "additions": 1, "deletions": 0, "unified": "@@ -1 +1 @@\n-a\n+b\n"}]
    pr = {"repo": "pytorch/pytorch", "number": 1, "title": "t", "body": ""}
    first: dict = {}
    got = await rp.summarize_files(h.ctx, pr, files, prefs["priority_agent"]["summary"], first)
    assert got and first["model"] == "prov/sum" and len(calls) == 1
    again: dict = {}
    assert await rp.summarize_files(h.ctx, pr, files, prefs["priority_agent"]["summary"], again) == got
    assert len(calls) == 1 and again == first  # all from the cache: still says what summarized them


async def test_a_new_review_of_a_pr_with_outstanding_suggestions_is_running_and_guarded(running_app, workspace, fake_env):
    h, ws = await batch_setup(running_app)
    api = h.api
    url = "/api/v1/github/pr/pytorch/pytorch/7/agent-review"
    r = await api.post(url, json={"workspace_id": ws})
    assert r.status_code == 202, r.text
    await api.wait_job(r.json()["job_id"])
    c = (await api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()
    assert any(d["origin"] == "agent" and d["decision"] == "proposed" for d in c["drafts"])
    assert github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]["state"] == "waiting"

    # reviewed again while its suggestions wait: running (not waiting), and a third review is refused
    r = await api.post(url, json={"workspace_id": ws})
    assert r.status_code == 202, r.text
    st = github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]
    assert st["state"] == "running" and st["proposed"] > 0, st
    assert (await api.post(url, json={"workspace_id": ws})).status_code == 409
    b = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws})
    assert b.status_code == 202 and b.json()["queued"] == [] and b.json()["skipped"], b.text
    await api.wait_job(r.json()["job_id"])
    assert github_hub.agent_review_states(h.ctx)["pytorch/pytorch#7"]["state"] == "waiting"


async def test_automatic_statuses_show_what_each_wiki_runs_with(running_app, workspace, fake_env, tmp_path):
    from conftest import make_workspace

    from backend.app import auto_review

    h, primary = await batch_setup(running_app)
    api = h.api
    other = tmp_path / "second-wiki"
    make_workspace(other)
    second = (await api.post("/api/v1/workspaces", json={"root": str(other), "name": "Second"})).json()["id"]
    for feature in ("review", "root_cause"):
        for ws, model in ((primary, f"prov/{feature}-primary"), (second, f"prov/{feature}-second")):
            await api.put(PREFS, json={"feature": feature, "scope": "project", "project": ws, "config": {"provider": "opencode", "model": model}})
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": primary})
    await api.put("/api/v1/github/repo-wiki", json={"repo": "intel/torch-xpu-ops", "workspace_id": second})
    for st, feature in ((auto_review.status(h.ctx, "EikanWang"), "review"), (issue_watch.status(h.ctx, "EikanWang"), "root_cause")):
        scopes = {x["workspace_id"]: x for x in st["agent_scopes"]}
        assert scopes[primary]["repos"] == ["pytorch/pytorch"] and scopes[primary]["agent_config"]["model"] == f"prov/{feature}-primary"
        assert scopes[second]["repos"] == ["intel/torch-xpu-ops"] and scopes[second]["agent_config"]["model"] == f"prov/{feature}-second"
        assert sum(x["fallback"] for x in scopes.values()) == 1
        fb = next(x for x in scopes.values() if x["fallback"])
        assert st["agent_config"] == fb["agent_config"]  # repositories without a wiki: the default wiki's


async def test_simultaneous_manual_reviews_of_a_pr_start_once(running_app, workspace, fake_env, monkeypatch):
    import asyncio

    h, ws = await batch_setup(running_app)
    api = h.api
    real = batch_review.start_review
    started = []
    preparing, release = asyncio.Event(), asyncio.Event()

    async def slow(ctx, item):  # a slow GitHub: the review is registered only after this
        started.append(item["number"])
        preparing.set()
        await release.wait()
        return await real(ctx, item)

    monkeypatch.setattr(batch_review, "start_review", slow)
    url = "/api/v1/github/pr/pytorch/pytorch/7/agent-review"
    first = asyncio.create_task(api.post(url, json={"workspace_id": ws}))
    try:
        await asyncio.wait_for(preparing.wait(), timeout=10)
        assert batch_review.status()["running"] == {"pytorch/pytorch#7": "preparing"}
        second = await api.post(url, json={"workspace_id": ws})
        assert second.status_code == 409, second.text
        b = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws})
        assert b.json()["queued"] == [] and b.json()["skipped"], b.text
    finally:
        release.set()
        r = await first
    assert r.status_code == 202, r.text
    assert started == [7] and batch_review.status()["running"] == {}  # released once registered
    assert (await api.post(url, json={"workspace_id": ws})).status_code == 409  # now the registered review guards it
    await api.wait_job(r.json()["job_id"])

    # a start that fails releases the PR
    async def broken(ctx, item):
        raise RuntimeError("GitHub is down")

    monkeypatch.setattr(batch_review, "start_review", broken)
    with pytest.raises(RuntimeError):
        await api.post("/api/v1/github/pr/pytorch/pytorch/8/agent-review", json={"workspace_id": ws})
    assert "pytorch/pytorch#8" not in batch_review.status()["running"]


async def test_a_priority_result_is_kept_under_the_configuration_it_ran_with(running_app, fake_env, monkeypatch):
    from backend.app import review_priority as rp

    h = await running_app()
    api = h.api
    await _feature(api, "background", {"provider": "opencode", "model": "prov/before"})
    # this test's own priority settings, stored like the ⚙ saves them (not a patched module attribute): the fake agent
    # answers the level a "prio-hint:" in the prompt names, so the real turn below decides P0 whatever else runs
    from backend.app.kv import kv_put

    kv_put(h.ctx, "github_hub_prefs", {
        "priority_levels": [{"id": "P0", "name": "P0", "descriptions": ["urgent prio-hint:P0"]},
                            {"id": "P1", "name": "P1", "descriptions": []}, {"id": "P2", "name": "P2", "descriptions": []}],
        "priority_default": "P1", "priority_agent": {"enabled": True, "decision": {}, "summary": {}}})
    from backend.app.github_hub import load_prefs

    prefs = load_prefs(h.ctx)
    assert [lv["id"] for lv in prefs["priority_levels"]] == ["P0", "P1", "P2"] and prefs["priority_agent"]["enabled"]
    item = {"repo": "pytorch/pytorch", "number": 1, "updated_at": "u", "title": "t", "labels": []}

    async def fetch(ctx, it):
        return {"pr": {"repo": "pytorch/pytorch", "number": 1, "title": "t", "body": ""},
                "files": [{"path": "a.py", "status": "modified", "additions": 1, "deletions": 0, "unified": "@@ -1 +1 @@\n-a\n+b\n"}]}

    real_turn = rp.run_turn

    async def turn(ctx, choice, prompt, title, *, feature=None, receipt=None):
        dispatched = rp.agent_cfg(ctx, choice)  # what the job is queued with
        # the defaults change while the agent answers
        await _feature(api, "background", {"provider": "opencode", "model": "prov/after"})
        if receipt is not None:
            receipt.clear()
            receipt.update(dispatched)
        return '{"level": "P0", "reason": "r", "matched": ""}'

    monkeypatch.setattr(rp, "_fetch_pr", fetch)
    monkeypatch.setattr(rp, "run_turn", turn)
    res = await rp.classify(h.ctx, item)
    assert res["agent_config"]["model"] == "prov/before"
    # kept under the configuration that ran, so the changed defaults decide it again
    await _feature(api, "background", {"provider": "opencode", "model": "prov/before"})
    assert res["fingerprint"] == rp.fingerprint(item, prefs, rp.agents_key(h.ctx, prefs))
    await _feature(api, "background", {"provider": "opencode", "model": "prov/after"})
    assert rp.needs_agent(item, prefs, rp.results(h.ctx)["pytorch/pytorch#1"], rp.agents_key(h.ctx, prefs))

    # a real turn's receipt keys the same as the configuration resolved for it (no endless re-classifying)
    monkeypatch.setattr(rp, "run_turn", real_turn)
    n = len(_turns(fake_env))
    res = await rp.classify(h.ctx, item)
    assert res["level"] == "P0" and res["agent_config"]["model"] == "prov/after"
    t = next(x for x in _turns(fake_env)[n:] if x["prompt"].startswith("WAW-PRIORITY-DECISION"))
    assert _model(t) == ("prov/after", None) and "prio-hint:P0" in t["prompt"]  # this test's fake agent and prompt
    assert not rp.needs_agent(item, prefs, rp.results(h.ctx)["pytorch/pytorch#1"], rp.agents_key(h.ctx, prefs))


async def test_a_summary_pass_runs_one_configuration_even_when_the_preferences_change_midway(running_app, fake_env, monkeypatch):
    from backend.app import review_priority as rp

    h = await running_app()
    api = h.api
    await _feature(api, "background", {"provider": "opencode", "model": "prov/before"})
    real_turn = rp.run_turn
    calls = []

    async def turn(ctx, choice, prompt, title, *, feature=None, receipt=None):
        out = await real_turn(ctx, choice, prompt, title, feature=feature, receipt=receipt)
        calls.append(dict(receipt or {}))
        if len(calls) == 1:  # the defaults change between two batches of the pass
            await _feature(api, "background", {"provider": "opencode", "model": "prov/after", "variant": "high",
                                               "instructions": "Later."})
        return out

    monkeypatch.setattr(rp, "run_turn", turn)
    big = "@@ -1 +1 @@\n" + "".join(f"+line {i} {'x' * 80}\n" for i in range(rp.BATCH_CHARS // 90))
    files = [{"path": f"f{i}.py", "status": "modified", "additions": 1, "deletions": 0, "unified": big} for i in range(2)]
    pr = {"repo": "pytorch/pytorch", "number": 1, "title": "t", "body": ""}
    n = len(_turns(fake_env))
    receipt: dict = {}
    got = await rp.summarize_files(h.ctx, pr, files, {}, receipt)
    assert len(got) == 2 and len(calls) >= 2, calls  # several batches
    turns = [t for t in _turns(fake_env)[n:] if t["prompt"].startswith("WAW-PRIORITY-SUMMARY")]
    assert len(turns) == len(calls) and {_model(t) for t in turns} == {("prov/before", None)}  # every batch: the start's
    assert all("Later." not in t["prompt"] for t in turns)
    assert {c["model"] for c in calls} == {"prov/before"} and receipt["model"] == "prov/before"
    assert "variant" not in receipt and not receipt.get("instructions")
    # cached under the configuration it ran: the new defaults summarize again
    before = rp.cfg_key({"provider": "opencode", "model": "prov/before"})
    cache = rp.kv_get(h.ctx, rp.SUMMARIES_KEY, {})
    assert sum(k.startswith(before + ":") for k in cache) == 2
    assert rp.agent_key(h.ctx, {}) != before
