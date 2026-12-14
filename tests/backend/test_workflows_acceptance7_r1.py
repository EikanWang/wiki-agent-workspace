"""DAT-06, second round: a valid zero and a valid false are supplied as native workflow inputs, stored as value
versions, given as typed run inputs and run, and they reach the run's data versions and the Agent's captured input
unchanged (not null, absent or a string). Null, absence, duplicate keys in a record are refused by
test_workflows_acceptance7.py; here the Boolean input's own refusals are kept to one stimulus each."""

from __future__ import annotations

import copy
import dataclasses
import json

W = "/api/v1/workflows"


def _is_zero(x) -> bool:
    return type(x) is int and x == 0  # False == 0 in Python: the type is part of the check


def _version(data: dict, name: str) -> dict:
    got = [v for v in data["versions"] if v["data"] == name]
    assert len(got) == 1, [v["data"] for v in data["versions"]]
    return got[0]


# =========================================================================== zero: profile-demo@1 (shipped)
async def test_dat06_zero_is_stored_run_and_reaches_the_agents_projected_input(running_app, monkeypatch):
    from backend.app.workflows.native import profile

    seen: list[dict] = []
    invoke = profile.ScriptedAnalyst.invoke

    async def recording(self, request, tools):
        seen.append(json.loads(json.dumps(request["data"])))
        return await invoke(self, request, tools)

    monkeypatch.setattr(profile.ScriptedAnalyst, "invoke", recording)
    h = await running_app()
    api = h.api
    wf = f"{W}/{profile.WORKFLOW}"
    assert (await api.post(f"{W}/templates/{profile.WORKFLOW}")).status_code == 201
    value = {"latencyUs": 70, "counters": [{"id": "bandwidth", "value": 0, "unit": "GB/s"},
                                           {"id": "occupancy", "value": 0, "unit": "%"}]}
    r = await api.post(f"{wf}/values", json={"name": "profile", "value": value})
    assert r.status_code == 201, r.text
    stored = r.json()
    assert [_is_zero(c["value"]) for c in stored["value"]["counters"]] == [True, True]
    listed = next(v for v in (await api.get(f"{wf}/values")).json()["values"] if v["id"] == stored["id"])
    assert listed["value"] == value and all(_is_zero(c["value"]) for c in listed["value"]["counters"])

    r = await api.post(f"{wf}/runs?wait=true", json={"values": {"profile": stored["id"]}, "inputs": {"goalUs": 70}})
    assert r.status_code == 201 and r.json()["status"] == "completed", r.text
    data = (await api.get(f"{W}/runs/{r.json()['id']}/data")).json()
    src = _version(data, "source")
    assert (src["valueRef"], src["origin"], src["value"]) == (stored["id"], "example", value)
    assert all(_is_zero(c["value"]) for c in src["value"]["counters"])
    visible = _version(data, "visible")["value"]  # the projection keeps the pinned row with its zero
    assert visible == {"latencyUs": 70, "counters": [{"id": "bandwidth", "value": 0, "unit": "GB/s"}]}
    assert _is_zero(visible["counters"][0]["value"])
    [inv] = [i for i in data["invocations"] if i["node"] == "analyze"]
    assert inv["input"] == {"profile": visible, "goalUs": 70} and _is_zero(inv["input"]["profile"]["counters"][0]["value"])
    assert seen == [inv["input"]]  # what the model was given is the captured input
    # a zero the Agent computes is kept too (gap 70 − 70)
    out = _version(data, "comment")["value"]
    assert out == {"gapUs": 0, "usedIds": ["bandwidth"]} and _is_zero(out["gapUs"])


# =========================================================================== false: canvas-lab@1 (shipped), imported graph
FLAG = {"schemaVersion": 4, "id": "dat06-flag", "revision": 1, "registry": "canvas-lab@1", "entry": "notify",
        "returns": ["completed"],
        "data": {"flag": {"type": "Boolean", "input": "flag"}, "lat": {"type": "LatencyUs", "input": "latency"},
                 "res": {"type": "LatencyUs"}, "fin": {"type": "LatencyUs"}},
        "nodes": {"notify": {"kind": "task", "handler": "lab.notify", "in": {"flag": "flag", "latency": "lat"},
                             "out": {"result": "res"}, "next": {"done": {"node": "done"}}},
                  "done": {"kind": "end", "handler": "lab.done", "in": {"result": "res"}, "out": {"final": "fin"}}}}


async def test_dat06_false_is_stored_and_run_as_a_boolean_input_and_is_not_null_zero_or_a_string(running_app):
    h = await running_app()
    api = h.api
    wf = f"{W}/{FLAG['id']}"
    assert (await api.post(f"{W}/import", json={"text": json.dumps(FLAG)})).status_code == 201
    inputs = {i["name"]: i["type"] for i in (await api.get(f"{wf}/values")).json()["inputs"]}
    assert inputs == {"flag": "Boolean", "latency": "LatencyUs"}

    r = await api.post(f"{wf}/values", json={"name": "flag", "value": False})
    assert r.status_code == 201, r.text
    stored = r.json()
    assert stored["type"] == "Boolean" and stored["value"] is False
    assert [v["value"] for v in (await api.get(f"{wf}/values")).json()["values"]] == [False]

    async def flag_of_run(body: dict) -> dict:
        r = await api.post(f"{wf}/runs?wait=true", json=body)
        assert r.status_code == 201 and r.json()["status"] == "completed", r.text
        data = (await api.get(f"{W}/runs/{r.json()['id']}/data")).json()
        v = _version(data, "flag")
        assert v["value"] is False and v["type"] == "Boolean", v
        assert [(c["node"], c["port"]) for c in v["consumers"]] == [("notify", "flag")]  # read by the task
        assert _version(data, "fin")["value"] == 5
        return v

    by_value = await flag_of_run({"values": {"flag": stored["id"]}, "inputs": {"latency": 5}})
    assert (by_value["valueRef"], by_value["origin"], by_value["sha256"]) == (stored["id"], "example", stored["sha256"])
    typed = await flag_of_run({"inputs": {"flag": False, "latency": 5}})
    assert typed["valueRef"] is None and typed["sha256"] == stored["sha256"]

    # one stimulus each: null, the string "false" and 0 are not a Boolean; absence is its own diagnostic
    refused = {"null": (None, "not null"), "string": ("false", "not a string"), "zero": (0, "not a number")}
    for what, (bad, says) in refused.items():
        r = await api.post(f"{wf}/values", json={"name": "flag", "value": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (400, "INVALID_VALUE"), (what, r.text)
        [p] = r.json()["error"]["details"]["problems"]
        assert (p["path"], p["code"]) == ("flag", "type_mismatch") and p["message"].endswith(says), (what, p)
        r = await api.post(f"{wf}/runs?wait=true", json={"inputs": {"flag": bad, "latency": 5}})
        assert r.status_code == 400, (what, r.text)
        [p] = r.json()["error"]["details"]["problems"]
        assert (p["path"], p["code"]) == ("inputs.flag", "type_mismatch") and p["message"].endswith(says), (what, p)
    r = await api.post(f"{wf}/runs?wait=true", json={"inputs": {"latency": 5}})
    assert r.status_code == 400 and [(p["path"], p["code"]) for p in r.json()["error"]["details"]["problems"]] == [
        ("inputs.flag", "missing_input")], r.text
    assert [v["value"] for v in (await api.get(f"{wf}/values")).json()["values"]] == [False]  # nothing refused stored
    assert len((await api.get(f"{W}/runs/list?workflow={FLAG['id']}")).json()["runs"]) == 2  # nor run


# =========================================================================== false into an Agent (test-only port)
async def test_dat06_false_reaches_the_agents_captured_and_model_input(running_app, monkeypatch):
    """No shipped Agent has a Boolean port, so skill-probe@1 is replaced in-process (restored afterwards) by a copy
    whose fixture.measure_agent also reads a Boolean `flag`; everything else goes through the API."""
    from backend.app.workflows.native import canvas
    from backend.app.workflows.native.registry import Port
    from backend.app.workflows.routes import engine

    seen: list[dict] = []
    invoke = canvas.ScriptedMeasure.invoke

    async def recording(self, request, tools):
        seen.append(json.loads(json.dumps(request["data"])))
        return await invoke(self, request, tools)

    monkeypatch.setattr(canvas.ScriptedMeasure, "invoke", recording)
    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    reviewed = eng.releases[canvas.PROBE]
    reg = copy.copy(reviewed)
    reg.handlers = dict(reviewed.handlers)
    agent = reg.handlers["fixture.measure_agent"]
    reg.handlers["fixture.measure_agent"] = dataclasses.replace(agent, inputs={**agent.inputs, "flag": Port("Boolean")})
    eng.releases[canvas.PROBE] = reg
    try:
        d = canvas.definition_for("skill-editor-probe")
        d["id"] = "dat06-flag-agent"
        d["data"]["flag"] = {"type": "Boolean", "input": "flag"}
        d["nodes"]["tune"]["nodes"]["measure"]["in"]["flag"] = "flag"
        wf = f"{W}/{d['id']}"
        assert (await api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
        stored = (await api.post(f"{wf}/values", json={"name": "flag", "value": False})).json()
        assert stored["value"] is False

        for body in ({"values": {"flag": stored["id"]}, "inputs": {"startUs": 100, "goalUs": 70}},
                     {"inputs": {"startUs": 100, "goalUs": 70, "flag": False}}):
            seen.clear()
            r = await api.post(f"{wf}/runs?wait=true", json=body)
            assert r.status_code == 201 and (r.json()["status"], r.json()["exitReason"]) == ("completed", "target_met"), r.text
            data = (await api.get(f"{W}/runs/{r.json()['id']}/data")).json()
            assert _version(data, "flag")["value"] is False
            invs = [i for i in data["invocations"] if i["node"] == "tune/measure"]
            assert [i["input"] for i in invs] == [{"baseline": 100, "round": 1, "flag": False},
                                                  {"baseline": 76, "round": 2, "flag": False}]
            assert all(i["input"]["flag"] is False for i in invs)
            assert seen == [i["input"] for i in invs]  # the model was given false, not null or "false"
    finally:
        eng.releases[canvas.PROBE] = reviewed
