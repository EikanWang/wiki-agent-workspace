"""Validate & Improve agent preferences (`improve_agent.choice`): the Agent Studio preferences (global → feature
`studio` → the project), the target's own settings and an action's `agent`; frozen on messages and sessions (through
their continuations), recorded on judged results, reused baselines only with the same judge, schedules on the settings
of the moment, no teams. The target adapters and the agent CLI are in-memory fakes."""
from __future__ import annotations

import asyncio
import copy
import json

import pytest

from backend.app import agent_prefs, improve_agent, improve_eval as ev, improve_sessions, improve_store as st
from backend.app import improve_targets

B = "/api/v1/improve"
PREFS = "/api/v1/agent-preferences"
REF = {"kind": "workflow", "wfId": "wf-prefs"}
PROVIDERS = ["codex", "opencode"]  # enabled by the fake host (both are configured agent CLIs of the test app)


class FakeTarget:
    def __init__(self):
        self.definition = {"factor": 1}
        self.executed: list = []

    def current(self):
        return {"version": "1", "digest": ev.digest(self.definition), "label": "v1", "draftPending": False}

    def snapshot(self, app, ref, token, access):
        return {"title": "Prefs workflow", "exists": True, "current": self.current(),
                "execution": {"available": True, "kind": "fixture", "reason": None, "notes": []},
                "definition": copy.deepcopy(self.definition)}

    def validate(self, app, ref, token, definition):
        return []

    async def execute(self, app, ref, token, definition, case_input):
        self.executed.append(copy.deepcopy(definition))
        return {"execution": {"kind": "fixture", "runId": None, "status": "completed", "seconds": 0.01, "error": None},
                "synthetic": True, "output": {"value": definition["factor"] * case_input["inputs"]["x"]},
                "usage": {}, "exit": "done", "errors": []}

    def apply(self, *a):
        raise AssertionError("not applied in these tests")

    def import_run(self, *a):
        raise AssertionError("not imported in these tests")


class FakeAgent:
    def __init__(self):
        self.calls: list[tuple[dict, str]] = []
        self.fail = 0
        self.judge_fail = 0

    async def ask(self, ctx, pick, prompt):
        self.calls.append((dict(pick), prompt))
        if "MODE: judge" in prompt and self.judge_fail:
            self.judge_fail -= 1
            raise RuntimeError("the judge failed")
        if "MODE: judge" in prompt:
            ids = [line.split(":")[0][2:] for line in prompt.split("CRITERIA:\n")[1].split("\n\n")[0].splitlines()]
            return json.dumps({"verdicts": [{"id": i, "verdict": "pass", "detail": "ok"} for i in ids]})
        if self.fail:
            self.fail -= 1
            raise RuntimeError("the agent CLI failed")
        return json.dumps({"reply": "ok", "definition": {"factor": 2}, "summary": "double"})

    def availability(self, ctx):
        return {"available": True, "reason": None, "providers": list(PROVIDERS)}

    def picks(self, mode: str) -> list[dict]:
        return [p for p, prompt in self.calls if f"MODE: {mode}" in prompt]


@pytest.fixture
def fake(monkeypatch):
    t, a = FakeTarget(), FakeAgent()
    for name in ("snapshot", "validate", "execute", "apply", "import_run"):
        monkeypatch.setattr(improve_targets, name, getattr(t, name))
    monkeypatch.setattr(improve_agent, "ask", a.ask)
    monkeypatch.setattr(improve_agent, "availability", a.availability)
    monkeypatch.setattr(improve_sessions, "SNAP_TTL", 0.0)
    improve_sessions._SNAPS.clear()
    yield t, a
    improve_sessions._SNAPS.clear()


def case(title, x, expected, judge=False):
    crit = [{"kind": "output", "path": "value", "op": "equals", "expected": expected}]
    if judge:
        crit.append({"kind": "judge", "text": "the answer is sensible"})
    return {"title": title, "input": {"mode": "fixture", "inputs": {"x": x}}, "criteria": crit, "holdout": False}


async def setup(running_app):
    h = await running_app()
    r = await h.api.post(f"{B}/targets", json={"ref": REF})
    assert r.status_code == 200, r.text
    return h, r.json()["id"]


async def add(api, tid, body):
    r = await api.post(f"{B}/targets/{tid}/cases", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def wait(api, sid, until=("completed", "stopped", "failed", "stale", "awaiting_user")):
    for _ in range(500):
        r = await api.get(f"{B}/sessions/{sid}")
        if r.json()["status"] in until:
            return r.json()
        await asyncio.sleep(0.02)
    raise AssertionError(f"session {sid} did not finish")


async def wait_reply(api, tid):
    for _ in range(500):
        r = await api.get(f"{B}/targets/{tid}/messages")
        if not any(m["status"] == "pending" for m in r.json()["messages"]):
            return r.json()["messages"]
        await asyncio.sleep(0.02)
    raise AssertionError("no reply")


async def put_prefs(api, scope, config, **kw):
    r = await api.put(PREFS, json={"feature": "studio", "scope": scope, "config": config, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def settings(view):
    return view["agent"]["settings"]


async def test_settings_layers_target_reset_and_validation(running_app, fake):
    h, tid = await setup(running_app)
    await put_prefs(h.api, "global", {"instructions": "global words"})
    await put_prefs(h.api, "feature", {"provider": "codex", "model": "gpt-x", "variant": "high"})
    got = (await h.api.get(f"{B}/targets/{tid}")).json()
    assert settings(got) == {"provider": "codex", "model": "gpt-x", "variant": "high", "instructions": "global words"}
    assert got["agent"]["custom"] is False
    # the project layer of the Studio preferences (the request's workspace, as for the Project Agent)
    await put_prefs(h.api, "project", {"instructions": "project words"})
    assert settings((await h.api.get(f"{B}/targets/{tid}")).json())["instructions"] == "project words"

    # the target's explicit agent CLI wins whole; the instructions still come from the preferences
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "opencode", "model": "", "variant": ""})
    assert r.status_code == 200, r.text
    assert settings(r.json()) == {"provider": "opencode", "model": "", "variant": "", "instructions": "project words"}
    assert r.json()["agent"]["custom"] is True
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={"instructions": "target words"})
    assert settings(r.json()) == {"provider": "codex", "model": "gpt-x", "variant": "high",
                                  "instructions": "target words"}
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={})
    assert r.json()["agent"]["custom"] is False and settings(r.json())["instructions"] == "project words"

    # a target saved before the preferences keeps its provider / model / level as they are
    st.update_target(h.ctx, tid, agent={"provider": "codex", "model": "old-model", "variant": ""})
    got = (await h.api.get(f"{B}/targets/{tid}")).json()
    assert settings(got)["model"] == "old-model" and settings(got)["variant"] == "" and got["agent"]["custom"]

    for body, code in (({"system_id": "team-1"}, "agent_system_not_here"), ({"model": "m"}, "model_needs_provider"),
                       ({"provider": "antigravity"}, "provider_unavailable"), ({"bogus": 1}, "bad_request")):
        r = await h.api.put(f"{B}/targets/{tid}/agent", json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == code, (body, r.text)
    assert settings((await h.api.get(f"{B}/targets/{tid}")).json())["model"] == "old-model"


async def test_preferred_cli_the_host_does_not_enable_gives_way(running_app, fake):
    h, tid = await setup(running_app)
    await put_prefs(h.api, "feature", {"provider": "antigravity", "model": "agy-model"})
    assert settings((await h.api.get(f"{B}/targets/{tid}")).json()) == {
        "provider": PROVIDERS[0], "model": "", "variant": "", "instructions": ""}


async def test_message_action_is_frozen_and_retried_with_it(running_app, fake):
    _, a = fake
    h, tid = await setup(running_app)
    await put_prefs(h.api, "feature", {"provider": "codex", "model": "gpt-x"})
    a.fail = 1
    r = await h.api.post(f"{B}/targets/{tid}/messages",
                         json={"text": "hello", "agent": {"model": "gpt-y", "instructions": "ANSWER IN HAIKU"}})
    assert r.status_code == 202, r.text
    want = {"provider": "codex", "model": "gpt-y", "variant": "", "instructions": "ANSWER IN HAIKU"}
    assert r.json()["reply"]["agent"] == want
    msgs = await wait_reply(h.api, tid)
    assert msgs[-1]["status"] == "failed" and a.picks("discuss")[-1] == want
    assert "ANSWER IN HAIKU" in a.calls[-1][1]
    # the settings change; a retry without a choice keeps the message's agent
    await put_prefs(h.api, "feature", {"provider": "opencode"})
    r = await h.api.post(f"{B}/messages/{msgs[-1]['id']}/retry", json={})
    assert r.status_code == 202, r.text
    msgs = await wait_reply(h.api, tid)
    assert msgs[-1]["status"] == "done" and msgs[-1]["agent"] == want and a.picks("discuss")[-1] == want
    # a new message uses the settings now; the earlier reply keeps its record
    r = await h.api.post(f"{B}/targets/{tid}/messages", json={"text": "again"})
    msgs = await wait_reply(h.api, tid)
    assert msgs[-1]["agent"]["provider"] == "opencode" and msgs[1]["agent"] == want
    # a retry may choose another agent
    a.fail = 1
    await h.api.post(f"{B}/targets/{tid}/messages", json={"text": "third"})
    failed = (await wait_reply(h.api, tid))[-1]
    r = await h.api.post(f"{B}/messages/{failed['id']}/retry", json={"agent": {"provider": "codex"}})
    assert r.status_code == 202, r.text
    assert (await wait_reply(h.api, tid))[-1]["agent"]["provider"] == "codex"

    for agent, code in (({"system_id": "team-1"}, "agent_system_not_here"), ("codex", "bad_request"),
                        ({"provider": "antigravity"}, "provider_unavailable"),
                        ({"provider": "", "model": "m"}, "model_needs_provider")):
        r = await h.api.post(f"{B}/targets/{tid}/messages", json={"text": "x", "agent": agent})
        assert r.status_code == 400 and r.json()["error"]["code"] == code, (agent, r.text)


async def test_session_agent_is_frozen_through_continue_and_recorded_on_results(running_app, fake):
    _, a = fake
    h, tid = await setup(running_app)
    c1 = await add(h.api, tid, case("judged", 1, 2, judge=True))
    await add(h.api, tid, case("plain", 2, 4))
    await add(h.api, tid, case("never fixed", 1, 3))  # (the fake agent only doubles: the session pauses)
    pick = {"provider": "opencode", "model": "", "variant": "", "instructions": "SESSION WORDS"}
    for agent in ({"system_id": "team-1"}, {"provider": "antigravity"}):
        r = await h.api.post(f"{B}/targets/{tid}/sessions", json={"mode": "assisted", "maxIterations": 3,
                                                                  "agent": agent})
        assert r.status_code == 400, r.text
    r = await h.api.post(f"{B}/targets/{tid}/sessions",
                         json={"mode": "assisted", "maxIterations": 3,
                               "agent": {"provider": "opencode", "instructions": "SESSION WORDS"}})
    assert r.status_code == 202, r.text
    assert r.json()["agent"] == pick
    s = await wait(h.api, r.json()["id"])
    assert s["status"] == "awaiting_user", s
    # the settings change while the session waits: its next iteration keeps its own agent
    await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "codex", "instructions": "NEW WORDS"})
    r = await h.api.post(f"{B}/sessions/{s['id']}/continue", json={"agent": {"provider": "codex"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "agent_frozen"
    n = len(a.picks("improve"))
    r = await h.api.post(f"{B}/sessions/{s['id']}/continue", json={"guidance": "go on"})
    assert r.status_code == 200, r.text
    s = await wait(h.api, s["id"])
    assert len(a.picks("improve")) > n
    assert all(p == pick for p in a.picks("improve") + a.picks("judge"))
    assert all("SESSION WORDS" in prompt for _, prompt in a.calls) and s["agent"] == pick
    res = (await h.api.get(f"{B}/cases/{c1['id']}/results")).json()["results"]
    assert res and all(x["agent"] == pick for x in res)
    msgs = (await h.api.get(f"{B}/targets/{tid}/messages")).json()["messages"]
    assert [m["agent"] for m in msgs if m["mode"] == "session" and m["role"] == "agent"][0] == pick
    plain = [x for x in (await h.api.get(f"{B}/targets/{tid}/cases")).json()["cases"] if x["title"] == "plain"][0]
    assert all(x["agent"] is None for x in (await h.api.get(f"{B}/cases/{plain['id']}/results")).json()["results"])


async def test_candidate_check_reuses_a_baseline_only_judged_by_the_same_agent(running_app, fake):
    t, a = fake
    h, tid = await setup(running_app)
    await add(h.api, tid, case("judged", 1, 2, judge=True))
    await add(h.api, tid, case("plain", 2, 4))
    r = await h.api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    assert r.status_code == 202, r.text
    assert (await wait(h.api, r.json()["id"]))["status"] == "completed"
    cid = (await h.api.get(f"{B}/targets/{tid}/candidates")).json()["candidates"][0]["id"]
    base = len([d for d in t.executed if d == {"factor": 1}])
    # the same agent: both baselines are reused
    r = await h.api.post(f"{B}/candidates/{cid}/evaluate", json={})
    assert r.status_code == 202, r.text
    assert (await wait(h.api, r.json()["id"]))["status"] == "completed"
    assert len([d for d in t.executed if d == {"factor": 1}]) == base
    # other instructions are another judge: the judged case's baseline runs again, the plain one is reused
    r = await h.api.post(f"{B}/candidates/{cid}/evaluate", json={"agent": {"instructions": "STRICT JUDGE"}})
    assert r.status_code == 202, r.text
    s = await wait(h.api, r.json()["id"])
    assert s["status"] == "completed" and s["agent"]["instructions"] == "STRICT JUDGE"
    assert len([d for d in t.executed if d == {"factor": 1}]) == base + 1
    assert a.picks("judge")[-1]["instructions"] == "STRICT JUDGE"


async def test_schedule_uses_the_settings_when_it_starts(running_app, fake):
    h, tid = await setup(running_app)
    await add(h.api, tid, case("judged", 1, 1, judge=True))
    r = await h.api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    assert r.status_code == 200, r.text
    await put_prefs(h.api, "project", {"instructions": "PROJECT AT TICK"})
    app = h.app

    def due():
        st.update_target(h.ctx, tid, schedule={**st.get_target(h.ctx, tid)["schedule"], "nextAt": 0})

    due()
    started = await improve_sessions.schedule_tick(app)
    assert len(started) == 1
    s = await wait(h.api, started[0])
    assert s["status"] == "completed" and s["agent"]["instructions"] == "PROJECT AT TICK"
    due()
    assert await improve_sessions.schedule_tick(app) == []  # nothing changed
    # other settings judge differently: the next due run is not skipped and uses them
    await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "opencode", "model": "m-2"})
    due()
    started = await improve_sessions.schedule_tick(app)
    assert len(started) == 1
    s = await wait(h.api, started[0])
    assert s["agent"] == {"provider": "opencode", "model": "m-2", "variant": "", "instructions": "PROJECT AT TICK"}


def test_choice_semantics(monkeypatch):
    """Pure merging: another provider drops the model and level, another model the level."""
    monkeypatch.setattr(improve_agent, "availability", lambda ctx: {"available": True, "reason": None,
                                                                    "providers": list(PROVIDERS)})
    monkeypatch.setattr(agent_prefs, "resolve", lambda ctx, feature, project=None, action=None: {
        "provider": "codex", "model": "gpt-x", "variant": "high", "instructions": "i"})
    c = improve_agent.choice
    assert c(None, {}) == {"provider": "codex", "model": "gpt-x", "variant": "high", "instructions": "i"}
    assert c(None, {}, {"model": "gpt-y"}) == {"provider": "codex", "model": "gpt-y", "variant": "", "instructions": "i"}
    assert c(None, {}, {"provider": "opencode"})["model"] == ""
    assert c(None, {}, {"provider": "codex", "instructions": ""}) == {"provider": "codex", "model": "gpt-x",
                                                                      "variant": "high", "instructions": ""}
    assert c(None, {"provider": "opencode", "model": "o"}, {"variant": "low"})["variant"] == "low"
    assert improve_agent.config_of({"provider": " codex ", "model": "gpt-x"}) == {"provider": "codex", "model": "gpt-x"}


async def test_disabled_saved_provider_falls_back_but_keeps_its_instructions(running_app, fake):
    h, tid = await setup(running_app)
    await put_prefs(h.api, "feature", {"provider": "codex", "model": "gpt-x", "variant": "high"})
    own = {"provider": "antigravity", "model": "agy-model", "variant": "", "instructions": "SAVED WORDS"}
    st.update_target(h.ctx, tid, agent=own)  # antigravity: configured, but not enabled by this host
    got = (await h.api.get(f"{B}/targets/{tid}")).json()["agent"]
    assert got["settings"] == {"provider": "codex", "model": "gpt-x", "variant": "high", "instructions": "SAVED WORDS"}
    assert got["saved"] == own and got["custom"] is True
    # an instructions-only action over it
    r = await h.api.post(f"{B}/targets/{tid}/messages", json={"text": "hi", "agent": {"instructions": "ONE-OFF"}})
    assert r.json()["reply"]["agent"] == {"provider": "codex", "model": "gpt-x", "variant": "high",
                                          "instructions": "ONE-OFF"}
    await wait_reply(h.api, tid)


async def test_cleared_provider_is_the_configured_default(running_app, fake):
    _, a = fake
    h, tid = await setup(running_app)
    await put_prefs(h.api, "feature", {"provider": "codex", "model": "gpt-x", "variant": "high",
                                       "instructions": "PREF WORDS"})
    got = (await h.api.get(f"{B}/targets/{tid}")).json()["agent"]
    assert got["configuredProvider"] == "opencode"  # the test app's default_provider, enabled by the fake host
    r = await h.api.post(f"{B}/targets/{tid}/messages", json={"text": "hi", "agent": {"provider": ""}})
    assert r.status_code == 202, r.text
    assert r.json()["reply"]["agent"] == {"provider": "opencode", "model": "", "variant": "", "instructions": "PREF WORDS"}
    await wait_reply(h.api, tid)
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "", "instructions": "TARGET WORDS"})
    assert r.status_code == 200, r.text
    assert r.json()["agent"]["settings"] == {"provider": "opencode", "model": "", "variant": "",
                                             "instructions": "TARGET WORDS"}
    assert r.json()["agent"]["saved"] == {"provider": "", "model": "", "variant": "", "instructions": "TARGET WORDS"}
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "", "model": "m"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "model_needs_provider"
    # an instructions-only target layer keeps the inherited agent
    r = await h.api.put(f"{B}/targets/{tid}/agent", json={"instructions": ""})
    assert r.json()["agent"]["settings"] == {"provider": "codex", "model": "gpt-x", "variant": "high",
                                             "instructions": ""}


async def test_empty_retry_choice_keeps_the_failed_messages_agent(running_app, fake):
    _, a = fake
    h, tid = await setup(running_app)
    want = {"provider": "codex", "model": "gpt-z", "variant": "", "instructions": "FIRST"}
    for agent in ({}, {"provider": None, "model": None, "instructions": None}, None):
        a.fail = 1
        r = await h.api.post(f"{B}/targets/{tid}/messages",
                             json={"text": "hi", "agent": {"provider": "codex", "model": "gpt-z", "instructions": "FIRST"}})
        assert r.status_code == 202, r.text
        failed = (await wait_reply(h.api, tid))[-1]
        assert failed["status"] == "failed" and failed["agent"] == want
        await h.api.put(f"{B}/targets/{tid}/agent", json={"provider": "opencode"})  # the settings move on
        r = await h.api.post(f"{B}/messages/{failed['id']}/retry", json={"agent": agent})
        assert r.status_code == 202, r.text
        done = (await wait_reply(h.api, tid))[-1]
        assert done["status"] == "done" and done["agent"] == want and a.picks("discuss")[-1] == want, agent


async def test_failed_judgements_are_never_reused(running_app, fake):
    t, a = fake
    h, tid = await setup(running_app)
    await add(h.api, tid, case("judged", 1, 2, judge=True))
    await add(h.api, tid, case("plain", 2, 4))
    a.judge_fail = 1  # the discuss session's baseline judge turn fails
    r = await h.api.post(f"{B}/targets/{tid}/sessions", json={"mode": "discuss"})
    assert (await wait(h.api, r.json()["id"]))["status"] == "completed"
    cid = (await h.api.get(f"{B}/targets/{tid}/candidates")).json()["candidates"][0]["id"]
    baseline = lambda: len([d for d in t.executed if d == {"factor": 1}])  # noqa: E731
    n = baseline()

    async def check(failing: int) -> dict:
        a.judge_fail = failing
        r = await h.api.post(f"{B}/candidates/{cid}/evaluate", json={})
        assert r.status_code == 202, r.text
        s = await wait(h.api, r.json()["id"])
        assert s["status"] == "completed", s
        return s
    # the failed judgement is judged again (the baseline's judge turn fails once more: not reusable either)
    await check(1)
    assert baseline() == n + 1
    # then judged: reused from now on; the plain case was never run again
    await check(0)
    assert baseline() == n + 2
    await check(0)
    assert baseline() == n + 2


async def test_schedule_settings_follow_the_schedules_workspace(running_app, fake, tmp_path):
    from conftest import make_workspace

    h, tid = await setup(running_app)
    primary = (await h.api.get(PREFS, params={"feature": "studio"})).json()["project"]
    other = tmp_path / "second-wiki"
    make_workspace(other)
    second = (await h.api.post("/api/v1/workspaces", json={"root": str(other), "name": "Second"})).json()["id"]
    assert primary and second and primary != second
    for ws, words in ((primary, "PRIMARY"), (second, "SECOND")):
        await put_prefs(h.api, "project", {"instructions": words}, project=ws)
    await add(h.api, tid, case("one", 1, 1))
    looking = {"X-Workspace": second}
    got = (await h.api.get(f"{B}/targets/{tid}", headers=looking)).json()["agent"]
    assert got["settings"]["instructions"] == "SECOND" and got["scheduleSettings"]["instructions"] == "SECOND"
    # scheduled from the primary wiki: seen from the second one, the schedule still runs with the primary's
    r = await h.api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    assert r.status_code == 200, r.text
    got = (await h.api.get(f"{B}/targets/{tid}", headers=looking)).json()["agent"]
    assert got["settings"]["instructions"] == "SECOND" and got["scheduleSettings"]["instructions"] == "PRIMARY"
    assert got["scheduleSettings"] == {"provider": got["settings"]["provider"], "model": "", "variant": "",
                                       "instructions": "PRIMARY"}
    st.update_target(h.ctx, tid, schedule={**st.get_target(h.ctx, tid)["schedule"], "nextAt": 0})
    started = await improve_sessions.schedule_tick(h.app)
    s = await wait(h.api, started[0])
    assert s["agent"] == got["scheduleSettings"]


async def test_schedule_runs_again_after_an_incomplete_judgement(running_app, fake):
    _, a = fake
    h, tid = await setup(running_app)
    await add(h.api, tid, case("judged", 1, 1, judge=True))
    r = await h.api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    assert r.status_code == 200, r.text

    async def tick() -> list[str]:
        st.update_target(h.ctx, tid, schedule={**st.get_target(h.ctx, tid)["schedule"], "nextAt": 0})
        started = await improve_sessions.schedule_tick(h.app)
        for sid in started:
            assert (await wait(h.api, sid))["status"] == "completed"
        return started

    a.judge_fail = 1  # the judge turn fails: the judged criterion stays unknown (no execution error)
    first = await tick()
    assert len(first) == 1
    res = (await h.api.get(f"{B}/sessions/{first[0]}")).json()
    assert res["status"] == "completed"
    # nothing changed, but the judgement is incomplete: the next due run judges it again
    assert len(await tick()) == 1
    assert await tick() == []  # now complete: skipped
    hist = (await h.api.get(f"{B}/targets/{tid}/history")).json()["entries"]
    assert any("nothing changed" in x["summary"] for x in hist)


async def test_schedule_key_records_the_agent_the_session_froze(running_app, fake, monkeypatch):
    from backend.app import improve

    h, tid = await setup(running_app)
    await add(h.api, tid, case("one", 1, 1))
    r = await h.api.put(f"{B}/targets/{tid}/schedule", json={"everyHours": 6, "mode": "evaluate"})
    assert r.status_code == 200, r.text
    real = improve.create_session

    async def settings_saved_meanwhile(*args, **kw):
        # the settings change between the tick's comparison and the session's creation
        agent_prefs.save_layer(h.ctx, "studio", "feature", {"provider": "opencode", "model": "m-late"})
        return await real(*args, **kw)

    monkeypatch.setattr(improve, "create_session", settings_saved_meanwhile)
    st.update_target(h.ctx, tid, schedule={**st.get_target(h.ctx, tid)["schedule"], "nextAt": 0})
    started = await improve_sessions.schedule_tick(h.app)
    s = await wait(h.api, started[0])
    assert s["agent"]["model"] == "m-late"
    assert st.get_target(h.ctx, tid)["schedule"]["lastKey"]["agent"] == s["agent"]
    monkeypatch.setattr(improve, "create_session", real)
    # the next due run sees the settings that session used: nothing changed
    st.update_target(h.ctx, tid, schedule={**st.get_target(h.ctx, tid)["schedule"], "nextAt": 0})
    assert await improve_sessions.schedule_tick(h.app) == []
