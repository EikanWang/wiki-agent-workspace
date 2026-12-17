"""New agent sessions of a feature (POST /agent-sessions with `feature`) start on its preferred model and reasoning level."""

from __future__ import annotations

import json

PREFS = "/api/v1/agent-preferences"


async def put(api, scope: str, config: dict, feature: str = "local", **kw):
    r = await api.put(PREFS, json={"feature": feature, "scope": scope, "config": config, **kw})
    assert r.status_code == 200, r.text
    return r


def creator(api):
    async def new(**kw):
        return (await api.post("/api/v1/agent-sessions", json=kw)).json()
    return new


async def test_new_session_starts_on_feature_preference(running_app):
    h = await running_app()
    new = creator(h.api)
    await put(h.api, "feature", {"provider": "codex", "model": "gpt-5", "variant": "high"})
    s = await new(provider="codex", feature="local")
    assert (s["model"], s["variant"]) == ("gpt-5", "high")
    # another provider, another feature, or no feature: the provider's default
    assert (await new(provider="opencode", feature="local"))["model"] is None
    assert (await new(provider="codex", feature="discussion"))["model"] is None
    assert (await new(provider="codex"))["model"] is None
    # an explicit model and a same-provider inherited one win; another provider's is not inherited
    assert (await new(provider="codex", feature="local", model="gpt-5-mini"))["model"] == "gpt-5-mini"
    src = (await new(provider="codex", model="gpt-4.1"))["id"]
    assert (await new(provider="codex", feature="local", inherit_from=src))["model"] == "gpt-4.1"
    oc = (await new(provider="opencode", model="prov/x"))["id"]
    assert (await new(provider="codex", feature="local", inherit_from=oc))["model"] == "gpt-5"
    assert (await new(provider="codex", feature="bogus"))["error"]["code"] == "INVALID_FEATURE"
    await h.stop()


async def test_new_session_feature_clears_the_global_model(running_app):
    h = await running_app()
    new = creator(h.api)
    await put(h.api, "global", {"provider": "codex", "model": "gpt-5", "variant": "high"})
    s = await new(provider="codex")
    assert (s["model"], s["variant"]) == ("gpt-5", "high")  # no feature: the app's default model
    await put(h.api, "feature", {"provider": "codex", "variant": ""})
    s = await new(provider="codex", feature="local")
    assert (s["model"], s["variant"]) == ("gpt-5", None)
    await put(h.api, "feature", {"provider": "codex", "model": "", "variant": ""})
    s = await new(provider="codex", feature="local")
    assert (s["model"], s["variant"]) == (None, None)  # the provider's own default, not the global model
    await h.stop()


async def test_inherited_provider_default_survives_a_global_model(running_app):
    h = await running_app()
    api = h.api
    new = creator(api)
    await put(api, "global", {"provider": "codex", "model": "gpt-5", "variant": "high"})
    await put(api, "feature", {"provider": "codex", "model": "gpt-5.1"})
    src = (await new(provider="codex"))["id"]
    r = await api.put(f"/api/v1/agent-sessions/{src}/model", json={"model": None, "variant": None})
    assert r.status_code == 200 and r.json()["model"] is None, r.text
    # feature-aware: the session the user came from runs the provider's default, so the new one does too
    s = await new(provider="codex", feature="local", inherit_from=src)
    assert (s["model"], s["variant"]) == (None, None)
    # legacy request (no feature): unchanged, the app's default model
    s = await new(provider="codex", inherit_from=src)
    assert (s["model"], s["variant"]) == ("gpt-5", "high")
    await h.stop()


async def test_linked_session_keeps_its_own_model(running_app, fake_env):
    h = await running_app()
    api = h.api
    new = creator(api)
    (fake_env / "opencode_sessions.json").write_text(json.dumps([{"id": "ses_external1", "title": "terminal", "updated": 1, "directory": "/x"}]))
    await put(api, "global", {"provider": "opencode", "model": "prov/global", "variant": "high"})
    await put(api, "feature", {"provider": "opencode", "model": "prov/local", "variant": "low"})
    linked = await new(provider="opencode", native_id="ses_external1", feature="local")
    assert linked["origin"] == "linked" and (linked["model"], linked["variant"]) == (None, None)  # no default put on it
    r = await api.put(f"/api/v1/agent-sessions/{linked['id']}/model", json={"model": "prov/mine", "variant": None})
    assert r.status_code == 200, r.text
    # new sessions, changed preferences and app defaults leave the linked session's model alone
    assert (await new(provider="opencode", feature="local"))["model"] == "prov/local"
    await put(api, "feature", {"provider": "opencode", "model": "prov/other"})
    await put(api, "global", {"provider": "codex", "model": "gpt-5"})
    s = (await api.get(f"/api/v1/agent-sessions/{linked['id']}")).json()
    assert (s["model"], s["variant"]) == ("prov/mine", None)
    await h.stop()


async def test_server_mode_machine_chat_runs_the_session_picked_for_it(running_app, tmp_path, workspace, fake_env):
    from test_machine_chat import _start

    h = await _start(running_app, tmp_path, workspace)
    api = h.api
    new = creator(api)
    await put(api, "feature", {"provider": "opencode", "model": "prov/machine", "variant": "high"}, feature="machine")
    await put(api, "feature", {"provider": "opencode", "model": "prov/local"}, feature="local")
    # the picker of a machine chat (server mode: this server's CLI drives box over ssh) asks for the machine feature
    s = await new(provider="opencode", feature="machine")
    assert (s["model"], s["variant"]) == ("prov/machine", "high")
    c = (await api.post("/api/v1/machines/box/chats", json={"title": "Drive box"})).json()
    d = (await api.get(f"/api/v1/documents/open?path={c['path']}")).json()
    r = await api.post(f"/api/v1/documents/{d['document_id']}/threads", json={"whole_document": True, "version_sha256": d["sha256"],
                       "question": "uptime?", "session_id": s["id"]})
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "completed", events[-1]
    turn = json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])
    assert turn["model"].split("#")[0] == "prov/machine"
    await h.stop()
