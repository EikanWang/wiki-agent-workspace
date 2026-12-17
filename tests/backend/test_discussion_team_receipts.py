"""A team answering a discussion: the receipt of the answer (agent_config.team_run) is the checked snapshot the run
worked on, unchanged by later edits of the team; a session chosen for a message keeps the team its preferences
resolve (that session's own preference included) unless a single agent is chosen."""

from __future__ import annotations

import json
from pathlib import Path

PREFS = "/api/v1/agent-preferences"


def last_turn(fake_env: Path) -> dict:
    return json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])


async def put_team(api, sid: str, name: str, model: str) -> None:
    member = {"id": "lead", "name": "Lead", "role": "Answer the question", "provider": "opencode", "model": model, "variant": "low"}
    r = await api.put(f"/api/v1/agent-systems/{sid}", json={"name": name, "agents": [member], "edges": [], "entry": "lead"})
    assert r.is_success, r.text


async def make_team(api, name: str = "Experts", model: str = "prov/member") -> str:
    sid = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()["id"]
    await put_team(api, sid, name, model)
    return sid


async def receipt(api, doc_id: str, thread_id: str, n: int = -1) -> dict:
    threads = (await api.get(f"/api/v1/documents/{doc_id}/threads")).json()["threads"]
    t = next(x for x in threads if x["id"] == thread_id)
    return [m for m in t["messages"] if m["role"] == "agent"][n]["agent_config"]


async def ran_team(api, job_id: str) -> str | None:
    events = await api.wait_job(job_id)
    assert events[-1]["type"] == "completed", events[-1]
    return next((e["payload"]["system_id"] for e in events if e["type"] == "agent_system"), None)


async def test_a_team_answers_receipt_keeps_its_name_and_members_after_the_team_is_edited(api, fake_env):
    team = await make_team(api)
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Explain.", "agent_config": {"system_id": team}})
    assert r.status_code == 201, r.text
    first = r.json()
    assert await ran_team(api, first["job_id"]) == team
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/member"
    run = (await receipt(api, doc["document_id"], first["thread_id"]))["team_run"]
    assert run["system_id"] == team and run["system_name"] == "Experts" and run["checked"] is True
    assert [(a["name"], a["model"]) for a in run["team_agents"]] == [("Lead", "prov/member")]

    await put_team(api, team, "Renamed", "prov/edited")
    run = (await receipt(api, doc["document_id"], first["thread_id"]))["team_run"]
    assert run["system_name"] == "Experts"  # the run as it was, not the team as it is now
    assert [(a["name"], a["model"]) for a in run["team_agents"]] == [("Lead", "prov/member")]

    # the discussion's next answer runs (and records) the edited team
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "And now?"})
    assert r.status_code == 201, r.text
    assert await ran_team(api, r.json()["job_id"]) == team
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/edited"
    run = (await receipt(api, doc["document_id"], first["thread_id"]))["team_run"]
    assert run["system_name"] == "Renamed" and run["team_agents"][0]["model"] == "prov/edited"
    assert (await receipt(api, doc["document_id"], first["thread_id"], 0))["team_run"]["system_name"] == "Experts"


async def test_a_chosen_session_keeps_the_team_of_its_preferences(api, fake_env):
    doc = await api.open_doc()
    ask = {"whole_document": True, "version_sha256": doc["sha256"]}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**ask, "question": "Start"})
    first = r.json()
    assert await ran_team(api, first["job_id"]) is None
    team = await make_team(api, "Session team", "prov/sessionteam")
    r = await api.put(PREFS, json={"feature": "discussion", "scope": "session", "session_id": first["session_id"], "config": {"system_id": team}})
    assert r.status_code == 200, r.text

    # a new discussion in that session (chosen explicitly): its session preference's team answers
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**ask, "question": "Here", "session_id": first["session_id"]})
    assert r.status_code == 201, r.text
    assert await ran_team(api, r.json()["job_id"]) == team
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/sessionteam"
    # a reply naming that session: the same
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Go on", "session_id": first["session_id"]})
    assert r.status_code == 201, r.text
    assert await ran_team(api, r.json()["job_id"]) == team

    # a single agent chosen explicitly (the legacy model picker, or the action clearing the team) is not overridden
    for extra in ({"model_choice": {"provider": "opencode", "model": "prov/solo"}},
                  {"agent_config": {"provider": "opencode", "model": "prov/solo", "system_id": ""}}):
        r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
            **ask, "question": "Alone", "session_id": first["session_id"], **extra})
        assert r.status_code == 201, r.text
        assert await ran_team(api, r.json()["job_id"]) is None
        assert last_turn(fake_env)["model"].split("#")[0] == "prov/solo"
        r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={
            "text": "Alone too", "session_id": first["session_id"], **extra})
        assert r.status_code == 201, r.text
        assert await ran_team(api, r.json()["job_id"]) is None
        assert last_turn(fake_env)["model"].split("#")[0] == "prov/solo"


async def test_a_chosen_session_keeps_the_feature_team(api, fake_env):
    doc = await api.open_doc()
    ask = {"whole_document": True, "version_sha256": doc["sha256"]}
    first = (await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**ask, "question": "Start"})).json()
    await api.wait_job(first["job_id"])
    team = await make_team(api, "Feature team", "prov/featureteam")
    r = await api.put(PREFS, json={"feature": "discussion", "scope": "feature", "config": {"system_id": team}})
    assert r.status_code == 200, r.text
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**ask, "question": "Here", "session_id": first["session_id"]})
    assert r.status_code == 201, r.text
    assert await ran_team(api, r.json()["job_id"]) == team
    assert (await receipt(api, doc["document_id"], r.json()["thread_id"]))["team_run"]["system_name"] == "Feature team"
