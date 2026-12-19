"""Live model profiles (`agent-cli`, native/hostmodel.py): the option contract, the isolated check and a live native
run, against the fake `opencode` CLI (tests/fakes): no credential and no provider call."""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
from pathlib import Path

import pytest
from sqlalchemy import func, select

from backend.app.models import AgentSession, WfRun, WfTransition
from backend.app.workflows.native import hostmodel, profile

W = "/api/v1/workflows"
L = "/api/v1/library"
HOST = {"name": "host-cli", "adapter": "agent-cli", "settings": {"provider": "opencode", "model": "fake/alpha"}}


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _queue(*replies: str) -> None:
    (_state() / "opencode_replies.json").write_text(json.dumps(list(replies)))


def _turns() -> list[dict]:
    f = _state() / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _runs(h) -> int:
    with h.ctx.db.read() as s:
        return s.scalar(select(func.count()).select_from(WfRun))


async def test_the_agent_cli_contract_pins_provider_and_model_and_stores_no_secret(running_app, settings):
    h = await running_app()
    api = h.api
    shown = (await api.get(f"{L}/models/scripted")).json()
    cli = shown["adapters"]["agent-cli"]
    assert cli["live"] and not cli.get("scripted") and cli["settings"]["provider"]["type"] == "choice"
    assert cli["settings"]["toolCalls"]["fixed"] and "login" in cli["connection"]
    bad = await api.post(f"{L}/models", json={"name": "host-cli", "adapter": "agent-cli", "settings": {
        "provider": "gpt", "model": "a b", "toolCalls": True, "apiKey": "sk-x", "timeoutSeconds": 5}})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "BAD_PROFILE"
    assert [(p["path"], p["code"]) for p in bad.json()["error"]["details"]["problems"]] == [
        ("settings.provider", "bad_setting"), ("settings.model", "bad_setting"), ("settings.toolCalls", "unsupported_setting"),
        ("settings.apiKey", "unsupported_setting"), ("settings.timeoutSeconds", "bad_setting")]
    ok = (await api.post(f"{L}/models", json=HOST)).json()
    assert (ok["ref"], ok["created"], ok["adapter"]) == ("host-cli@1", True, "agent-cli")
    assert ok["settings"] == {"provider": "opencode", "model": "fake/alpha", "structuredOutput": True, "toolCalls": False,
                              "inputModalities": ["text"], "maxOutputChars": 20000, "timeoutSeconds": 300}
    listed = next(i for i in (await api.get(f"{L}?kind=model")).json()["items"] if i["id"] == "host-cli")
    assert not listed["scripted"] and "live profile" in listed["description"]
    index = (Path(settings.state_dir) / "skill-library" / "index.json").read_text()
    assert "sk-" not in index and "token" not in index.lower()


async def test_the_isolated_check_reports_requested_and_observed_identity_apart_from_runs(running_app, settings):
    h = await running_app()
    api = h.api
    # a scripted profile answers offline and says so
    r = (await api.post(f"{L}/models/scripted/check", json={"ref": "scripted@1"})).json()
    assert (r["mode"], r["validation"], r["reproducible"]) == ("scripted", {"ok": True, "problems": []}, True)
    assert r["observed"]["model"] == "scripted" and "says nothing about a real model" in r["limitation"]
    assert (await api.post(f"{L}/models/scripted/check", json={"ref": "scripted@9"})).json()["error"]["code"] == "NO_MODEL"
    assert (await api.post(f"{L}/models/scripted/check", json={"ref": "host-cli@1"})).json()["error"]["code"] == "BAD_REF"
    await api.post(f"{L}/models", json=HOST)
    # live calls are opt-in on the host
    off = await api.post(f"{L}/models/host-cli/check", json={"ref": "host-cli@1"})
    assert off.status_code == 400 and off.json()["error"]["code"] == "LIVE_OFF" and _turns() == []
    await h.stop()

    settings.workflows = {"live_models": True}
    settings.providers["antigravity"] = dataclasses.replace(settings.providers["antigravity"], enabled=False)
    h = await running_app(settings)
    api = h.api
    r = (await api.post(f"{L}/models/host-cli/check", json={"ref": "host-cli@1"})).json()
    assert r["mode"] == "live" and r["error"] is None and r["validation"] == {"ok": True, "problems": []}, r
    assert r["requested"] == {"provider": "opencode", "model": "fake/alpha", "settings": r["settings"]}
    assert (r["observed"]["provider"], r["observed"]["model"]) == ("opencode", "fake/alpha")
    assert r["reproducible"] is False and r["limitation"]
    turns = _turns()
    assert len(turns) == 1 and r["reply"]["data"]["echo"] in turns[0]["prompt"]
    assert (_state() / "opencode_last_model").read_text() == "fake/alpha"
    # an answer that is not the probe's object is the check's own failure; no run is ever created
    _queue("I would rather not.")
    bad = (await api.post(f"{L}/models/host-cli/check", json={"ref": "host-cli@1"})).json()
    assert bad["error"] is None and not bad["validation"]["ok"] and bad["validation"]["problems"]
    gone = (await api.post(f"{L}/models", json={**HOST, "settings": {"provider": "antigravity"}})).json()
    miss = (await api.post(f"{L}/models/host-cli/check", json={"ref": gone["ref"]})).json()
    assert miss["error"] and not miss["validation"]["ok"] and miss["observed"] is None
    assert "antigravity" in miss["error"]["message"]
    kept = (await api.get(f"{L}/models/host-cli/checks")).json()["checks"]
    assert [c["id"] for c in kept] == [r["id"], bad["id"], miss["id"]]
    assert _runs(h) == 0


async def _live_profile_project(api) -> dict:
    """profile-analysis with its Analyst adopted on the live profile host-cli@1 (revision 2)."""
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    await api.post(f"{L}/models", json=HOST)
    rel = (await api.post(f"{L}/models/approve", json={"ref": "host-cli@1", "release": "profile-demo@1",
                                                         "handler": "profile.analyze"})).json()
    assert rel["created"], rel
    body = {"sites": [["analyze"]], "model": "host-cli@1"}
    pv = (await api.post(f"{L}/workflows/{profile.WORKFLOW}/adoptions/preview", json=body)).json()
    assert pv["runnable"], pv
    r = await api.post(f"{L}/workflows/{profile.WORKFLOW}/adoptions", json={**body, "revision": 1, "token": pv["token"]})
    assert r.status_code == 201, r.text
    return rel


async def test_a_live_native_run_calls_the_pinned_live_profile_and_is_labelled_live(running_app, settings):
    settings.workflows = {"live_models": True}
    h = await running_app()
    api = h.api
    inputs = profile.inputs_for("profile-initial")
    # revision 1 binds the scripted profile: it never runs live
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    r = await api.post(f"{W}/{profile.WORKFLOW}/runs", json={"mode": "live", "inputs": inputs})
    assert r.status_code == 400 and r.json()["error"]["code"] == "FIXTURE_ONLY"
    assert [p["code"] for p in r.json()["error"]["details"]["problems"]] == ["scripted_model"]
    rel = await _live_profile_project(api)
    want = profile.expected("A")
    # the first answer is no JSON object: the leaf is asked again with the refusal, then answers
    _queue("Let me think about it.", "```json\n" + json.dumps({"outcome": "done", "data": want["terminalOutput"]}) + "\n```")
    run = (await api.post(f"{W}/{profile.WORKFLOW}/runs?wait=true", json={"mode": "live", "inputs": inputs})).json()
    assert (run["status"], run["mode"], run["synthetic"], run["label"]) == ("completed", "live", False, "live"), run
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert full["output"]["outputs"] == want["terminalOutput"] and full["release"] == rel["release"]
    pin = full["resolved"]["_nodes"]["analyze"]
    assert (pin["model"], pin["modelAdapter"], pin["modelSettings"]["model"]) == ("host-cli@1", "agent-cli", "fake/alpha")
    inv = full["invocations"][0]
    assert inv["input"] == want["agentInput"]
    seen = inv["loader"]["model"]
    assert (seen["mode"], seen["profile"], seen["requested"]["model"], seen["observed"]["model"]) == \
        ("live", "host-cli@1", "fake/alpha", "fake/alpha")
    turns = _turns()
    assert len(turns) == 2 and "Your last answer was refused" in turns[1]["prompt"]
    # the CLI saw exactly the projected input: not the restricted trace, not another row
    assert all("test-trace-7" not in t["prompt"] and "fixture/trace-7" not in t["prompt"] for t in turns)
    assert '"latencyUs": 76' in turns[0]["prompt"]
    # each call (the refused one too) is its own session in its own empty scratch folder
    with h.ctx.db.read() as s:
        sessions = s.scalars(select(AgentSession).where(AgentSession.origin == "agentsys")).all()
    assert len(sessions) == 2 and seen["observed"]["session"] in {x.id for x in sessions}
    folders = list((Path(settings.state_dir) / "workflow-sandbox").iterdir())
    assert len(folders) == 2 and all(not any(f.iterdir()) for f in folders)
    listed = (await api.get(f"{W}/runs/list?workflow={profile.WORKFLOW}")).json()["runs"]
    assert [x["label"] for x in listed if x["id"] == run["id"]] == ["live"]


class Clock:
    """A live run's clock: a test says how long each CLI turn takes on it."""

    def __init__(self):
        self.t = 1_900_000_000.0

    def now(self):
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)

    def advance(self, seconds):  # a retry's delay passes on this clock, never on the wall clock
        self.t += seconds


@pytest.mark.parametrize("turn, steps", [(200, [("node", 1)]), (331, [("retry", 1), ("node", 2)])],
                         ids=["within", "over"])
async def test_a_live_step_may_take_as_long_as_its_calls(running_app, settings, monkeypatch, turn, steps):
    """A step of a live Agent may take as long as its calls may (here a refused answer and the answer, each within
    the profile's 300 s and a 30 s margin: 660 s), not the run policy's 60 s. A slower step is retried."""
    settings.workflows = {"live_models": True}
    clock, real = Clock(), hostmodel.HostAgentModel._turn

    async def slow(self, *args, **kwargs):
        got = await real(self, *args, **kwargs)
        clock.t += turn
        return got

    monkeypatch.setattr(hostmodel, "SystemClock", lambda: clock)
    monkeypatch.setattr(hostmodel.HostAgentModel, "_turn", slow)
    h = await running_app()
    api = h.api
    await _live_profile_project(api)
    want = profile.expected("A")
    _queue("Let me think about it.", "```json\n" + json.dumps({"outcome": "done", "data": want["terminalOutput"]}) + "\n```")
    run = (await api.post(f"{W}/{profile.WORKFLOW}/runs?wait=true",
                          json={"mode": "live", "inputs": profile.inputs_for("profile-initial")})).json()
    assert run["status"] == "completed", run
    with h.ctx.db.read() as s:
        got = [(t.kind, t.attempt, t.note) for t in s.scalars(select(WfTransition).where(
            WfTransition.run_id == run["id"], WfTransition.node == "analyze").order_by(WfTransition.seq))]
    assert [g[:2] for g in got] == steps
    if steps[0][0] == "retry":  # the answer kept from the slow attempt is used again, not asked for again
        assert got[0][2] == "transient: the attempt took 662 s (limit 660 s)"
    assert len(_turns()) == 2


async def test_a_live_run_is_refused_for_world_releases_and_when_live_calls_are_off(running_app, settings):
    h = await running_app()
    api = h.api
    await _live_profile_project(api)
    r = await api.post(f"{W}/{profile.WORKFLOW}/runs", json={"mode": "live", "inputs": profile.inputs_for("profile-initial")})
    assert r.status_code == 400 and r.json()["error"]["code"] == "LIVE_OFF"
    assert (await api.post(f"{W}/templates/latency-canvas")).status_code == 201
    r = await api.post(f"{W}/latency-canvas/runs", json={"mode": "live", "inputs": {}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "FIXTURE_ONLY"
    assert "fixture_world" in [p["code"] for p in r.json()["error"]["details"]["problems"]]
    assert _runs(h) == 0 and _turns() == []
