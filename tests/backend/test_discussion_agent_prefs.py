"""Agent preferences in discussions, chats, side questions, retries and diff questions: the message's action (agent_config)
over the inherited preferences, the existing choices kept, and the configuration each answer ran with."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

PREFS = "/api/v1/agent-preferences"


async def save(api, feature: str, scope: str, config: dict) -> None:
    r = await api.put(PREFS, json={"feature": feature, "scope": scope, "config": config})
    assert r.status_code == 200, r.text


def last_turn(fake_env: Path) -> dict:
    return json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])


def answer(threads: dict, thread_id: str, n: int = -1) -> dict:
    t = next(x for x in threads["threads"] if x["id"] == thread_id)
    return [m for m in t["messages"] if m["role"] == "agent"][n]


async def test_unconfigured_discussion_keeps_its_session_and_records_what_ran(api, fake_env):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "What is this?"})
    assert r.status_code == 201, r.text
    first = r.json()
    assert (await api.wait_job(first["job_id"]))[-1]["type"] == "completed"
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "And then?"})
    assert (await api.wait_job(r.json()["job_id"]))[-1]["type"] == "completed"
    assert r.json()["session_id"] == first["session_id"]  # the same conversation, as before
    assert "Additional instructions" not in last_turn(fake_env)["prompt"]
    got = answer(await api.threads(doc["document_id"]), first["thread_id"])
    assert got["agent_config"]["provider"] == "opencode" and "instructions" not in got["agent_config"]
    assert got["agent_config"]["feature"] == "discussion"


async def test_action_instructions_keep_the_session_and_retry_repeats_the_action(api, fake_env):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Summarize."})
    first = r.json()
    await api.wait_job(first["job_id"])
    action = {"instructions": "Answer in exactly three bullets."}
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Again [[fail:boom]]", "agent_config": action})
    assert r.status_code == 201, r.text
    assert r.json()["session_id"] == first["session_id"]  # instructions alone: the same session
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["prompt"].count(action["instructions"]) == 1
    failed = answer(await api.threads(doc["document_id"]), first["thread_id"])
    assert failed["status"] == "failed" and failed["agent_config"]["instructions"] == action["instructions"]
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/retry", json={"message_id": failed["id"]})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["prompt"].count(action["instructions"]) == 1  # the retried turn's action again


async def test_chat_side_question_uses_chat_preferences_on_its_new_session(api, fake_env):
    c = (await api.post("/api/v1/chats", json={"title": "Prefs"})).json()
    doc = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Tell me about the docs."})
    main = r.json()
    await api.wait_job(main["job_id"])
    await save(api, "chat", "feature", {"provider": "opencode", "model": "prov/chatty", "variant": "low",
                                        "instructions": "Be brief."})
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "version_sha256": doc["sha256"], "question": "Explain that part", "quote": "echo", "side_of": main["thread_id"]})
    assert r.status_code == 201, r.text
    side = r.json()
    await api.wait_job(side["job_id"])
    turn = last_turn(fake_env)
    assert turn["model"] in ("prov/chatty", "prov/chatty#low") and turn["prompt"].count("Be brief.") == 1
    assert side["session_id"] != main["session_id"]
    got = answer(await api.threads(doc["document_id"]), side["thread_id"])
    assert got["agent_config"]["model"] == "prov/chatty" and got["agent_config"]["feature"] == "chat"
    # the chat's own existing session keeps its model (only its instructions are inherited)
    r = await api.post(f"/api/v1/threads/{main['thread_id']}/messages", json={"text": "More?"})
    assert r.json()["session_id"] == main["session_id"]
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["prompt"].count("Be brief.") == 1
    # the legacy model picker still chooses the model (with the action's instructions); both pickers choosing one is refused
    r = await api.post(f"/api/v1/threads/{main['thread_id']}/messages", json={
        "text": "Once more", "model_choice": {"model": "prov/explicit"}, "agent_config": {"model": "prov/ignored", "provider": "opencode"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_CHOICE_CONFLICT"
    r = await api.post(f"/api/v1/threads/{main['thread_id']}/messages", json={
        "text": "Once more", "model_choice": {"model": "prov/explicit"}, "agent_config": {"instructions": "Use tables."}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/explicit" and "Use tables." in last_turn(fake_env)["prompt"]


async def test_single_diff_question_uses_diff_preferences(api, workspace, fake_env):
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new closing line.\n")
    await save(api, "diff", "feature", {"provider": "opencode", "model": "prov/differ", "instructions": "Cite the hunk."})
    r = await api.post("/api/v1/diff/comments", json={
        "path": "docs/guide.md", "side": "added", "line_no": 1, "line_text": "A new closing line.", "question": "Why?",
        "agent_config": {"variant": "high"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    turn = last_turn(fake_env)
    assert turn["model"].split("#")[0] == "prov/differ" and turn["prompt"].count("Cite the hunk.") == 1
    c = (await api.get("/api/v1/diff", params={"path": "docs"})).json()["comments"]["docs/guide.md"][0]
    assert c["messages"][1]["agent_config"]["model"] == "prov/differ"
    assert c["messages"][1]["agent_config"]["variant"] == "high"


async def test_action_team_where_none_can_answer_is_refused(api):
    team = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    doc = await api.open_doc()
    pr = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "q", "agent_config": {"system_id": "nope"}})
    assert pr.status_code == 400 and pr.json()["error"]["code"] == "AGENT_SYSTEM_NOT_FOUND"
    assert team["id"]


async def make_team(api, model: str = "prov/member") -> str:
    team = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    member = {"id": "lead", "name": "Lead", "role": "Answer the question", "provider": "opencode", "model": model, "variant": "low"}
    r = await api.put(f"/api/v1/agent-systems/{team['id']}", json={"name": "Experts", "agents": [member], "edges": [], "entry": "lead"})
    assert r.is_success, r.text
    return team["id"]


async def job_config(api, job_id: str) -> dict:
    assert (await api.wait_job(job_id))[-1]["type"] == "completed"
    return (await api.get(f"/api/v1/jobs/{job_id}")).json()["agent_config"]


async def test_inherited_team_takes_the_action_model_as_team_override_unless_cleared(api, fake_env):
    team = await make_team(api)
    await save(api, "discussion", "feature", {"system_id": team})
    doc = await api.open_doc()
    once = {"provider": "opencode", "model": "prov/once", "variant": "low"}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Explain.", "agent_config": once})
    assert r.status_code == 201, r.text
    first = r.json()
    cfg = await job_config(api, first["job_id"])
    assert cfg["system_id"] == team and cfg["team_model"] == "prov/once" and cfg["team_provider"] == "opencode"
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/once"
    # a reply with another model: the conversation's team goes on, with that model for its agents
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={
        "text": "More", "agent_config": {"provider": "opencode", "model": "prov/reply"}})
    assert r.status_code == 201, r.text
    cfg = await job_config(api, r.json()["job_id"])
    assert cfg["system_id"] == team and cfg["team_model"] == "prov/reply"
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/reply"
    # the action clears the team: one agent with the action's model
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Alone.", "session_id": "new",
        "agent_config": {**once, "system_id": ""}})
    assert r.status_code == 201, r.text
    cfg = await job_config(api, r.json()["job_id"])
    assert "system_id" not in cfg and cfg["model"] == "prov/once"


async def test_alternate_chat_launcher_keeps_inherited_team_with_overrides(running_app, fake_env):
    h = await running_app()
    team = await make_team(h.api)
    await save(h.api, "chat", "feature", {"system_id": team})
    tid = (await h.api.post("/api/v1/todos", json={"items": [{"title": "Write the plan"}]})).json()["added"][0]["id"]
    r = await h.api.post("/api/v1/todos/discuss", json={"discussion": f"todo:{tid}", "agent_config": {
        "provider": "opencode", "model": "prov/todo", "variant": "low"}})
    assert r.status_code == 201, r.text
    cfg = await job_config(h.api, r.json()["job_id"])
    assert cfg["system_id"] == team and cfg["team_model"] == "prov/todo"
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/todo"


async def test_a_cleared_model_runs_the_providers_default_not_the_apps(api, fake_env):
    await api.put("/api/v1/agent-defaults", json={"provider": "opencode", "model": "prov/personal", "variant": "high"})
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Default?", "session_id": "new",
        "agent_config": {"provider": "opencode", "model": "", "variant": ""}})
    assert r.status_code == 201, r.text
    cfg = await job_config(api, r.json()["job_id"])
    assert (last_turn(fake_env).get("model") or "").split("#")[0] != "prov/personal"
    assert "model" not in cfg and "variant" not in cfg and cfg["provider"] == "opencode"
    # a feature preference clearing the model: the same on a new session
    await save(api, "discussion", "feature", {"provider": "opencode", "model": ""})
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Feature default?", "session_id": "new"})
    cfg = await job_config(api, r.json()["job_id"])
    assert (last_turn(fake_env).get("model") or "").split("#")[0] != "prov/personal" and "model" not in cfg


async def test_diff_question_runs_the_inherited_or_chosen_team(api, workspace, fake_env):
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new closing line.\n")
    inherited, chosen = await make_team(api, "prov/inherited"), await make_team(api, "prov/chosen")
    await save(api, "diff", "feature", {"system_id": inherited})
    q = {"path": "docs/guide.md", "side": "added", "line_no": 1, "line_text": "A new closing line.", "question": "Why?"}
    for action, team, model in (({}, inherited, "prov/inherited"), ({"system_id": chosen}, chosen, "prov/chosen"),
                                ({"provider": "opencode", "model": "prov/over"}, inherited, "prov/over")):
        r = await api.post("/api/v1/diff/comments", json={**q, "agent_config": action})
        assert r.status_code == 201, r.text
        events = await api.wait_job(r.json()["job_id"])
        assert events[-1]["type"] == "completed", events[-1]
        assert any(e["type"] == "agent_system" and e["payload"]["system_id"] == team for e in events)
        cfg = (await api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()["agent_config"]
        assert cfg["system_id"] == team and last_turn(fake_env)["model"].split("#")[0] == model
    r = await api.post("/api/v1/diff/comments", json={**q, "agent_config": {"system_id": ""}})  # cleared: one agent
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed" and not any(e["type"] == "agent_system" for e in events)


async def test_pr_review_by_a_team_runs_through_the_shared_dispatch_and_is_registered(running_app, fake_env):
    from backend.app import github_hub
    from test_github_hub import as_github, fake_pr_detail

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
    inherited, chosen = await make_team(api, "prov/reviewer"), await make_team(api, "prov/chosen")
    await save(api, "review", "feature", {"system_id": inherited})
    review = {"whole_document": True, "version_sha256": d["sha256"], "question": "Review this pull request.", "pr_review": True}
    for extra, team, model in (({"agent_config": {"provider": "opencode", "model": "prov/over"}}, inherited, "prov/over"),
                               ({"agent_config": {"system_id": chosen}}, chosen, "prov/chosen"),
                               ({"model_choice": {"agent_system": chosen}}, chosen, "prov/chosen")):
        r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={**review, **extra})
        assert r.status_code == 201, r.text
        job_id = r.json()["job_id"]
        events = await api.wait_job(job_id)
        assert events[-1]["type"] == "completed", events[-1]
        assert any(e["type"] == "agent_system" and e["payload"]["system_id"] == team for e in events)
        assert "waw-review" in last_turn(fake_env)["prompt"] and last_turn(fake_env)["model"].split("#")[0] == model
        cfg = (await api.get(f"/api/v1/jobs/{job_id}")).json()["agent_config"]
        assert cfg["system_id"] == team and cfg["feature"] == "review"
        runs = (await api.get("/api/v1/github/pr/pytorch/pytorch/7/comments")).json()["agent_reviews"]
        assert any(x["job_id"] == job_id and x["state"] == "done" for x in runs), runs


async def test_a_messages_own_model_does_not_become_the_documents_default(api, fake_env):
    doc = await api.open_doc()
    ask = {"whole_document": True, "version_sha256": doc["sha256"]}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        **ask, "question": "Once", "agent_config": {"provider": "opencode", "model": "prov/once"}})
    first = r.json()
    await api.wait_job(first["job_id"])
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/once"
    # its discussion goes on with that model
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Go on"})
    assert r.json()["session_id"] == first["session_id"]
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/once"
    # another discussion does not inherit it
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={**ask, "question": "Independent"})
    assert r.json()["session_id"] != first["session_id"]
    await api.wait_job(r.json()["job_id"])
    assert (last_turn(fake_env).get("model") or "").split("#")[0] != "prov/once"


async def test_a_native_reply_after_a_team_answer_gets_the_whole_discussion(api, workspace, fake_env):
    """A team's job is stored with the thread's session as a placeholder: the next answer of one agent in that session
    is not a short follow-up, its conversation never held the team's answer."""
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new closing line.\n")
    team = await make_team(api, "prov/team")
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "added", "line_no": 1, "line_text": "A new closing line.",
                                                      "question": "Why?", "agent_config": {"system_id": team}})
    first = r.json()
    events = await api.wait_job(first["job_id"])
    assert any(e["type"] == "agent_system" for e in events)
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "And then?", "agent_config": {"system_id": ""}})
    assert r.status_code == 201, r.text
    assert r.json()["session_id"] == first["session_id"]
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed" and not any(e["type"] == "agent_system" for e in events)
    prompt = last_turn(fake_env)["prompt"]
    assert not prompt.startswith("Follow-up in this same discussion") and "Why?" in prompt
    # a second native reply continues the agent's own conversation again
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Last one", "agent_config": {"system_id": ""}})
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["prompt"].startswith("Follow-up in this same discussion")


async def test_a_new_session_reply_takes_the_feature_preference(api, fake_env):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Start"})
    first = r.json()
    await api.wait_job(first["job_id"])
    await save(api, "discussion", "feature", {"provider": "opencode", "model": "prov/feature"})
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Fresh", "session_id": "new"})
    assert r.status_code == 201, r.text
    assert r.json()["session_id"] != first["session_id"]
    cfg = await job_config(api, r.json()["job_id"])
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/feature" and cfg["model"] == "prov/feature"
    # (the document's default session stays the first discussion's)
    assert (await api.get(f"/api/v1/documents/open?path={doc['path']}")).json()["default_session_id"] == first["session_id"]


async def test_a_reply_takes_the_session_preferences_team(api, fake_env):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Start"})
    first = r.json()
    await api.wait_job(first["job_id"])
    team = await make_team(api, "prov/sessionteam")
    r = await api.put(PREFS, json={"feature": "discussion", "scope": "session", "session_id": first["session_id"], "config": {"system_id": team}})
    assert r.status_code == 200, r.text
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Go on"})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert any(e["type"] == "agent_system" and e["payload"]["system_id"] == team for e in events)
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/sessionteam"


async def test_diff_team_replies_and_retries_go_on_with_the_team(api, workspace, fake_env):
    subprocess.run(["git", "add", "-A"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=workspace, check=True)
    guide = workspace / "docs" / "guide.md"
    guide.write_text(guide.read_text() + "\nA new closing line.\n")
    team = await make_team(api, "prov/difft")
    r = await api.post("/api/v1/diff/comments", json={"path": "docs/guide.md", "side": "added", "line_no": 1, "line_text": "A new closing line.",
                                                      "question": "Why?", "agent_config": {"system_id": team}})
    first = r.json()
    await api.wait_job(first["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "More [[fail:boom]]"})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert any(e["type"] == "agent_system" and e["payload"]["system_id"] == team for e in events)
    failed = r.json()["agent_message_id"]
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/retry", json={"message_id": failed})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert any(e["type"] == "agent_system" and e["payload"]["system_id"] == team for e in events)
    cfg = (await api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()["agent_config"]
    assert cfg["system_id"] == team and cfg["feature"] == "diff"


async def test_retry_runs_in_the_failed_answers_session_unless_another_is_chosen(api, fake_env):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Start"})
    first = r.json()
    await api.wait_job(first["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={
        "text": "Once [[fail:boom]]", "agent_config": {"provider": "opencode", "model": "prov/once"}})
    failed = r.json()
    assert failed["session_id"] != first["session_id"]
    await api.wait_job(failed["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={"text": "Back", "session_id": first["session_id"]})
    await api.wait_job(r.json()["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/retry", json={"message_id": failed["agent_message_id"]})
    assert r.status_code == 201, r.text
    assert r.json()["session_id"] == failed["session_id"]  # the failed answer's session, not the discussion's last
    await api.wait_job(r.json()["job_id"])
    assert last_turn(fake_env)["model"].split("#")[0] == "prov/once"
    # a session chosen for the retry wins over the replayed model
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/messages", json={
        "text": "Twice [[fail:boom]]", "agent_config": {"provider": "opencode", "model": "prov/twice"}})
    again = r.json()
    await api.wait_job(again["job_id"])
    r = await api.post(f"/api/v1/threads/{first['thread_id']}/retry", json={"message_id": again["agent_message_id"], "session_id": first["session_id"]})
    assert r.status_code == 201, r.text
    assert r.json()["session_id"] == first["session_id"]
    await api.wait_job(r.json()["job_id"])
    assert (last_turn(fake_env).get("model") or "").split("#")[0] != "prov/twice"
