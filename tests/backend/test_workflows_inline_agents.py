"""Agents placed directly in a workflow (native/inline.py, the Agent stencil): validation, a genuine live run through
the isolated fake `opencode` CLI (tests/fakes), reload, reuse, failure cases, history and import / export. No
credential and no provider call."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from sqlalchemy import func, select

from backend.app.models import WfRun
from backend.app.workflows import routes
from backend.app.workflows.native import inline
from backend.app.workflows.native.registry import NativeRegistry

W = "/api/v1/workflows"
L = "/api/v1/library"
LAB = "canvas-lab@1"
MODEL = {"adapter": "agent-cli", "settings": {"provider": "opencode", "model": "fake/alpha"}}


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


def agent(**over) -> dict:
    return {"title": "Halver", "role": "a careful latency analyst",
            "instructions": "Halve the latency you are given (rounding up) and report it as result.",
            "model": copy.deepcopy(MODEL), "skill": "workflow.agent@1", "tools": [],
            "inputs": {"latency": {"type": "LatencyUs"}}, "outputs": {"result": {"type": "LatencyUs"}},
            "outcomes": {"done": ["result"]}, **over}


def graph(wf: str = "placed-agent", **agents) -> dict:
    """start → (Agent halve) → (Agent halve again, the same Agent reused) → lab.done."""
    return {"schemaVersion": 4, "id": wf, "revision": 1, "registry": LAB, "entry": "first", "returns": ["completed"],
            "agents": agents or {"halver": agent()},
            "data": {"start": {"type": "LatencyUs", "input": "startUs"}, "half": {"type": "LatencyUs"},
                     "quarter": {"type": "LatencyUs"}, "final": {"type": "LatencyUs"}},
            "nodes": {
                "first": {"kind": "agent", "handler": "agent:halver", "role": "agent.halver", "skill": "workflow.agent@1",
                          "in": {"latency": "start"}, "out": {"result": "half"}, "next": {"done": {"node": "second"}}},
                "second": {"kind": "agent", "handler": "agent:halver", "role": "agent.halver", "skill": "workflow.agent@1",
                           "in": {"latency": "half"}, "out": {"result": "quarter"}, "next": {"done": {"node": "done"}}},
                "done": {"kind": "end", "handler": "lab.done", "in": {"result": "quarter"}, "out": {"final": "final"}}}}


def _reply(v: int) -> str:
    return "```json\n" + json.dumps({"outcome": "done", "data": {"result": v}}) + "\n```"


async def _validate(api, d) -> dict:
    return (await api.post(f"{W}/validate", json={"definition": d})).json()


async def test_a_placed_agent_validates_with_its_own_diagnostics_and_old_graphs_stay_valid(running_app):
    h = await running_app()
    api = h.api
    assert (await _validate(api, graph()))["valid"]
    # the shipped graphs (no agents) are unchanged
    assert (await api.post(f"{W}/templates/counter-fold")).status_code == 201
    assert (await api.get(f"{W}/counter-fold")).json()["errors"] == []
    bad = graph(halver=agent(tools=["shell"], skill="nope@1", inputs={"latency": {"type": "Nope"}},
                             outputs={"result": {"type": "LatencyUs"}, "extra": {"type": "LatencyUs"}},
                             model={"adapter": "agent-cli", "settings": {"provider": "gpt", "toolCalls": True}}, colour=1))
    got = {(e["path"], e["code"]) for e in (await _validate(api, bad))["errors"]}
    assert {("agents.halver.tools.0", "tool_unavailable"), ("agents.halver.skill", "skill_unavailable"),
            ("agents.halver.inputs.latency.type", "unknown_type"), ("agents.halver.outputs.extra", "unused_output"),
            ("agents.halver.model.settings.provider", "bad_setting"),
            ("agents.halver.model.settings.toolCalls", "unsupported_setting"),
            ("agents.halver.colour", "unknown_field")} <= got, got
    # the node must name the Agent's role and Skill, and bind its ports
    d = graph()
    d["nodes"]["first"]["role"] = "someone.else"
    d["nodes"]["second"]["in"] = {}
    got = {(e["path"], e["code"]) for e in (await _validate(api, d))["errors"]}
    assert {("nodes.first.role", "bad_binding"), ("nodes.second.in", "missing_port")} <= got, got
    d = graph()
    d["nodes"]["first"]["handler"] = "agent:ghost"
    assert "unknown_handler" in {e["code"] for e in (await _validate(api, d))["errors"]}
    # schema 3 has no agents map
    d = graph()
    d["schemaVersion"] = 3
    del d["returns"]
    assert ("agents", "unknown_field") in {(e["path"], e["code"]) for e in (await _validate(api, d))["errors"]}


def test_agent_composition_tracks_skills_added_or_removed_on_another_release():
    base = NativeRegistry(LAB, {})
    other = NativeRegistry("other@1", {})
    agents = {"a": agent(skill="other.skill@1", inputs={}, outputs={}, outcomes={"done": []})}
    releases = {LAB: base, other.release: other}
    assert "agent:a" not in inline.compose(base, agents, releases).handlers
    other.packages.register("other.skill@1", inline.PACKAGES / "workflow-agent")
    assert "agent:a" in inline.compose(base, agents, releases).handlers
    del releases[other.release]
    assert "agent:a" not in inline.compose(base, agents, releases).handlers


async def test_incomplete_agent_edits_return_field_diagnostics_together(running_app):
    h = await running_app()
    d = graph(halver=agent(model={"adapter": []}, inputs={"latency": {"type": {}}}, outcomes={"done": [[]]}))
    d["agents"]["not an id"] = None
    got = {(e["path"], e["code"]) for e in (await _validate(h.api, d))["errors"]}
    assert {("agents.halver.model.adapter", "unknown_adapter"), ("agents.halver.inputs.latency.type", "unknown_type"),
            ("agents.halver.outcomes.done", "unknown_port"), ("agents.not an id", "bad_id")} <= got


async def test_a_placed_agent_runs_live_through_the_host_cli_and_its_history_pins_it(running_app, settings):
    settings.workflows = {"live_models": True}
    h = await running_app()
    api = h.api
    r = await api.post(f"{W}/import", json={"bundle": graph()})
    assert r.status_code == 201, r.text
    # the reply of the first call is refused (not JSON), the Agent is asked again; the reused Agent answers next
    _queue("thinking…", _reply(50), _reply(25))
    run = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert (run["status"], run["mode"], run["label"]) == ("completed", "live", "live"), run
    full = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert full["output"]["outputs"] == {"final": 25}
    pin = full["resolved"]["_nodes"]["first"]
    assert (pin["handler"], pin["role"], pin["skill"], pin["modelAdapter"], pin["modelSettings"]["model"]) == \
        ("agent:halver", "agent.halver", "workflow.agent@1", "agent-cli", "fake/alpha")
    assert pin["packageDigest"].startswith("sha256:") and full["resolved"]["_nodes"]["second"]["handler"] == "agent:halver"
    rel = full["resolved"]["_release"]
    base = (await api.get(f"{W}/registry?release={LAB}")).json()["digest"]
    assert rel["release"] == LAB and rel["digest"] != base  # the composed release, pinned by its own digest
    turns = _turns()
    assert len(turns) == 3 and "Your last answer was refused" in turns[1]["prompt"]
    assert "a careful latency analyst" in turns[0]["prompt"] and "Halve the latency" in turns[0]["prompt"]
    assert '"latency": 100' in turns[0]["prompt"] and '"latency": 50' in turns[2]["prompt"]
    invs = full["invocations"]
    assert [i["role"] for i in invs] == ["agent.halver", "agent.halver"]
    assert invs[0]["loader"]["model"]["observed"]["model"] == "fake/alpha"
    # a restart recomposes the same release: the history reads back, a new run pins the same digest
    await h.stop()
    h = await running_app(settings)
    api = h.api
    again = (await api.get(f"{W}/runs/{run['id']}")).json()
    assert again["status"] == "completed" and again["resolved"]["_release"]["digest"] == rel["digest"]
    _queue(_reply(4), _reply(2))
    run2 = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 8}})).json()
    full2 = (await api.get(f"{W}/runs/{run2['id']}")).json()
    assert full2["output"]["outputs"] == {"final": 2} and full2["resolved"]["_release"]["digest"] == rel["digest"]


async def test_a_new_revision_of_the_agent_is_a_new_pin_and_never_changes_an_old_run(running_app, settings):
    settings.workflows = {"live_models": True}
    h = await running_app()
    api = h.api
    await api.post(f"{W}/import", json={"bundle": graph()})
    _queue(_reply(50), _reply(25))
    r1 = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    d2 = graph()
    d2["revision"] = 2
    d2["agents"]["halver"]["model"]["settings"]["model"] = "fake/beta"
    d2["agents"]["halver"]["instructions"] = "Halve it, and be brief."
    r = await api.put(f"{W}/placed-agent", json={"definition": d2, "baseRevision": 1})
    assert r.status_code in (200, 201), r.text
    _queue(_reply(50), _reply(25))
    r2 = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    a = (await api.get(f"{W}/runs/{r1['id']}")).json()
    b = (await api.get(f"{W}/runs/{r2['id']}")).json()
    assert a["resolved"]["_nodes"]["first"]["modelSettings"]["model"] == "fake/alpha"
    assert b["resolved"]["_nodes"]["first"]["modelSettings"]["model"] == "fake/beta"
    assert a["resolved"]["_release"]["digest"] != b["resolved"]["_release"]["digest"]
    assert (_state() / "opencode_last_model").read_text() == "fake/beta"


async def test_a_fixture_cannot_run_a_placed_agent_through_a_child_workflow(running_app):
    h = await running_app()
    parent = graph("caller")
    del parent["agents"], parent["nodes"]["second"], parent["data"]["half"]
    parent["nodes"]["first"] = {"kind": "workflowAgent", "workflow": {"id": "placed-agent", "revision": 1},
                                "in": {"startUs": "start"}, "out": {"final": "quarter"},
                                "next": {"completed": {"node": "done"}}}
    for d in (graph(), parent):
        r = await h.api.post(f"{W}/import", json={"bundle": d})
        assert r.status_code == 201, r.text
    url = f"{W}/caller/runs?wait=true"
    r = await h.api.post(url, json={"inputs": {"startUs": 100}})
    assert r.json()["error"]["code"] == "AGENTS_LIVE_ONLY", r.text
    assert [p["path"] for p in r.json()["error"]["details"]["problems"]] == [
        "definitions.placed-agent@1.nodes.first", "definitions.placed-agent@1.nodes.second"]
    assert _runs(h) == 0 and _turns() == []


async def test_a_placed_agent_never_runs_in_a_fixture_and_never_widens_what_it_may_do(running_app, settings):
    h = await running_app()
    api = h.api
    await api.post(f"{W}/import", json={"bundle": graph()})
    r = await api.post(f"{W}/placed-agent/runs", json={"inputs": {"startUs": 100}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "AGENTS_LIVE_ONLY"
    assert [p["path"] for p in r.json()["error"]["details"]["problems"]] == ["nodes.first", "nodes.second"]
    r = await api.post(f"{W}/placed-agent/runs", json={"mode": "live", "inputs": {"startUs": 100}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "LIVE_OFF"
    # a scripted profile never answers live, a disabled provider is named
    d = graph("scripted-agent", halver=agent(model={"adapter": "scripted", "settings": {}}))
    await api.post(f"{W}/import", json={"bundle": d})
    r = await api.post(f"{W}/scripted-agent/runs", json={"mode": "live", "inputs": {"startUs": 100}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "FIXTURE_ONLY"
    assert {p["code"] for p in r.json()["error"]["details"]["problems"]} == {"scripted_model"}
    # a graph that uses a fixture task of its release stays fixture-only
    d = graph("world-agent")
    d["nodes"]["second"] = {"kind": "task", "handler": "lab.fast", "in": {"latency": "half"}, "out": {"result": "quarter"},
                            "next": {"done": {"node": "done"}}}
    assert (await api.post(f"{W}/import", json={"bundle": d})).status_code == 201
    await h.stop()
    settings.workflows = {"live_models": True}
    h = await running_app(settings)
    api = h.api
    r = await api.post(f"{W}/world-agent/runs", json={"mode": "live", "inputs": {"startUs": 100}})
    assert r.status_code == 400 and "fixture_world" in {p["code"] for p in r.json()["error"]["details"]["problems"]}
    assert _runs(h) == 0 and _turns() == []
    # an answer of the wrong type is refused (the run fails, nothing is accepted)
    _queue(*[json.dumps({"outcome": "done", "data": {"result": "fast"}})] * 5)
    run = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert run["status"] == "failed", run
    # a revoked role is refused before any call
    n = len(_turns())
    routes.engine(h.ctx).revoked["agent.halver"] = {"*"}  # in-process host policy only: no API sets it
    run = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert run["status"] == "failed" and len(_turns()) == n, run


async def test_the_agents_of_a_workflow_survive_export_and_import(running_app):
    h = await running_app()
    api = h.api
    await api.post(f"{W}/import", json={"bundle": graph()})
    ex = (await api.get(f"{W}/placed-agent/export")).json()
    assert ex["definition"]["agents"]["halver"]["instructions"].startswith("Halve")
    await api.delete(f"{W}/placed-agent")
    r = await api.post(f"{W}/import", json={"bundle": ex["project"]})
    assert r.status_code == 201, r.text
    back = (await api.get(f"{W}/placed-agent")).json()
    assert back["errors"] == [] and back["definition"]["agents"] == graph()["agents"]


async def test_a_placed_agent_is_reusable_from_the_library_and_resolves_as_a_site(running_app):
    h = await running_app()
    api = h.api
    opts = (await api.get(f"{W}/agents/options")).json()
    assert opts["defaultSkill"] == "workflow.agent@1" and opts["live"] is False
    assert {"workflow.agent@1", "fixture.measure_agent@1"} <= {s["ref"] for s in opts["skills"]}
    assert opts["adapters"]["agent-cli"]["settings"]["toolCalls"]["fixed"]
    await api.post(f"{W}/import", json={"bundle": graph()})
    items = (await api.get(f"{L}?kind=agent")).json()["items"]
    placed = next(i for i in items if i["id"] == "placed-agent/halver")
    assert placed["placed"] and placed["spec"] == agent() and placed["release"] == LAB
    assert (placed["inputs"], placed["outputs"], placed["outcomes"]) == ({"latency": "LatencyUs"}, {"result": "LatencyUs"}, ["done"])
    # release Agents are still listed beside it ("Existing Agent")
    assert any(i["id"] == "skill-probe@1/fixture.measure_agent" for i in items)
    # another workflow copies the spec in: it validates on its own, under its own Agent id
    other = graph("copied-agent")
    other["agents"] = {"reviewer": placed["spec"]}
    for n in ("first", "second"):
        other["nodes"][n] |= {"handler": "agent:reviewer", "role": "agent.reviewer"}
    assert (await api.post(f"{W}/import", json={"bundle": other})).status_code == 201
    # the site lists its Skill, and a library adoption of a placed Agent is refused (it is edited in place)
    r = await api.post(f"{L}/workflows/placed-agent/adoptions/preview", json={"sites": [["first"]], "skill": "fixture.measure_agent@1"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PLACED_AGENT", r.text


async def test_a_placed_agent_is_given_its_agents_md_files_in_order_with_discovery_turned_off(running_app, settings,
                                                                                             tmp_path):
    settings.workflows = {"live_models": True}
    h = await running_app()
    api = h.api
    f = tmp_path / "AGENTS.md"
    f.write_text("Shared: report microseconds.\n")
    imp = (await api.post(f"{L}/agents-md/import", json={"path": str(f)})).json()
    assert imp["text"].startswith("Shared:") and imp["origin"]["path"] == str(f)
    lib = (await api.post(f"{L}/agents-md", json={"name": "latency-rules", "text": imp["text"], "origin": imp["origin"]}))
    assert lib.status_code == 201 and lib.json()["ref"] == "latency-rules@1"
    assert (await api.post(f"{L}/agents-md", json={"name": "latency-rules", "text": "v2"})).json()["revision"] == 2
    assert (await api.post(f"{L}/agents-md", json={"name": "empty", "text": " "})).status_code == 400
    files = (await api.get(f"{L}/agents-md")).json()["files"]
    assert [(x["name"], [r["revision"] for r in x["revisions"]]) for x in files] == [("latency-rules", [1, 2])]
    d = graph(halver=agent(agentsMd={"inherit": True, "files": [{"title": "Own", "text": "Own: round up."}]}))
    d["agentsMd"] = [{"ref": "latency-rules@1", "title": "latency-rules r1", "text": imp["text"]}]
    assert (await _validate(api, d))["valid"]
    bad = copy.deepcopy(d)
    bad["agentsMd"] = [{"text": ""}, {"ref": "x", "text": "a", "colour": 1}]
    bad["agents"]["halver"]["agentsMd"]["isolate"] = "yes"
    got = {(e["path"], e["code"]) for e in (await _validate(api, bad))["errors"]}
    assert {("agentsMd.0.text", "empty_agents_md"), ("agentsMd.1.ref", "bad_ref"), ("agentsMd.1.colour", "unknown_field"),
            ("agents.halver.agentsMd.isolate", "bad_agents_md")} <= got, got
    assert (await api.post(f"{W}/import", json={"bundle": d})).status_code == 201
    _queue(_reply(50), _reply(25))
    run = (await api.post(f"{W}/placed-agent/runs?wait=true", json={"mode": "live", "inputs": {"startUs": 100}})).json()
    assert run["status"] == "completed", run
    t = _turns()[0]
    assert t["prompt"].index("Shared: report microseconds.") < t["prompt"].index("Own: round up.")
    assert t["standalone"] and t["env"].get("OPENCODE_DISABLE_PROJECT_CONFIG") == "1"
    # the files are part of the composition: another text is another digest; without agentsMd nothing changes
    rels = routes.engine(h.ctx).releases
    reg = rels[LAB]
    a = inline.compose(reg, d["agents"], rels, d["agentsMd"])
    b = inline.compose(reg, d["agents"], rels, [{"text": "other"}])
    assert a.digest != b.digest
    role = a.handlers["agent:halver"].role
    assert [n for n, _ in role.agents_md] == ["latency-rules r1", "Own"] and role.isolate
    plain = inline.compose(reg, {"halver": agent()}, rels).handlers["agent:halver"].role
    assert plain.agents_md == () and plain.isolate is False


async def test_agents_md_limits_count_the_effective_list_and_the_preview_is_what_the_calls_get(running_app, monkeypatch):
    from backend.app import instructions
    from backend.app.workflows.native import runtime

    h = await running_app()
    api = h.api
    shared = [{"ref": "team@1", "title": "team r1", "text": "Team.  \n"}, {"title": "Notes", "text": "Notes."}]
    spec = agent(agentsMd={"inherit": True, "files": [{"ref": "team@1", "title": "team r1", "text": "Team.  \n"},
                                                       {"title": "Own", "text": "Own."}]})
    # a library revision listed in both lists is given once, where the Agent lists it
    assert [n for n, _ in inline.agents_md_of(spec, shared)] == ["Notes", "team r1", "Own"]
    pv = (await api.post(f"{W}/agents/agents-md/preview", json={"spec": spec, "shared": shared})).json()
    assert [f["label"] for f in pv["files"]] == ["Notes", "team r1", "Own"] and pv["problems"] == []
    rels = routes.engine(h.ctx).releases
    role = inline.compose(rels[LAB], {"halver": spec}, rels, shared).handlers["agent:halver"].role
    assert pv["prompt"] == instructions.files_section(list(role.agents_md))
    req = runtime.build_request(inline.compose(rels[LAB], {"halver": spec}, rels, shared).handlers["agent:halver"],
                                {}, "skill text", {"package": "p", "digest": "d"}, [])
    assert pv["prompt"] + "\n\n# Skill" in req["messages"][0]["content"]
    # the limit counts the shared files an Agent inherits with its own
    monkeypatch.setattr(instructions, "MAX_FILES", 2)
    d = graph(halver=spec)
    d["agentsMd"] = shared
    errs = {(e["path"], e["code"]) for e in (await _validate(api, d))["errors"]}
    assert ("agents.halver.agentsMd", "too_many_agents_md") in errs, errs
    pv = (await api.post(f"{W}/agents/agents-md/preview", json={"spec": spec, "shared": shared})).json()
    assert [p["code"] for p in pv["problems"]] == ["too_many_agents_md"]


async def test_library_agents_md_files_are_named_revised_explicitly_and_listed_with_their_users(running_app):
    h = await running_app()
    api = h.api
    one = (await api.post(f"{L}/agents-md", json={"name": "docs", "text": "Docs v1.", "create": True})).json()
    assert one["ref"] == "docs@1" and one["created"]
    # an import (or any create) never revises another file of the same name
    taken = await api.post(f"{L}/agents-md", json={"name": "docs", "text": "Other project's AGENTS.md", "create": True})
    assert taken.status_code == 409 and taken.json()["error"]["code"] == "NAME_TAKEN"
    stale = await api.post(f"{L}/agents-md", json={"name": "docs", "text": "Docs v2.", "base": 0})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "STALE_REVISION"
    two = (await api.post(f"{L}/agents-md", json={"name": "docs", "text": "Docs v2.", "base": 1})).json()
    assert two["ref"] == "docs@2" and two["created"]
    same = (await api.post(f"{L}/agents-md", json={"name": "docs", "text": "Docs v2.", "base": 2})).json()
    assert same["ref"] == "docs@2" and same["created"] is False
    d = graph(halver=agent(agentsMd={"files": [{"ref": "docs@1", "title": "docs r1", "text": "Docs v1."}]}))
    assert (await api.post(f"{W}/import", json={"bundle": d})).status_code == 201
    items = (await api.get(f"{L}?kind=agentsmd")).json()["items"]
    assert [(i["id"], i["revisions"], i["status"], i["callers"]) for i in items] == [("docs", ["docs@1", "docs@2"], "revision", 1)]
    got = (await api.get(f"{L}/agents-md/docs")).json()["revisions"]
    assert [u["where"] for u in got[0]["callers"]] == ["agent halver"] and got[1]["callers"] == []
    assert (await api.get(f"{L}/agents-md/nope")).status_code == 404


async def test_a_bad_shared_ref_is_a_diagnostic_and_conflicting_copies_of_a_revision_are_refused(running_app):
    h = await running_app()
    api = h.api
    spec = agent(agentsMd={"inherit": True, "files": [{"ref": "team@1", "title": "team r1", "text": "Team."}]})
    # a ref of the wrong type (a list, a dict) is reported, never a crash
    for bad in (["x"], {"a": 1}):
        shared = [{"ref": bad, "text": "Odd."}]
        assert [n for n, _ in inline.agents_md_of(spec, shared)] == ["AGENTS.md 1", "team r1"]
        r = await api.post(f"{W}/agents/agents-md/preview", json={"spec": spec, "shared": shared})
        assert r.status_code == 200 and "bad_ref" in [p["code"] for p in r.json()["problems"]], r.text
        d = graph(halver=spec)
        d["agentsMd"] = shared
        assert "bad_ref" in [e["code"] for e in (await _validate(api, d))["errors"]]
    # the same revision with the same text is given once; with another text, both stay and it is refused
    same = [{"ref": "team@1", "title": "team r1", "text": "Team."}]
    assert inline.agents_md_of(spec, same) == [("team r1", "Team.")]
    assert (await api.post(f"{W}/agents/agents-md/preview", json={"spec": spec, "shared": same})).json()["problems"] == []
    other = [{"ref": "team@1", "title": "team r1", "text": "Team, edited."}]
    assert [t for _, t in inline.agents_md_of(spec, other)] == ["Team, edited.", "Team."]
    pv = (await api.post(f"{W}/agents/agents-md/preview", json={"spec": spec, "shared": other})).json()
    assert [p["code"] for p in pv["problems"]] == ["conflicting_agents_md"]
    d = graph(halver=spec)
    d["agentsMd"] = other
    errs = {(e["path"], e["code"]) for e in (await _validate(api, d))["errors"]}
    assert ("agents.halver.agentsMd", "conflicting_agents_md") in errs, errs
