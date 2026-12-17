"""PR Development and its agent preferences (agent_prefs "development" / "commit"): the defaults pick the agent of a
file's new session and of drafts, an action's agent_config (model, reasoning level, extra instructions) reaches the
CLI of that turn only, and the configuration that ran is returned and shown with the answer."""

from __future__ import annotations

import json

from test_development import dev_settings, make_source, new_branch_ws  # noqa: F401 - dev_settings: a fixture

PREFS = "/api/v1/agent-preferences"


def _turn(fake_env) -> dict:
    return json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])


def _model(turn: dict) -> tuple[str, str | None]:
    m = turn.get("model") or ""
    if "#" in m:
        m, v = m.split("#", 1)
        return m, v
    return m, turn.get("variant")


async def _save(api, feature: str, config: dict) -> None:
    r = await api.put(PREFS, json={"feature": feature, "scope": "feature", "config": config})
    assert r.status_code == 200, r.text


async def test_dev_turns_follow_the_preferences_and_the_action(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811 - the fixture
    h = await running_app(dev_settings)
    api = h.api
    await _save(api, "development", {"provider": "opencode", "model": "prov/dev", "variant": "low",
                                     "instructions": "Keep changes minimal."})
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    base = f"/api/v1/dev/workspaces/{d['id']}"

    # a file's first discussion: a fresh session with development's agent, model and instructions
    r = await api.post(f"{base}/ask", json={"text": "What does add do?", "kind": "ask", "anchor": {"root": "wt", "file": "lib.py"}})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    turn = _turn(fake_env)
    assert _model(turn) == ("prov/dev", "low")
    assert turn["prompt"].count("Keep changes minimal.") == 1
    tid, sid = r.json()["thread_id"], r.json()["session_id"]

    # a follow-up with this turn's own model and instructions: only that turn, the file's session follows it
    action = {"model": "prov/once", "variant": "high", "instructions": "Answer in one sentence."}
    r = await api.post(f"{base}/ask", json={"text": "And sub?", "kind": "ask", "thread_id": tid, "agent_config": action})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    turn = _turn(fake_env)
    assert _model(turn) == ("prov/once", "high")
    assert "Answer in one sentence." in turn["prompt"]
    assert r.json()["session_id"] != sid
    assert r.json()["agent_config"]["model"] == "prov/once"
    fs = (await api.get(f"{base}/conversation")).json()
    assert fs["file_sessions"]["wt:lib.py"] == r.json()["session_id"]
    # each answer shows what it ran with
    answers = [m for t in fs["threads"] for m in t["messages"] if m["role"] == "agent"]
    assert [a["agent_config"]["model"] for a in answers] == ["prov/dev", "prov/once"]
    assert answers[-1]["agent_config"]["instructions"] == "Answer in one sentence."

    # the next plain turn: the preferences' instructions again, not the one-off ones
    r = await api.post(f"{base}/ask", json={"text": "Thanks", "kind": "ask", "thread_id": tid})
    await api.wait_job(r.json()["job_id"])
    turn = _turn(fake_env)
    assert "Answer in one sentence." not in turn["prompt"] and "Keep changes minimal." in turn["prompt"]

    # a team cannot work in a worktree: an action naming one is refused (not silently run by a single agent)
    r = await api.post(f"{base}/ask", json={"text": "go", "kind": "ask", "agent_config": {"system_id": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE", r.text
    # the model chosen in both pickers: refused, so that neither is silently ignored
    r = await api.post(f"{base}/ask", json={"text": "go", "kind": "ask", "thread_id": tid, "agent_config": {"model": "prov/x"},
                                            "model_choice": {"provider": "opencode", "model": "prov/y"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_CHOICE_CONFLICT", r.text
    # the legacy picker alone, with this turn's instructions: its model runs
    r = await api.post(f"{base}/ask", json={"text": "go", "kind": "ask", "thread_id": tid, "agent_config": {"instructions": "Say done."},
                                            "model_choice": {"provider": "opencode", "model": "prov/legacy"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    turn = _turn(fake_env)
    assert _model(turn)[0] == "prov/legacy" and "Say done." in turn["prompt"]

    # an agent the app does not enable is refused before anything runs
    r = await api.post(f"{base}/ask", json={"text": "go", "kind": "ask", "agent_config": {"provider": "nonesuch"}})
    assert r.status_code == 400, r.text


async def test_new_file_session_and_drafts_use_the_preferences(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811 - the fixture
    h = await running_app(dev_settings)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    base = f"/api/v1/dev/workspaces/{d['id']}"
    await _save(api, "development", {"provider": "opencode", "model": "prov/dev", "variant": "low"})

    # a new session for a file: development's model, or the one chosen for it
    r = await api.put(f"{base}/file-session", json={"root": "wt", "file": "lib.py", "session_id": "new"})
    assert r.status_code == 200, r.text
    assert (r.json()["session"]["model"], r.json()["session"]["variant"]) == ("prov/dev", "low")
    r = await api.put(f"{base}/file-session", json={"root": "wt", "file": "lib.py", "session_id": "new",
                                                    "agent_config": {"model": "prov/file", "variant": "high"}})
    assert (r.json()["session"]["model"], r.json()["session"]["variant"]) == ("prov/file", "high")

    # a commit message: the "commit" feature's agent and instructions, returned for the receipt
    await _save(api, "commit", {"provider": "opencode", "model": "prov/commit", "instructions": "Use the imperative mood."})
    wt = d["worktree_path"]
    with open(f"{wt}/notes.txt", "w") as f:
        f.write("hello\n")
    r = await api.post(f"{base}/draft?what=commit", json={"paths": ["notes.txt"]})
    assert r.status_code == 202, r.text
    assert r.json()["agent_config"]["model"] == "prov/commit"
    await api.wait_job(r.json()["job_id"])
    turn = _turn(fake_env)
    assert _model(turn)[0] == "prov/commit" and "Use the imperative mood." in turn["prompt"]
    job = (await api.get(f"/api/v1/jobs/{r.json()['job_id']}")).json()
    assert job["agent_config"]["model"] == "prov/commit"

    # this draft's own agent
    r = await api.post(f"{base}/draft?what=commit", json={"paths": ["notes.txt"], "agent_config": {"model": "prov/draft",
                                                                                                  "instructions": "Be brief."}})
    assert r.status_code == 202, r.text
    await api.wait_job(r.json()["job_id"])
    turn = _turn(fake_env)
    assert _model(turn)[0] == "prov/draft" and "Be brief." in turn["prompt"] and "Use the imperative mood." not in turn["prompt"]


    # a commit message preference that clears the model: the provider's default, not the global model filled in
    r = await api.put(PREFS, json={"feature": "*", "scope": "global", "config": {"provider": "opencode", "model": "prov/global"}})
    assert r.status_code == 200, r.text
    await _save(api, "commit", {"provider": "opencode", "model": ""})
    r = await api.post(f"{base}/draft?what=commit", json={"paths": ["notes.txt"], "agent_config": {"instructions": "Plain."}})
    assert r.status_code == 202, r.text
    await api.wait_job(r.json()["job_id"])
    assert "prov/global" not in (_turn(fake_env).get("model") or "")


async def test_a_drafts_level_keeps_the_conversations_model(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811
    h = await running_app(dev_settings)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    base = f"/api/v1/dev/workspaces/{d['id']}"
    # the conversation runs model B
    r = await api.post(f"{base}/ask", json={"text": "Hi", "kind": "ask", "agent_config": {"provider": "opencode", "model": "prov/B"}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    assert _model(_turn(fake_env))[0] == "prov/B"
    # the preferences say A for PR descriptions: a level for this draft (with the same agent, or alone) keeps B
    await _save(api, "development", {"provider": "opencode", "model": "prov/A"})
    for action in ({"provider": "opencode", "variant": "high"}, {"variant": "low"}):
        r = await api.post(f"{base}/draft?what=pr", json={"agent_config": action})
        assert r.status_code == 202, r.text
        await api.wait_job(r.json()["job_id"])
        assert _model(_turn(fake_env)) == ("prov/B", action["variant"])
        assert r.json()["agent_config"]["model"] == "prov/B"


async def test_a_drafts_partial_choice_keeps_a_cleared_model_and_the_level(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811
    h = await running_app(dev_settings)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    base = f"/api/v1/dev/workspaces/{d['id']}"

    async def ask(cfg):
        r = await api.post(f"{base}/ask", json={"text": "Hi", "kind": "ask", "agent_config": cfg})
        assert r.status_code == 201, r.text
        await api.wait_job(r.json()["job_id"])

    async def draft(cfg):
        r = await api.post(f"{base}/draft?what=pr", json={"agent_config": cfg})
        assert r.status_code == 202, r.text
        await api.wait_job(r.json()["job_id"])
        return r.json()["agent_config"], _turn(fake_env)

    # the conversation runs the agent's own default model; the preferences then say A / high for PR descriptions
    await ask({"provider": "opencode", "model": "", "variant": ""})
    await _save(api, "development", {"provider": "opencode", "model": "prov/A", "variant": "high"})
    ran, turn = await draft({"variant": "low"})  # a level alone: the model stays cleared
    assert "prov/A" not in (turn.get("model") or "") and not ran.get("model") and _model(turn)[1] == "low"

    # a conversation on B / medium: the same agent alone keeps both
    await ask({"provider": "opencode", "model": "prov/B", "variant": "medium"})
    ran, turn = await draft({"provider": "opencode"})
    assert _model(turn) == ("prov/B", "medium") and (ran["model"], ran["variant"]) == ("prov/B", "medium")


async def test_a_drafts_own_model_named_again_keeps_the_level_another_model_does_not(running_app, dev_settings, tmp_path, fake_env):  # noqa: F811
    h = await running_app(dev_settings)
    api = h.api
    src, _ = make_source(tmp_path)
    d = await new_branch_ws(api, src, None)
    base = f"/api/v1/dev/workspaces/{d['id']}"

    async def ask(cfg):
        r = await api.post(f"{base}/ask", json={"text": "Hi", "kind": "ask", "agent_config": cfg})
        assert r.status_code == 201, r.text
        await api.wait_job(r.json()["job_id"])

    async def draft(cfg):
        r = await api.post(f"{base}/draft?what=pr", json={"agent_config": cfg})
        assert r.status_code == 202, r.text
        await api.wait_job(r.json()["job_id"])
        return r.json(), _model(_turn(fake_env))

    await ask({"provider": "opencode", "model": "prov/B", "variant": "medium"})
    await _save(api, "development", {"provider": "opencode", "model": "prov/B", "variant": "high"})
    first = None
    for action in ({"model": "prov/B"}, {"provider": "opencode", "model": "prov/B"}):  # unchanged model: medium stays
        out, ran = await draft(action)
        assert ran == ("prov/B", "medium") and out["agent_config"]["variant"] == "medium", out
        first = first or out["session_id"]
        assert out["session_id"] == first
    out, ran = await draft({"model": "prov/C"})  # another model: not B's medium
    assert ran[0] == "prov/C" and ran[1] != "medium"

    # the agent's default model with level low: cleared again keeps low; clearing a model it runs does not
    # (the app then passes no model: the CLI runs its own default one, fake/alpha for the fake opencode)
    await ask({"provider": "opencode", "model": "", "variant": "low"})
    out, ran = await draft({"model": ""})
    assert "model" not in out["agent_config"] and ran[0] != "prov/B" and ran[1] == "low", (out, ran)
    await ask({"provider": "opencode", "model": "prov/B", "variant": "medium"})
    out, ran = await draft({"model": ""})
    assert "model" not in out["agent_config"] and ran[0] != "prov/B" and ran[1] != "medium", (out, ran)
