"""Cross-check the visible configuration against the provider invocation, including after a reset."""

import json


async def test_feature_project_and_one_turn_choices_match_execution_and_history(api, fake_env):
    doc = await api.open_doc()
    prefs = "/api/v1/agent-preferences"
    path = f"/api/v1/documents/{doc['document_id']}"

    async def save(scope, config):
        r = await api.put(prefs, json={"feature": "discussion", "scope": scope, "config": config})
        assert r.status_code == 200, r.text
        return r.json()["effective"]

    async def check_turn(response, model, variant, instructions):
        assert response.is_success, response.text
        job = response.json()["job_id"]
        events = await api.wait_job(job)
        assert events[-1]["type"] == "completed", events[-1]
        turn = json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])
        assert turn["model"] in (model, f"{model}#{variant}")
        assert turn["variant"] == variant or turn["model"].endswith(f"#{variant}")
        if instructions:
            assert turn["prompt"].count(instructions) == 1
        else:
            assert "Use metric units." not in turn["prompt"]
            assert "Include a conversion table." not in turn["prompt"]
        return f"/api/v1/jobs/{job}"

    await save("feature", {"provider": "opencode", "model": "prov/feature", "variant": "low"})
    current = await save("project", {"provider": "opencode", "model": "prov/project", "variant": "high",
                                     "instructions": "Use metric units."})
    assert current["model"] == "prov/project"
    r = await api.post(path + "/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                                              "question": "How far is it?"})
    first = await check_turn(r, "prov/project", "high", "Use metric units.")
    tid = (await api.threads(doc["document_id"]))["threads"][0]["id"]
    action = {"model": "prov/once", "variant": "low", "instructions": "Include a conversion table."}
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "Convert it.", "agent_config": action})
    second = await check_turn(r, "prov/once", "low", action["instructions"])
    assert (await save("project", {}))["model"] == "prov/feature"
    reset = await api.post(path + "/threads", json={"whole_document": True, "version_sha256": doc["sha256"],
                                                  "question": "Try another example.", "session_id": "new"})
    await check_turn(reset, "prov/feature", "low", None)
    await save("feature", {})
    for path, model in ((first, "prov/project"), (second, "prov/once")):
        job = (await api.get(path)).json()
        assert job["agent_config"]["model"] == model


async def test_inherited_team_keeps_member_model_and_action_override_is_temporary(api, fake_env):
    team = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    member = {"id": "lead", "name": "Lead", "role": "Answer the question", "provider": "opencode",
              "model": "prov/member", "variant": "low"}
    r = await api.put(f"/api/v1/agent-systems/{team['id']}", json={
        "name": "Documentation experts", "agents": [member], "edges": [], "entry": "lead"})
    assert r.is_success, r.text
    await api.put("/api/v1/agent-defaults", json={"provider": "opencode", "model": "prov/personal", "variant": "high"})
    r = await api.put("/api/v1/agent-preferences", json={"scope": "feature", "feature": "discussion",
                                                        "config": {"system_id": team["id"]}})
    assert r.is_success, r.text
    doc = await api.open_doc()
    for action, model in [({}, "prov/member"), ({"provider": "opencode", "model": "prov/once", "variant": "low"},
                                               "prov/once"), ({}, "prov/member")]:
        r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
            "whole_document": True, "version_sha256": doc["sha256"], "question": "Explain the guide.",
            "agent_config": action})
        assert r.is_success, r.text
        events = await api.wait_job(r.json()["job_id"])
        assert events[-1]["type"] == "completed", events[-1]
        job = (await api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()
        assert job["agent_config"]["system_id"] == team["id"]
        turn = json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])
        assert turn["model"] in (model, model + "#low")
        assert turn["variant"] == "low" or turn["model"].endswith("#low")
