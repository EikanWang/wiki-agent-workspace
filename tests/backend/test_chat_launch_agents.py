"""The agent chosen where a chat or discussion is started outside a wiki page (to-do, Repo Insights and AI Radar
discussions): the choice runs that discussion only, over the Wiki chat preferences, and its receipt is the message's."""

from __future__ import annotations

import json

from test_todos import make


def last_turn(fake_env) -> dict:
    return json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])


async def test_discussions_run_the_chosen_agent_over_chat_preferences(running_app, tmp_path, fake_env):
    from backend.app.insights import store

    h = await make(running_app, tmp_path)
    api = h.api
    r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "feature",
                                                        "config": {"provider": "opencode", "model": "prov/chats", "variant": "low"}})
    assert r.status_code == 200, r.text
    todo = (await api.post("/api/v1/todos", json={"items": [{"title": "Look at it"}]})).json()["added"][0]
    summary = store.index(h.ctx, "acme/proj")[0]["path"]
    once = {"provider": "opencode", "model": "prov/once", "variant": "high", "instructions": "Answer in one line."}
    starts = [
        ("/api/v1/todos/discuss", {"discussion": f"todo:{todo['id']}"}),
        ("/api/v1/insights/file/chat", {"path": summary}),
        ("/api/v1/radar/discuss", {"discussion": "digest:daily:2026-12-02"}),
    ]
    for url, body in starts:
        for action, model in ((None, "prov/chats"), (once, "prov/once")):  # the preferences, then a choice for one discussion
            r = await api.post(url, json={**body, **({"agent_config": action} if action else {})})
            assert r.status_code == 201, (url, r.text)
            events = await api.wait_job(r.json()["job_id"])
            assert events[-1]["type"] == "completed", (url, events[-1])
            turn = last_turn(fake_env)
            assert turn["model"].split("#")[0] == model, (url, turn["model"])
            assert (turn["prompt"].count(once["instructions"]) == 1) == (action is not None), url
            job = (await api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()
            assert job["agent_config"]["model"] == model, (url, job["agent_config"])
            threads = (await api.get(f"/api/v1/documents/{r.json()['document_id']}/threads",
                                     headers={"X-Workspace": r.json()["workspace_id"]})).json()["threads"]
            msg = next(m for t in threads if t["id"] == r.json()["thread_id"] for m in t["messages"] if m["role"] == "agent")
            assert msg["agent_config"]["model"] == model, url  # the receipt shown in the discussion panel


async def test_discussion_rejects_an_unavailable_agent(running_app, tmp_path):
    h = await make(running_app, tmp_path)
    todo = (await h.api.post("/api/v1/todos", json={"items": [{"title": "Look at it"}]})).json()["added"][0]
    r = await h.api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{todo['id']}", "agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE", r.text
    r = await h.api.post("/api/v1/radar/discuss", json={"discussion": "digest:daily:2026-12-02", "agent_config": {"bogus": "x"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR", r.text


async def _todo(api, title: str) -> str:
    return (await api.post("/api/v1/todos", json={"items": [{"title": title}]})).json()["added"][0]["id"]


async def _discuss(api, fake_env, body: dict, headers: dict | None = None) -> tuple[dict, dict]:
    r = await api.post("/api/v1/todos/discuss", json=body, headers=headers or {})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    return r.json(), last_turn(fake_env)


async def test_discussions_use_the_preferences_of_the_wiki_they_run_in(running_app, tmp_path, fake_env):
    from conftest import make_workspace

    h = await make(running_app, tmp_path)
    api = h.api
    primary = (await api.get("/api/v1/workspaces")).json()["workspaces"][0]["id"]
    other = tmp_path / "second-wiki"
    make_workspace(other)
    second = (await api.post("/api/v1/workspaces", json={"root": str(other), "name": "Second"})).json()["id"]
    for ws, model in ((primary, "prov/primary"), (second, "prov/second")):
        r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "project", "project": ws,
                                                            "config": {"provider": "opencode", "model": model}})
        assert r.status_code == 200, r.text
    looking = {"X-Workspace": second}  # the window's active folder is not where a new discussion goes
    a, b = await _todo(api, "First"), await _todo(api, "Second")
    look = (await api.get("/api/v1/todos/discussion", params={"key": f"todo:{a}"}, headers=looking)).json()
    assert look == {"discussion": None, "workspace_id": primary}  # the picker's project before the first discussion
    started, turn = await _discuss(api, fake_env, {"discussion": f"todo:{a}"}, looking)
    assert started["workspace_id"] == primary and turn["model"] == "prov/primary"
    started, turn = await _discuss(api, fake_env, {"discussion": f"todo:{b}", "workspace_id": second})
    assert started["workspace_id"] == second and turn["model"] == "prov/second"
    look = (await api.get("/api/v1/todos/discussion", params={"key": f"todo:{b}"})).json()
    assert look["workspace_id"] == second and look["discussion"]["default_session_id"]


async def test_later_discussions_continue_the_session_and_its_preference(running_app, tmp_path, fake_env):
    h = await make(running_app, tmp_path)
    api = h.api
    key = f"todo:{await _todo(api, 'Look at it')}"
    await _discuss(api, fake_env, {"discussion": key})
    sess = (await api.get("/api/v1/todos/discussion", params={"key": key})).json()["discussion"]["default_session_id"]
    assert sess
    r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "session", "session_id": sess,
                                                        "config": {"provider": "opencode", "model": "prov/session"}})
    assert r.status_code == 200 and r.json()["effective"]["model"] == "prov/session", r.text
    _, turn = await _discuss(api, fake_env, {"discussion": key})
    assert turn["model"] == "prov/session"
    _, turn = await _discuss(api, fake_env, {"discussion": key, "agent_config": {"provider": "opencode", "model": "prov/once"}})
    assert turn["model"] == "prov/once"
    _, turn = await _discuss(api, fake_env, {"discussion": key})  # the choice was for that discussion only
    assert turn["model"] == "prov/session"


async def test_a_team_answers_and_a_chosen_agent_overrides_it(running_app, tmp_path, fake_env):
    h = await make(running_app, tmp_path)
    api = h.api
    team = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    member = {"id": "lead", "name": "Lead", "role": "Answer the question", "provider": "opencode", "model": "prov/member"}
    r = await api.put(f"/api/v1/agent-systems/{team['id']}", json={"name": "Followers", "agents": [member], "edges": [], "entry": "lead"})
    assert r.is_success, r.text
    # the team chosen for one discussion
    started, turn = await _discuss(api, fake_env, {"discussion": f"todo:{await _todo(api, 'One')}", "agent_config": {"system_id": team["id"]}})
    assert turn["model"] == "prov/member"
    threads = (await api.get(f"/api/v1/documents/{started['document_id']}/threads")).json()["threads"]
    agent = next(m for t in threads if t["id"] == started["thread_id"] for m in t["messages"] if m["role"] == "agent")
    assert (agent.get("agent_system") or {}).get("system_id", team["id"]) == team["id"] and agent["agent_config"]["system_id"] == team["id"]
    # the team of the preferences, and one discussion with a single agent instead
    r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "feature", "config": {"system_id": team["id"]}})
    assert r.status_code == 200, r.text
    _, turn = await _discuss(api, fake_env, {"discussion": f"todo:{await _todo(api, 'Two')}"})
    assert turn["model"] == "prov/member"
    started, turn = await _discuss(api, fake_env, {"discussion": f"todo:{await _todo(api, 'Three')}",
                                                   "agent_config": {"provider": "opencode", "model": "prov/single", "system_id": ""}})
    assert turn["model"] == "prov/single"
    job = (await api.get(f"/api/v1/jobs/{started['job_id']}")).json()
    assert not job["agent_config"].get("system_id"), job["agent_config"]


async def test_a_choice_for_the_first_discussion_does_not_stick_to_the_material(running_app, tmp_path, fake_env):
    h = await make(running_app, tmp_path)
    api = h.api
    r = await api.put("/api/v1/agent-preferences", json={"feature": "chat", "scope": "feature", "config": {"provider": "opencode", "model": "prov/pref"}})
    assert r.status_code == 200, r.text
    key = f"todo:{await _todo(api, 'First choice')}"
    _, turn = await _discuss(api, fake_env, {"discussion": key, "agent_config": {"provider": "opencode", "model": "prov/once"}})
    assert turn["model"] == "prov/once"
    started, turn = await _discuss(api, fake_env, {"discussion": key})  # the next launch: the preferences again
    assert turn["model"] == "prov/pref", turn
    job = (await api.get(f"/api/v1/jobs/{started['job_id']}")).json()
    assert (job.get("agent_config") or {}).get("model") != "prov/once", job.get("agent_config")
