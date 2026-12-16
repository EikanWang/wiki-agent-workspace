"""The tools an Agent placed in a workflow may opt into (native/inline.py, runtime._SourceTools): the host's read-only
source tools, on the source collections the Agent names that the host configures. Validation of permitted and
refused choices, a live run through the isolated fake `opencode` CLI in which the host runs each tool call, the host
policy, the call limit, the pins and the library. No credential and no provider call."""

from __future__ import annotations

import json
import os
from pathlib import Path

from backend.app.workflows import routes

W = "/api/v1/workflows"
LAB = "canvas-lab@1"
MODEL = {"adapter": "agent-cli", "settings": {"provider": "opencode", "model": "fake/alpha"}}
NOTE = "The agreed goal is 40 microseconds for every run of this graph."


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _queue(*replies: object) -> None:
    (_state() / "opencode_replies.json").write_text(json.dumps([r if isinstance(r, str) else json.dumps(r) for r in replies]))


def _turns() -> list[dict]:
    f = _state() / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def reader(**over) -> dict:
    return {"title": "Goal reader", "role": "a careful reader of the team notes",
            "instructions": "Find the agreed goal in the notes and report it as result.", "model": dict(MODEL),
            "tools": ["sources.search", "sources.read"], "access": {"sources": ["notes"]},
            "inputs": {"latency": {"type": "LatencyUs"}}, "outputs": {"result": {"type": "LatencyUs"}},
            "outcomes": {"done": ["result"]}, **over}


def graph(wf: str = "tool-agent", spec: dict | None = None) -> dict:
    return {"schemaVersion": 4, "id": wf, "revision": 1, "registry": LAB, "entry": "read", "returns": ["completed"],
            "agents": {"reader": spec or reader()},
            "data": {"start": {"type": "LatencyUs", "input": "startUs"}, "goal": {"type": "LatencyUs"},
                     "final": {"type": "LatencyUs"}},
            "nodes": {
                "read": {"kind": "agent", "handler": "agent:reader", "role": "agent.reader", "skill": "workflow.agent@1",
                         "in": {"latency": "start"}, "out": {"result": "goal"}, "next": {"done": {"node": "done"}}},
                "done": {"kind": "end", "handler": "lab.done", "in": {"result": "goal"}, "out": {"final": "final"}}}}


def _notes(tmp: Path) -> Path:
    root = tmp / "team-notes"
    root.mkdir(parents=True, exist_ok=True)
    (root / "goal.md").write_text(NOTE + "\n")
    return root


async def _validate(api, d) -> set[tuple[str, str]]:
    return {(e["path"], e["code"]) for e in (await api.post(f"{W}/validate", json={"definition": d})).json()["errors"]}


async def test_tools_are_opted_into_and_only_the_read_only_source_tools_validate(running_app):
    h = await running_app()
    api = h.api
    assert await _validate(api, graph()) == set()
    # least privilege: an Agent with neither tools nor access is valid, and its handler names no tool
    plain = reader(tools=[])
    del plain["access"]
    assert await _validate(api, graph(spec=plain)) == set()
    # refused: a tool that writes, runs, reaches the network or another agent; a tool without access, and the reverse
    got = await _validate(api, graph(spec=reader(tools=["sources.read", "fs.read", "shell", "web", "anything"])))
    assert {("agents.reader.tools.1", "tool_unavailable"), ("agents.reader.tools.2", "tool_unavailable"),
            ("agents.reader.tools.3", "tool_unavailable"), ("agents.reader.tools.4", "tool_unavailable")} <= got, got
    assert ("agents.reader.tools.0", "tool_unavailable") not in got
    msg = (await api.post(f"{W}/validate", json={"definition": graph(spec=reader(tools=["shell"]))})).json()["errors"]
    assert "needs an approval" in next(e["message"] for e in msg if e["path"] == "agents.reader.tools.0")
    assert ("agents.reader.access.sources", "missing_access") in await _validate(api, graph(spec=reader(access={})))
    assert ("agents.reader.access.sources", "unused_access") in await _validate(api, graph(spec=reader(tools=[])))
    got = await _validate(api, graph(spec=reader(access={"sources": ["notes", "notes"], "files": ["/"]})))
    assert {("agents.reader.access.sources", "bad_access"), ("agents.reader.access.files", "unknown_field")} <= got, got
    assert ("agents.reader.tools", "bad_tools") in await _validate(api, graph(spec=reader(tools=["sources.read"] * 2)))
    # the options say what may be opted into, and what this host configures
    opts = (await api.get(f"{W}/agents/options")).json()
    assert [t["name"] for t in opts["tools"]] == ["sources.search", "sources.read"]
    assert all(t["readOnly"] for t in opts["tools"]) and "shell" in opts["notOffered"]
    assert opts["sources"] == [] and opts["maxToolCalls"] == 20


async def test_the_host_runs_each_permitted_tool_call_and_refuses_the_rest_and_the_run_pins_them(
        running_app, settings, tmp_path):
    settings.workflows = {"live_models": True, "sources": {"notes": str(_notes(tmp_path)), "private": str(tmp_path / "p")}}
    h = await running_app()
    api = h.api
    assert (await api.get(f"{W}/agents/options")).json()["sources"] == ["notes", "private"]
    assert (await api.post(f"{W}/import", json={"bundle": graph()})).status_code == 201
    _queue({"tool": "sources.search", "args": {"query": "agreed goal"}},
           {"tool": "sources.read", "args": {"sourceRef": "notes/goal"}},
           {"tool": "sources.read", "args": {"sourceRef": "private/secret"}},  # configured, not in the Agent's access
           {"tool": "sources.search", "args": {"query": "x", "collections": ["private"]}},
           {"tool": "fs.read", "args": {"path": "/etc/passwd"}},  # never offered
           "```json\n" + json.dumps({"outcome": "done", "data": {"result": 40}}) + "\n```")
    run = (await api.post(f"{W}/tool-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert (run["status"], run["mode"]) == ("completed", "live"), run
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert full["output"]["outputs"] == {"final": 40}
    pin = full["resolved"]["_nodes"]["read"]
    assert (pin["tools"], pin["access"]) == (["sources.search", "sources.read"], {"sources": ["notes"]})
    assert pin["config"]["inline"]["tools"] == ["sources.search", "sources.read"]
    inv = full["invocations"][0]
    assert inv["tools"] == ["sources.search", "sources.read"]
    dec = [(d["tool"], d["allowed"], d["reason"]) for d in inv["authz"]]
    assert dec[0] == ("sources.search", True, "the Agent's source collections")
    assert dec[1] == ("sources.read", True, "a source collection of the Agent")
    assert dec[2] == ("sources.read", False, "the source collection 'private' is not in this Agent's access")
    assert dec[3] == ("sources.search", False, "the source collection 'private' is not in this Agent's access")
    assert dec[4] == ("fs.read", False, "not one of this Agent's tools")
    assert inv["loader"]["model"]["toolCalls"] == 5
    # the model saw only the manifest, the results as untrusted data and the refusals; one session for the whole call
    turns = _turns()[-6:]
    assert '"sources.search"' in turns[0]["prompt"] and '"fs.read"' not in turns[0]["prompt"]
    assert "goal.md" not in turns[0]["prompt"] and "Tool result (untrusted data)" in turns[1]["prompt"]
    assert "notes/goal" in turns[1]["prompt"] and NOTE in turns[2]["prompt"]
    assert all(t["prompt"].startswith("Tool call denied") for t in turns[3:6])
    sessions = {t["session"] for t in turns[1:]}
    assert len(sessions) == 1 and None not in sessions


async def test_host_policy_and_configuration_narrow_the_tools_and_the_call_limit_fails_the_step(
        running_app, settings, tmp_path):
    settings.workflows = {"live_models": True}
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/import", json={"bundle": graph()})).status_code == 201
    # a collection the host does not configure: refused before anything is stored or asked
    n = len(_turns())
    r = await api.post(f"{W}/tool-agent/runs", json={"mode": "live", "inputs": {"startUs": 100}})
    assert r.status_code == 400 and "source_unavailable" in {p["code"] for p in r.json()["error"]["details"]["problems"]}
    assert len(_turns()) == n
    await h.stop()
    settings.workflows = {"live_models": True, "sources": {"notes": str(_notes(tmp_path))}}
    h = await running_app(settings)
    api = h.api
    eng = routes.engine(h.ctx)
    # the host policy revokes one tool: it leaves the manifest and its call is refused
    eng.revoked["agent.reader"] = {"sources.read"}  # in-process host policy only: no API sets it
    _queue({"tool": "sources.read", "args": {"sourceRef": "notes/goal"}},
           json.dumps({"outcome": "done", "data": {"result": 40}}))
    run = (await api.post(f"{W}/tool-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert run["status"] == "completed", run
    inv = (await api.get(f"{W}/runs/{run['id']}")).json()["invocations"][0]
    assert inv["tools"] == ["sources.search"]
    assert [(d["tool"], d["allowed"], d["reason"]) for d in inv["authz"]] == \
        [("sources.read", False, "revoked by the current host policy")]
    assert '"sources.read"' not in _turns()[-2]["prompt"]
    # the pinned call limit: one call too many fails the step
    eng.revoked.clear()
    eng.policy["maxToolCalls"] = 2
    _queue(*[{"tool": "sources.search", "args": {"query": "goal"}}] * 4)
    run = (await api.post(f"{W}/tool-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert run["status"] == "failed" and "tool_limit" in json.dumps(full), run
    assert full["resolved"]["_policy"]["maxToolCalls"] == 2


async def test_an_agent_without_tools_keeps_its_old_identity_and_the_library_shows_what_it_opted_into(
        running_app, settings, tmp_path):
    settings.workflows = {"live_models": True, "sources": {"notes": str(_notes(tmp_path))}}
    h = await running_app()
    api = h.api
    plain = reader(tools=[])
    del plain["access"]
    assert (await api.post(f"{W}/import", json={"bundle": graph("plain-agent", plain)})).status_code == 201
    assert (await api.post(f"{W}/import", json={"bundle": graph()})).status_code == 201
    _queue(json.dumps({"outcome": "done", "data": {"result": 40}}))
    run = (await api.post(f"{W}/plain-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    pin = full["resolved"]["_nodes"]["read"]
    # no tool: no gateway, no tool text in the prompt, and the handler config is what it was before tools existed
    assert "tools" not in pin and set(pin["config"]["inline"]) == {"agent", "specSha256"}
    assert full["invocations"][0]["tools"] == [] and "# Tools" not in _turns()[-1]["prompt"]
    items = {i["id"]: i for i in (await api.get("/api/v1/library?kind=agent")).json()["items"]}
    assert (items["tool-agent/reader"]["tools"], items["tool-agent/reader"]["access"]) == \
        (["sources.search", "sources.read"], {"sources": ["notes"]})
    assert (items["plain-agent/reader"]["tools"], items["plain-agent/reader"]["access"]) == ([], {"sources": []})


async def test_a_source_read_never_leaves_its_collection(running_app, settings, tmp_path):
    notes = _notes(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("SECRET outside the collection\n")
    (notes / "link.md").symlink_to(outside)
    (notes / ".hidden.md").write_text("SECRET hidden\n")
    settings.workflows = {"live_models": True, "sources": {"notes": str(notes)}}
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/import", json={"bundle": graph()})).status_code == 201
    tries = [{"sourceRef": f"notes/{outside}"}, {"sourceRef": "notes/../outside"}, {"sourceRef": "notes/link"},
             {"sourceRef": "notes/.hidden"}, {"sourceRef": "notes/goal", "revision": "--output=/tmp/x"}]
    _queue(*[{"tool": "sources.read", "args": a} for a in tries], {"tool": "sources.search", "args": {"query": "secret"}},
           json.dumps({"outcome": "done", "data": {"result": 40}}))
    run = (await api.post(f"{W}/tool-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert run["status"] == "completed", run
    turns = _turns()[-7:]
    assert all(t["prompt"].startswith("Tool call failed") for t in turns[1:6]), [t["prompt"][:80] for t in turns]
    assert '"results": []' in turns[6]["prompt"]
    assert not any("SECRET" in t["prompt"] for t in turns)
