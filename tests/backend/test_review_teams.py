"""PR agent reviews answered by an agent team (Agent Studio → Teams): the PR tab's Agent review and a batch review
with a team chosen for them (or the review preference's team) run the team through the job manager, register the
review, turn its comments into suggestions in Files and its findings into a review round, and keep the team as the
review's receipt."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.app import batch_review
from backend.app.models import Job, JobEvent, Message

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance"))

from evidence_repo import make_repo  # noqa: E402
from scripted import comments_x, review_x  # noqa: E402
from test_agent_systems import agent, design, wait_run  # noqa: E402
from test_batch_review import _drain  # noqa: E402
from test_evidence import BASE, PR, setup_pr  # noqa: E402

PREFS = "/api/v1/agent-preferences"


@pytest.fixture
def repo(tmp_path):
    return make_repo(tmp_path / "flagrepo")


def _turns(fake_env: Path) -> list[dict]:
    p = fake_env / "opencode_turns.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


async def _setup(running_app, fake_env, repo):
    h = await running_app()
    api = h.api
    setup_pr(h, repo, repo["x"])
    assert (await api.get(BASE)).status_code == 200
    ws = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    await api.put("/api/v1/github/repo-wiki", json={"repo": "pytorch/pytorch", "workspace_id": ws})
    r = await api.put("/api/v1/github/local-repo", json={"repo": "pytorch/pytorch", "path": repo["path"], "update": False})
    assert r.status_code == 200, r.text
    (fake_env / "review_object.json").write_text(json.dumps({**review_x(repo, PR), "comments": comments_x(repo)}))
    team = await design(api, {"name": "Review team", "entry": "lead", "agents": [agent("lead"), agent("checker")],
                              "edges": [{"source": "lead", "target": "checker", "kind": "delegate"}]})
    return h, ws, team


async def _check_team_review(h, team: dict, job_id: str) -> dict:
    """The review ran as a run of `team` (a job of the job manager), was imported: suggestions, a round, the receipt."""
    api = h.api
    events = await api.wait_job(job_id)
    assert events[-1]["type"] == "completed", events[-3:]
    sysev = next(e["payload"] for e in events if e["type"] == "agent_system")
    assert sysev["system_id"] == team["id"] and sysev["name"] == "Review team"
    run = await wait_run(api, sysev["run_id"])
    assert run["status"] == "completed" and "waw-review" in run["task"] and "```waw-review" in run["result"]
    with h.ctx.db.read() as s:
        job = s.get(Job, job_id)
        # a turn of the job manager, dispatched to a run of the team (agent_dispatch.team_runner)
        assert job.kind == "turn" and job.status == "completed"
        jc = json.loads(job.context_json)
        assert jc["_agent_feature"] == "review" and jc["agent_config"]["system_id"] == team["id"]
        assert jc["agent_config"].get("dispatch") == "team"
        assert s.query(JobEvent).filter_by(job_id=job_id, type="agent_system").count() == 1
        steps = [s.get(Job, st["job_id"]) for st in run["steps"] if st.get("job_id")]
        assert steps and all(x.status == "completed" for x in steps)
    # the review is registered and imported: suggestions in Files, its findings a review round, the team as receipt
    c = (await api.get(f"{BASE}/comments")).json()
    r = next(x for x in c["agent_reviews"] if x["job_id"] == job_id)
    assert r["state"] == "done" and r["added"] > 0 and r["round"] == "R1" and r["findings"] == 7, r
    assert r["agent_config"]["system_id"] == team["id"]
    agent_drafts = [d for d in c["drafts"] if d["origin"] == "agent"]
    assert agent_drafts and all(d["decision"] == "proposed" for d in agent_drafts)
    assert any(d["path"] == "lib/launch.py" for d in agent_drafts)
    ev = (await api.get(f"{BASE}/evidence")).json()
    assert [x["id"] for x in ev["rounds"]] == ["R1"] and ev["rounds"][0]["source"] == "agent"
    with h.ctx.db.read() as s:
        m = s.get(Message, r["message_id"])
        assert "```waw-review" not in (m.content or "") and "suggested comment(s) were added to the diff" in m.content
    return r


async def test_the_pr_tabs_agent_review_with_a_team(running_app, workspace, fake_env, repo):
    h, ws, team = await _setup(running_app, fake_env, repo)
    api = h.api
    r = await api.post("/api/v1/github/pr/pytorch/pytorch/7/agent-review", json={
        "workspace_id": ws, "agent_config": {"system_id": team["id"], "instructions": "Focus on the bypass path."}})
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["agent_config"]["system_id"] == team["id"] and out["agent_config"]["instructions"] == "Focus on the bypass path."
    # running: the PR is being reviewed (a second one is refused)
    again = await api.post("/api/v1/github/pr/pytorch/pytorch/7/agent-review", json={"agent_config": {"system_id": team["id"]}})
    assert again.status_code == 409
    await _check_team_review(h, team, out["job_id"])
    run_id = next(e["payload"]["run_id"] for e in await api.wait_job(out["job_id"]) if e["type"] == "agent_system")
    run = (await api.get(f"/api/v1/agent-runs/{run_id}")).json()
    assert "Focus on the bypass path." in run["task"]  # the review's instructions reach the team


async def test_a_batch_review_with_a_team_and_the_review_preferences_team(running_app, workspace, fake_env, repo):
    h, ws, team = await _setup(running_app, fake_env, repo)
    api = h.api
    action = {"system_id": team["id"], "provider": "opencode", "model": "prov/team"}  # the team's agents run that model
    r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws,
                                                           "agent_config": action})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["system_id"] == team["id"]
    assert r.json()["status"]["agent_configs"]["pytorch/pytorch#7"] == action
    await _drain()
    assert batch_review.status()["failed"] == {}
    c = (await api.get(f"{BASE}/comments")).json()
    job_id = c["agent_reviews"][-1]["job_id"]
    got = await _check_team_review(h, team, job_id)
    assert got["agent_config"].get("team_model") == "prov/team"
    assert any(t["model"] == "prov/team" and "waw-review" in t["prompt"] for t in _turns(fake_env))

    # no choice: the team of the review preference answers the next review
    r = await api.put(PREFS, json={"feature": "review", "scope": "feature", "config": {"system_id": team["id"]}})
    assert r.status_code == 200, r.text
    r = await api.post("/api/v1/github/batch-review", json={"prs": [{"repo": "pytorch/pytorch", "number": 7}], "workspace_id": ws})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["system_id"] == team["id"]
    await _drain()
    assert batch_review.status()["failed"] == {}
    c = (await api.get(f"{BASE}/comments")).json()
    last = c["agent_reviews"][-1]
    assert last["job_id"] != job_id and last["state"] == "done" and last["agent_config"]["system_id"] == team["id"]
    with h.ctx.db.read() as s:
        assert json.loads(s.get(Job, last["job_id"]).context_json)["agent_config"]["dispatch"] == "team"
