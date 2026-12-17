"""The Designer's discussion and its agent preferences (agent_prefs "studio"): a discussion's first answer uses the
preferred agent, model and instructions; a message's agent_config (model, reasoning level, instructions) reaches the
CLI of that answer and is kept with it; a retry keeps the action it was asked with; the answer shows what ran."""

from test_studio_discussion import _blank, _queue, _thread, _turns, _wait, _working_copy


def _model(turn: dict) -> tuple[str, str | None]:
    m = turn.get("model") or ""
    if "#" in m:
        m, v = m.split("#", 1)
        return m, v
    return m, turn.get("variant")


async def _send(h, t, text, workflow, **extra):
    r = await h.ok("post", f"/discussions/threads/{t}/messages",
                   {"text": text, "mode": "discuss", "workflow": workflow, "target": None, "requestId": h.key("m"), **extra},
                   status=(202,))
    view = await h.ok("get", f"/discussions/threads/{t}")
    return await _wait(h, t, next(i for i, m in enumerate(view["messages"]) if m["message"] == r["answer"]) + 1)


async def test_preferences_and_the_messages_agent_config_reach_the_cli_and_are_shown(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    r = await api.put("/api/v1/agent-preferences", json={"feature": "studio", "scope": "feature", "config": {
        "provider": "opencode", "model": "fake/studio", "variant": "low", "instructions": "Prefer short workflows."}})
    assert r.status_code == 200, r.text
    t = await _thread(h, root)
    start = await _working_copy(h, root)

    # the first answer: the preferred agent, model, reasoning level and instructions
    _queue({"reply": "What should it do?"})
    _, a1 = await _send(h, t, "Answer questions.", start)
    assert a1["status"] == "done", a1
    turn = _turns()[-1]
    assert _model(turn) == ("fake/studio", "low") and turn["prompt"].count("Prefer short workflows.") == 1
    assert a1["agent_config"]["model"] == "fake/studio" and a1["agent_config"]["instructions"] == "Prefer short workflows."

    # this message's own model and instructions: only this answer (a new session with that model)
    _queue({"reply": "Fine."})
    _, a2 = await _send(h, t, "With sources.", start,
                        agent_config={"model": "fake/once", "variant": "high", "instructions": "Ask one question at most."})
    turn = _turns()[-1]
    assert _model(turn) == ("fake/once", "high") and "Ask one question at most." in turn["prompt"]
    assert "Prefer short workflows." not in turn["prompt"]
    assert a2["session_id"] != a1["session_id"] and a2["choice"]["model"] == "fake/once"
    assert a2["agent_config"]["instructions"] == "Ask one question at most."

    # the next message without a choice: the discussion's session goes on, with the preferred instructions again
    _queue({"reply": "Ok."})
    _, a3 = await _send(h, t, "Shorter.", start)
    turn = _turns()[-1]
    assert a3["session_id"] == a2["session_id"] and _model(turn)[0] == "fake/once"
    assert "Prefer short workflows." in turn["prompt"] and "Ask one question at most." not in turn["prompt"]
    assert a3["agent_config"]["model"] == "fake/once"

    # a malformed agent_config is refused before anything is stored
    n = len((await h.ok("get", f"/discussions/threads/{t}"))["messages"])
    await h.ok("post", f"/discussions/threads/{t}/messages", {"text": "x", "mode": "discuss", "workflow": start,
                                                              "agent_config": {"model": 5}, "requestId": h.key("m")}, status=(400,))
    assert len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == n


ALPHA = {"provider": "opencode", "model": "fake/alpha", "variant": "high"}


async def _prefs(api, scope, config, feature="studio"):
    r = await api.put("/api/v1/agent-preferences", json={"feature": feature, "scope": scope, "config": config})
    assert r.status_code == 200, r.text


async def _retry(h, t, msg, n, body):
    await h.ok("post", f"/discussions/messages/{msg['id']}/retry", body, status=(202,))
    return (await _wait(h, t, n))[1]


async def test_a_retry_keeps_the_choice_it_was_asked_with_unless_the_request_replaces_it(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue({"reply": "Hi."})
    _, a1 = await _send(h, t, "Hello.", start, model_choice=ALPHA)
    assert a1["status"] == "done" and a1["choice"]["provider"] == "opencode"
    # the preferences now name another agent: they must not take over this discussion's retries
    await _prefs(api, "feature", {"provider": "codex", "model": "gpt-5-codex"})

    # a model alone (and instructions) for this message: the discussion's agent with that model; it fails twice
    _queue("{ not json", "{ still not json")
    _, bad = await _send(h, t, "With sources.", start, agent_config={"model": "fake/once", "instructions": "Be terse."})
    assert bad["status"] == "failed" and bad["choice"]["provider"] == "opencode" and bad["choice"]["model"] == "fake/once"

    # asked again in a new session, nothing chosen: the same agent, model and instructions (not the preferred codex)
    _queue({"reply": "Sources: none."})
    again = await _retry(h, t, bad, 4, {"session": "new"})
    turn = _turns()[-1]
    assert again["status"] == "done" and again["session_id"] != bad["session_id"], again
    assert again["choice"]["provider"] == "opencode" and _model(turn)[0] == "fake/once" and "Be terse." in turn["prompt"]
    assert again["agent_config"]["model"] == "fake/once" and again["agent_config"]["instructions"] == "Be terse."

    # a failed answer asked again with an explicit model_choice: that choice runs (the saved action's model does not
    # override it), the saved instructions still apply
    _queue("{ no", "{ nope")
    _, bad2 = await _send(h, t, "Shorter.", start, agent_config={"model": "fake/two", "instructions": "Be terse."})
    assert bad2["status"] == "failed" and bad2["choice"]["model"] == "fake/two"
    _queue({"reply": "Ok."})
    other = await _retry(h, t, bad2, 6, {"model_choice": {"provider": "opencode", "model": "fake/other", "variant": "low"}})
    turn = _turns()[-1]
    assert other["status"] == "done" and other["choice"]["model"] == "fake/other", other
    assert _model(turn) == ("fake/other", "low") and "Be terse." in turn["prompt"]
    assert other["agent_config"]["model"] == "fake/other"

    # the agent chosen in two places, or an agent system: refused before anything is stored
    n = len((await h.ok("get", f"/discussions/threads/{t}"))["messages"])
    for extra in ({"model_choice": ALPHA, "agent_config": {"model": "fake/x"}}, {"agent_config": {"system_id": "team"}}):
        await h.ok("post", f"/discussions/threads/{t}/messages", {"text": "x", "mode": "discuss", "workflow": start,
                                                                  "requestId": h.key("m"), **extra}, status=(400,))
    assert len((await h.ok("get", f"/discussions/threads/{t}"))["messages"]) == n


async def test_a_cleared_model_stays_cleared_with_a_global_default(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    await _prefs(api, "global", {"provider": "opencode", "model": "fake/global", "variant": "high"}, feature="*")
    await _prefs(api, "feature", {"model": "", "variant": ""})
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue({"reply": "Hi."})
    _, a = await _send(h, t, "Hello.", start)
    turn = _turns()[-1]
    assert a["status"] == "done", a
    # the provider's own default: neither the global model nor its reasoning level is filled in again
    assert a["choice"]["provider"] == "opencode" and not a["choice"]["model"] and not a["choice"]["variant"], a["choice"]
    assert "fake/global" not in (turn.get("model") or "") and not turn.get("variant")
    assert not a["agent_config"].get("model")


async def test_a_level_or_the_same_agent_keeps_the_sessions_model_not_the_preferred_one(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue({"reply": "Hi."})
    _, a1 = await _send(h, t, "Hello.", start, model_choice={"provider": "opencode", "model": "fake/B"})
    assert a1["choice"]["model"] == "fake/B"
    await _prefs(api, "feature", {"provider": "opencode", "model": "fake/A"})
    # the same agent with a reasoning level, then a level alone: the session's model B, not the preferred A
    for i, action in enumerate(({"provider": "opencode", "variant": "high"}, {"variant": "low"})):
        _queue({"reply": "Ok."})
        _, a = await _send(h, t, f"More {i}.", start, agent_config=action)
        assert a["status"] == "done" and a["choice"]["model"] == "fake/B", a["choice"]
        assert _model(_turns()[-1]) == ("fake/B", action["variant"])


async def test_a_partial_retry_keeps_the_instructions_the_failed_answer_ran_with(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue("{ not json", "{ still not json")
    _, bad = await _send(h, t, "Hello.", start, agent_config={"provider": "opencode", "model": "fake/one", "instructions": "Be terse."})
    assert bad["status"] == "failed" and bad["agent_config"]["instructions"] == "Be terse.", bad
    # preferences changed since: the retry still has what the failed answer ran with
    await _prefs(api, "feature", {"instructions": "Prefs say hi."})
    # a partial action (a level only): the agent, model and instructions of the failed answer stay
    _queue({"reply": "Hi."})
    again = await _retry(h, t, bad, 2, {"agent_config": {"variant": "low"}})
    turn = _turns()[-1]
    assert again["status"] == "done" and _model(turn) == ("fake/one", "low"), again
    assert "Be terse." in turn["prompt"] and "Prefs say hi." not in turn["prompt"]
    assert again["agent_config"]["instructions"] == "Be terse."

    # explicitly cleared on retry: none (not the preferences' either), and replaced: the new ones only
    for ask, expect in (({"instructions": ""}, None), ({"instructions": "Be kind."}, "Be kind.")):
        _queue("{ no", "{ nope")
        _, b = await _send(h, t, "Again.", start, agent_config={"instructions": "Be terse."})
        assert b["status"] == "failed"
        _queue({"reply": "Ok."})
        n = len((await h.ok("get", f"/discussions/threads/{t}"))["messages"])
        r = await _retry(h, t, b, n, {"agent_config": ask})
        prompt = _turns()[-1]["prompt"]
        assert r["status"] == "done" and "Be terse." not in prompt and "Prefs say hi." not in prompt
        assert (expect in prompt) if expect else not r["agent_config"].get("instructions")


async def test_a_partial_choice_keeps_a_cleared_model_and_the_same_agent_keeps_the_level(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    # the discussion runs opencode with its own default model and level (cleared)
    _queue({"reply": "Hi."})
    _, a1 = await _send(h, t, "Hello.", start, agent_config={"provider": "opencode", "model": "", "variant": ""})
    assert a1["status"] == "done" and not a1["choice"]["model"] and not a1["choice"]["variant"], a1["choice"]
    await _prefs(api, "feature", {"provider": "opencode", "model": "fake/A", "variant": "high"})
    # a level alone: the model stays cleared (not the preferred A)
    _queue({"reply": "Ok."})
    _, a2 = await _send(h, t, "More.", start, agent_config={"variant": "low"})
    assert a2["status"] == "done" and not a2["choice"]["model"] and a2["choice"]["variant"] == "low", a2["choice"]
    turn = _turns()[-1]
    assert "fake/A" not in (turn.get("model") or "") and _model(turn)[1] == "low"

    # a session with model B and level medium; the same agent alone keeps both (not A / high)
    _queue({"reply": "Ok."})
    _, a3 = await _send(h, t, "Now B.", start, model_choice={"provider": "opencode", "model": "fake/B", "variant": "medium"})
    assert a3["choice"]["model"] == "fake/B"
    _queue({"reply": "Ok."})
    _, a4 = await _send(h, t, "Same agent.", start, agent_config={"provider": "opencode"})
    assert a4["status"] == "done" and (a4["choice"]["model"], a4["choice"]["variant"]) == ("fake/B", "medium"), a4["choice"]
    assert a4["session_id"] == a3["session_id"] and _model(_turns()[-1]) == ("fake/B", "medium")


async def test_the_sessions_own_model_named_again_keeps_its_level_another_model_does_not(api, settings):
    h, _, root = await _blank(api, settings, live=False)
    t = await _thread(h, root)
    start = await _working_copy(h, root)
    _queue({"reply": "Hi."})
    _, a = await _send(h, t, "Hello.", start, model_choice={"provider": "opencode", "model": "fake/B", "variant": "medium"})
    assert (a["choice"]["model"], a["choice"]["variant"]) == ("fake/B", "medium")
    await _prefs(api, "feature", {"provider": "opencode", "model": "fake/B", "variant": "high"})
    # the same model again (alone, or with its agent), no level: B / medium in the same session, not the preferred high
    for i, action in enumerate(({"model": "fake/B"}, {"provider": "opencode", "model": "fake/B"})):
        _queue({"reply": "Ok."})
        _, b = await _send(h, t, f"Same {i}.", start, agent_config=action)
        assert (b["choice"]["model"], b["choice"]["variant"]) == ("fake/B", "medium"), b["choice"]
        assert b["session_id"] == a["session_id"] and _model(_turns()[-1]) == ("fake/B", "medium")
    # another model, no level: not the old medium (chosen for B)
    _queue({"reply": "Ok."})
    _, c = await _send(h, t, "Other.", start, agent_config={"model": "fake/C"})
    assert c["choice"]["model"] == "fake/C" and c["choice"]["variant"] != "medium", c["choice"]

    # a session on the agent's default model with level low: clearing the model again keeps low; clearing a model it
    # runs (another model) does not keep C's level
    _queue({"reply": "Ok."})
    _, d = await _send(h, t, "Default.", start, agent_config={"model": "", "variant": "low"})
    assert not d["choice"]["model"] and d["choice"]["variant"] == "low", d["choice"]
    _queue({"reply": "Ok."})
    _, e = await _send(h, t, "Cleared again.", start, agent_config={"model": ""})
    assert not e["choice"]["model"] and e["choice"]["variant"] == "low" and e["session_id"] == d["session_id"], e["choice"]
    _queue({"reply": "Ok."})
    _, f = await _send(h, t, "To B.", start, model_choice={"provider": "opencode", "model": "fake/B", "variant": "medium"})
    _queue({"reply": "Ok."})
    _, g = await _send(h, t, "Clear B.", start, agent_config={"model": ""})
    assert not g["choice"]["model"] and g["choice"]["variant"] != "medium", g["choice"]
