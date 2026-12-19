"""A project Agent on a live Model (`provider.host-cli@1`, `studio/impls/hostcli.py`): chosen in the inspector's
Apply with a provider, a model and optionally a reasoning level, refused unless the host allows live models and
enables that provider (at Apply, at launch and at the call), and answering a Reader -> Checker -> Text End run through
the host's agent CLI with the Agents' real instructions, typed inputs and outcomes, a refused reply asked again. The
CLI is the fake opencode of tests/fakes (its replies queued, its prompts recorded): no live call, no credential."""
import asyncio
import json
import os
from pathlib import Path

import pytest

from backend.app.studio import impls
from backend.app.studio.impls import hostcli
from backend.app.workflows.engine import Fail
from test_studio_new_agent import CHECKER, READER, flat_graph
from test_studio_routes import Http, init

LIVE = {"provider": "opencode", "model": "fake/alpha"}


def _state() -> Path:
    return Path(os.environ["FAKE_AGENT_STATE"])


def _queue(*replies: str) -> None:
    (_state() / "opencode_replies.json").write_text(json.dumps(list(replies)))


def _turns() -> list[dict]:
    f = _state() / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def _reply(outcome: str, data: dict) -> str:
    return "Here is my answer.\n```json\n" + json.dumps({"outcome": outcome, "data": data}) + "\n```"


async def _project(api):
    await init(api)
    h = Http(api)
    p = (await h.ok("post", "/projects", {"name": "Wiki", "requestId": "p1"}))["project"]
    r = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n1", "name": "Reader"})
    c = await h.ok("post", f"/projects/{p}/agents", {"requestId": "n2", "name": "Checker"})
    return h, p, r, c


async def _apply(h, a, key, **body):
    return await h.api.post(f"{h.base}/agents/{a['definition']}/apply",
                            json=dict(body, requestId=key, baseRevision=a["revision"]))


async def _models(h, p):
    return [i["name"] for i in (await h.ok("get", f"/projects/{p}/catalog"))["definitions"] if i["kind"] == "model"]


async def _finish(h, rid):
    for _ in range(200):
        got = await h.ok("get", f"/runs/{rid}")
        if got["status"] in ("completed", "failed", "cancelled"):
            return got
        await asyncio.sleep(0.05)
    raise AssertionError(got)


async def test_a_live_model_is_an_explicit_choice_the_host_settings_decide(api, settings):
    h, p, r, _ = await _project(api)
    off = await h.ok("get", "/live")
    assert off["live"] is False and off["provider"] == hostcli.REF and "opencode" in off["providers"]
    res = await _apply(h, r, "a1", liveModel=LIVE)
    assert res.status_code == 409 and res.json()["error"]["code"] == "live_off"
    assert await _models(h, p) == ["Local test model"]  # nothing made
    settings.workflows = {"live_models": True}
    assert (await h.ok("get", "/live"))["live"] is True
    bad = await _apply(h, r, "a2", liveModel={"provider": "opencode", "model": "no spaces allowed"})
    assert bad.status_code == 422 and bad.json()["error"]["details"]["diagnostics"][0]["path"] == "liveModel.model"
    ok = await _apply(h, r, "a3", liveModel=LIVE, interface=READER)
    assert ok.status_code == 201, ok.text
    a = ok.json()
    assert [m["name"] for m in a["made"]] == ["Live opencode fake-alpha"]
    view = await h.ok("get", f"/agents/{a['definition']}")
    assert view["liveModel"] == {"provider": "opencode", "model": "fake/alpha"} and view["generatedSkill"]
    # the generated Skill of a live Agent is prose: its typed ports and outcomes, no expression
    sk = await h.ok("get", f"/revisions/{a['body']['skill']}")
    assert "outputs" not in sk["skill"]["meta"] and "parameters" not in sk["skill"]["meta"]
    f = await h.api.get(f"{h.base}/revisions/{a['body']['skill']}/files", params={"path": "SKILL.md"})
    text = json.dumps(f.json())
    assert "Outcomes" in text and "`answer`: Text" in text
    assert _turns() == []  # choosing a live Model calls nothing


async def test_project_answers_wiki_discussions(api, settings, workspace):
    settings.workflows = {"live_models": True}
    h, p, r, c = await _project(api)
    r = (await _apply(h, r, "a1", liveModel=LIVE, interface=READER)).json()
    c = (await _apply(h, c, "a2", liveModel=LIVE, interface=CHECKER)).json()
    await h.component(p, "workflow", "Research", flat_graph(r, c))
    workflow = await h.component(p, "workflow", "Wiki", flat_graph(r, c))
    choices = (await api.get("/api/v1/studio/discussion-workflows")).json()["workflows"]
    [choice] = [w for w in choices if w["name"] in ("Wiki", "Research")]
    assert choice["name"] == "Wiki"
    doc = await api.open_doc()
    (workspace / "operations.md").write_text("The captured trace is saved as graph.json.")
    _queue(*[_reply("done", {"answer": "Operations"}), _reply("done", {"verdict": "Verified.", "ok": True})] * 2)
    response = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "What is captured?",
        "model_choice": {"agent_system": choice["id"]}})
    assert response.status_code == 201, response.text
    events = await api.wait_job(response.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    assert events[-1]["payload"]["text"] == "Verified."
    updates = [e['payload'] for e in events if e['type'] == 'delta']
    assert any('✓ Reader' in u['text'] and 'Checker' in u['text'] and u['replace'] for u in updates)
    rid = next(e["payload"]["run_id"] for e in events if e["type"] == "agent_system")
    assert (await h.ok("get", f"/runs/{rid}"))["revision"] == workflow["revision"]
    assert "captures PyTorch operations" in _turns()[0]["prompt"]
    assert "graph.json" in _turns()[0]["prompt"]
    reply = await api.post(f"/api/v1/threads/{response.json()['thread_id']}/messages", json={"text": "Why?"})
    events = await api.wait_job(reply.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    assert "Verified." in _turns()[2]["prompt"]


async def test_answer_link_reads_only_the_cited_frozen_excerpt(api, settings, monkeypatch):
    from backend.app import discussion_evidence

    settings.workflows = {"live_models": True}
    h, p, r, c = await _project(api)
    r = (await _apply(h, r, "a1", liveModel=LIVE, interface=READER)).json()
    c = (await _apply(h, c, "a2", liveModel=LIVE, interface=CHECKER)).json()
    await h.component(p, "workflow", "Wiki", flat_graph(r, c))
    key = 'aaaa000000000000:1'
    chunk = f'raw/xe-has/has-share/sample file.docx#{key}\nFour lines.'
    other = 'Bspec: raw/BSpec/other.htm#bbbb000000000000:2\nUnrelated.'
    monkeypatch.setattr(discussion_evidence, 'collect', lambda *args: (
        f'History\n\nRaw excerpts:\n{chunk}\n\n{other}', [chunk, other]))
    _queue(_reply('done', {'answer': 'Four'}), _reply('done', {'verdict': f'Four (#{key})', 'ok': True}))
    choice = (await api.get('/api/v1/studio/discussion-workflows')).json()['workflows'][0]
    doc = await api.open_doc()
    response = await api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        'whole_document': True, 'version_sha256': doc['sha256'], 'question': 'How many?',
        'model_choice': {'agent_system': choice['id']}})
    events = await api.wait_job(response.json()['job_id'])
    text = events[-1]['payload']['text']
    url = text.split('](')[1].split(')')[0]
    source = await api.get(url)
    assert source.status_code == 200 and source.text == chunk
    assert source.headers['content-type'].startswith('text/plain')
    assert (await api.get(url.replace(key, '0000000000000000:1'))).status_code == 404


async def test_a_live_reader_and_checker_answer_the_question_through_the_host_cli(api, settings):
    settings.workflows = {"live_models": True}
    h, p, r, c = await _project(api)
    r = (await _apply(h, r, "a1", liveModel=LIVE, interface=READER,
                      instructions="Answer the question from the evidence only; quote it.")).json()
    c = await _apply(h, c, "a2", liveModel=LIVE, interface=CHECKER,
                     instructions="Check that the answer is supported by the question's evidence.")
    c = c.json()
    assert c["made"] == [] and c["body"]["model"] == r["body"]["model"]  # the same live Model, reused
    w = await h.component(p, "workflow", "Wiki reader", flat_graph(r, c))
    ins = {"question": await h.input(p, "question", "Text", "Who maintains the xe-has-kb wiki?"),
           "evidence": await h.input(p, "evidence", "Text", "ops/README.md: The ops team maintains this wiki.")}
    _queue(_reply("done", {"answer": "The ops team maintains it (ops/README.md)."}),
           "I think it is fine.",  # not one JSON object: refused, and asked again
           _reply("done", {"verdict": "Supported by ops/README.md.", "ok": True}))
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    got = await _finish(h, run["run"])
    assert got["status"] == "completed", got
    assert got["outputs"]["outputs"] == {"text": "Supported by ops/README.md."}
    turns = _turns()
    assert len(turns) == 3
    reader, checker, again = (t["prompt"] for t in turns)
    assert "Answer the question from the evidence only; quote it." in reader
    assert "Who maintains the xe-has-kb wiki?" in reader and "The ops team maintains this wiki." in reader
    assert "'answer': Text" in reader and "['done']" in reader
    assert "Check that the answer is supported" in checker and "The ops team maintains it (ops/README.md)." in checker
    assert "Your last answer was refused" in again
    assert (_state() / "opencode_last_model").read_text() == "fake/alpha"


async def test_a_live_model_keeps_its_reasoning_level_and_the_cli_runs_at_it(api, settings):
    settings.workflows = {"live_models": True}
    h, p, r, c = await _project(api)
    for key, spec, path in (("b1", {**LIVE, "variant": "-high"}, "liveModel.variant"),
                            ("b2", {**LIVE, "variant": 3}, "liveModel.variant"),
                            ("b3", {**LIVE, "model": "fake/alpha#no spaces"}, "liveModel.model")):
        bad = await _apply(h, r, key, liveModel=spec)
        assert bad.status_code == 422 and bad.json()["error"]["details"]["diagnostics"][0]["path"] == path, bad.text
    assert await _models(h, p) == ["Local test model"]
    # `variant` is kept in the Model's model setting, in place of a level typed there
    r = (await _apply(h, r, "a1", liveModel={**LIVE, "model": "fake/alpha#low", "variant": "high"},
                      interface=READER)).json()
    assert [m["name"] for m in r["made"]] == ["Live opencode fake-alpha high"]
    assert (await h.ok("get", f"/agents/{r['definition']}"))["liveModel"]["model"] == "fake/alpha#high"
    # a level alone: the provider's default model at that level
    c = (await _apply(h, c, "a2", liveModel={"provider": "opencode", "model": "#low"}, interface=CHECKER)).json()
    assert [m["name"] for m in c["made"]] == ["Live opencode default low"]
    w = await h.component(p, "workflow", "Wiki reader", flat_graph(r, c))
    ins = {"question": await h.input(p, "question", "Text", "Q?"), "evidence": await h.input(p, "evidence", "Text", "E.")}
    _queue(_reply("done", {"answer": "A."}), _reply("done", {"verdict": "Supported.", "ok": True}))
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    got = await _finish(h, run["run"])
    assert got["status"] == "completed", got
    # OpenCode v2 takes the level in the model (the fake's configured default model is fake/alpha)
    assert [t["model"] for t in _turns()] == ["fake/alpha#high", "fake/alpha#low"]


async def test_opencode_v1_gets_the_live_models_level_as_its_variant(running_app, settings):
    settings.workflows = {"live_models": True}
    (_state() / "opencode_version").write_text("1.18.3")  # before the app first asks the CLI its version
    app = await running_app()
    h, p, r, c = await _project(app.api)
    r = (await _apply(h, r, "a1", liveModel={**LIVE, "variant": "high"}, interface=READER)).json()
    c = (await _apply(h, c, "a2", liveModel=LIVE, interface=CHECKER)).json()
    w = await h.component(p, "workflow", "Wiki reader", flat_graph(r, c))
    ins = {"question": await h.input(p, "question", "Text", "Q?"), "evidence": await h.input(p, "evidence", "Text", "E.")}
    _queue(_reply("done", {"answer": "A."}), _reply("done", {"verdict": "Supported.", "ok": True}))
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    got = await _finish(h, run["run"])
    assert got["status"] == "completed", got
    # v1 takes the model as it is and the level as --variant; a Model without a level passes none
    assert [(t["model"], t["variant"]) for t in _turns()] == [("fake/alpha", "high"), ("fake/alpha", None)]


@pytest.mark.parametrize("setting, parts", [("p/m#high", ("p/m", "high")), ("#high", ("", "high")), ("p/m", ("p/m", None)),
                                            ("", ("", None)), (None, ("", None)), ("p/m#", ("p/m", ""))])
def test_a_model_setting_splits_into_model_and_reasoning_level(setting, parts):
    assert hostcli.split_model(setting) == parts
    if parts[1] != "":
        assert hostcli.join_model(*parts) == (setting or "")


async def test_a_live_run_is_refused_at_launch_when_the_host_no_longer_calls_it(running_app, settings):
    settings.workflows = {"live_models": True}
    app = await running_app()
    h, p, r, c = await _project(app.api)
    r = (await _apply(h, r, "a1", liveModel={"provider": "codex", "model": ""}, interface=READER)).json()
    c = (await _apply(h, c, "a2", interface=CHECKER)).json()
    w = await h.component(p, "workflow", "Wiki reader", flat_graph(r, c))
    ins = {"question": await h.input(p, "question", "Text", "Q?"), "evidence": await h.input(p, "evidence", "Text", "E.")}
    url = "/api/v1/studio/live"
    assert (await h.api.post(url, json={"live": False})).status_code == 200
    assert (await h.api.post(url, json={"live": "false"})).status_code == 400
    denied = await h.api.post(url, json={"live": True}, headers={"X-Studio-Token": "project"})
    assert denied.status_code == 403
    assert (await h.ok("get", "/live"))["live"] is False
    doc = await app.api.open_doc()
    choice = (await app.api.get('/api/v1/studio/discussion-workflows')).json()['workflows'][0]
    refused = await app.api.post(f"/api/v1/documents/{doc['document_id']}/threads", json={
        'whole_document': True, 'version_sha256': doc['sha256'], 'question': 'Test?',
        'model_choice': {'agent_system': choice['id']}})
    assert refused.status_code == 400 and 'Enable Live model calls' in refused.text
    off = await h.api.post(f"{h.base}/runs", json={"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    assert off.status_code == 422 and off.json()["error"]["code"] == "live_off", off.text
    assert (await h.api.post(url, json={"live": True})).json() == {"live": True}
    app.ctx.providers.adapters.pop("codex")  # the host no longer enables that CLI
    gone = await h.api.post(f"{h.base}/runs", json={"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r2"})
    assert gone.status_code == 422 and gone.json()["error"]["code"] == "provider_unavailable"
    assert "Reader" in gone.json()["error"]["message"]
    assert (await h.ok("get", "/live"))["providers"] == ["opencode", "antigravity"]


async def test_the_call_itself_checks_the_host_again(api, settings):
    req = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}], "role": {"title": "T"}}
    with pytest.raises(Fail) as e:
        await asyncio.to_thread(hostcli.HostCliProvider().answer, {}, {}, dict(LIVE), request=req)
    assert e.value.code == "live_off"
    settings.workflows = {"live_models": True}
    with pytest.raises(Fail) as e:
        await asyncio.to_thread(hostcli.HostCliProvider().answer, {}, {}, {"provider": "other"}, request=req)
    assert e.value.code == "provider_unavailable"
    assert not impls.is_double(hostcli.HostCliProvider)  # the test faults never act on it
    assert _turns() == []


GATE = {"inputs": {"question": "Text"}, "outputs": {"note": "Text"}, "outcomes": {"done": ["note"], "skip": []}}


def gate_graph(g):
    """One live Agent with an outcome `skip` that writes no output, then a Text End of the question."""
    return {"schemaVersion": 4, "registry": "studio@1", "entry": "Gate", "returns": ["completed"],
            "data": {"question": {"type": "Text", "input": "question"}, "note": {"type": "Text"}, "text": {"type": "Text"}},
            "nodes": {"Gate": {"kind": "agent", "handler": g["handler"], "role": g["handler"],
                               "skill": f"skill.{g['body']['skill']}", "in": {"question": "question"}, "out": {"note": "note"},
                               "next": {"done": {"node": "End"}, "skip": {"node": "End"}}},
                      "End": {"kind": "end", "handler": "core.text-end@1", "in": {"text": "question"},
                              "out": {"text": "text"}}}}


@pytest.mark.parametrize("bad,why", [
    ('{"outcome": "skip"}', "data is missing"),
    ('{"outcome": "skip", "data": "fine"}', "data must be an object, not str"),
    ('{"outcome": "skip", "data": []}', "data must be an object, not list"),
    ('{"outcome": 1, "data": {}}', "outcome must be the name of one outcome"),
    ('{"outcome": "skip", "data": {}, "note": "x"}', "not note"),
    ('["skip"]', "the answer has no JSON object"),
])
async def test_a_malformed_envelope_is_refused_with_why_and_asked_again_never_read_as_empty(api, settings, bad, why):
    settings.workflows = {"live_models": True}
    h, p, g, _ = await _project(api)
    g = (await _apply(h, g, "a1", liveModel=LIVE, interface=GATE)).json()
    w = await h.component(p, "workflow", "Gate", gate_graph(g))
    ins = {"question": await h.input(p, "question", "Text", "Is this in scope?")}
    # refused, then answered properly: the run completes on the second reply
    _queue(bad, '{"outcome": "skip", "data": {}}')
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r1"})
    got = await _finish(h, run["run"])
    assert got["status"] == "completed", got
    turns = _turns()
    assert len(turns) == 2 and "Your last answer was refused" in turns[1]["prompt"] and why in turns[1]["prompt"]
    # malformed twice: the step fails; the malformed reply is never taken as `skip` with empty data
    _queue(bad, bad)
    run = await h.ok("post", "/runs", {"project": p, "revision": w["revision"], "inputs": ins, "requestId": "r2"})
    got = await _finish(h, run["run"])
    assert got["status"] == "failed", got
    assert why in json.dumps(got)


def test_the_envelope_is_strict():
    assert hostcli.envelope({"outcome": "done", "data": {}}) == ("done", {})
    assert hostcli.envelope({"outcome": "done", "data": {"a": 1}}) == ("done", {"a": 1})
    for bad in (None, "x", [], {"data": {}}, {"outcome": "", "data": {}}, {"outcome": "done"},
                {"outcome": "done", "data": None}, {"_refused": "too long"}, {"_unparsable": "text"}):
        with pytest.raises(impls.RefusedReply):
            hostcli.envelope(bad)


async def test_the_live_options_say_what_the_cli_itself_may_do(api, settings):
    h, *_ = await _project(api)
    lo = await h.ok("get", "/live")
    assert set(lo["behaviour"]) == set(lo["choices"])
    assert "own configured permissions" in lo["behaviour"]["opencode"] and "read-only" in lo["behaviour"]["codex"]
    desc = next(d for d in json.loads((Path(hostcli.__file__).parents[1] / "catalog" / "core.json").read_text())
                ["descriptors"] if d["ref"] == hostcli.REF)
    assert "fresh read-only" not in desc["description"] and "own configured permissions" in desc["description"]
