"""Agent preferences: layered, persistent agent / model / team / instructions per feature, project and session."""

from __future__ import annotations

URL = "/api/v1/agent-preferences"


async def put(api, scope: str, config: dict, feature: str = "review", **kw):
    return await api.put(URL, json={"feature": feature, "scope": scope, "config": config, **kw})


async def test_layers_resolve_and_persist(running_app):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    d = (await api.get(URL, params={"feature": "review"})).json()
    ws = d["project"]
    assert ws and d["feature"] == "review" and d["layers"] == {"global": {}, "feature": {}, "project": {}, "session": {}}
    assert d["effective"] == {"provider": "opencode"} and d["sources"] == {"provider": "configured"}
    feats = {f["id"]: f["systems"] for f in d["features"]}
    assert len(feats) == 15 and feats["review"] and not feats["development"] and not feats["studio"]

    # global: provider / model / variant are the app's default agent (/agent-defaults), kept in sync both ways
    r = await put(api, "global", {"provider": "codex", "model": "gpt-5", "variant": "high", "instructions": "Be brief."})
    assert r.status_code == 200, r.text
    assert r.json()["layers"]["global"] == {"provider": "codex", "model": "gpt-5", "variant": "high", "instructions": "Be brief."}
    assert (await api.get("/api/v1/agent-defaults")).json()["model"] == "gpt-5"
    await api.put("/api/v1/agent-defaults", json={"provider": "codex", "model": "gpt-5-mini"})
    d = (await api.get(URL, params={"feature": "review"})).json()
    assert d["effective"] == {"provider": "codex", "model": "gpt-5-mini", "instructions": "Be brief."}

    # feature → project → session, each overriding the weaker; "" clears
    r = await put(api, "feature", {"instructions": "Review carefully."})
    assert r.json()["effective"]["instructions"] == "Review carefully." and r.json()["sources"]["instructions"] == "feature"
    r = await put(api, "project", {"provider": "opencode", "model": "prov/m1"})
    e = r.json()
    assert e["layers"]["project"] == {"provider": "opencode", "model": "prov/m1"}
    assert e["effective"] == {"provider": "opencode", "model": "prov/m1", "instructions": "Review carefully."}
    assert e["sources"] == {"provider": "project", "model": "project", "instructions": "feature"}
    r = await put(api, "session", {"instructions": ""}, session_id="s-1")
    assert r.status_code == 200 and "instructions" not in r.json()["effective"] and r.json()["layers"]["session"] == {"instructions": ""}
    # another feature and another project are untouched
    assert (await api.get(URL, params={"feature": "diff"})).json()["effective"]["model"] == "gpt-5-mini"
    other = (await api.get(URL, params={"feature": "review", "project": "acme/repo"})).json()
    assert other["project"] == "acme/repo" and other["layers"]["project"] == {} and other["effective"]["provider"] == "codex"

    # the Python API, for callers
    assert agent_prefs.resolve(h.ctx, "review", project=ws) == {"provider": "opencode", "model": "prov/m1", "instructions": "Review carefully."}
    assert agent_prefs.resolve(h.ctx, "review", project=ws, session_id="s-1") == {"provider": "opencode", "model": "prov/m1"}
    act = agent_prefs.AgentConfig(provider="codex")
    assert agent_prefs.resolve(h.ctx, "review", project=ws, action=act) == {"provider": "codex", "instructions": "Review carefully."}
    assert agent_prefs.resolve(h.ctx, "review", project=ws, action={"model": "prov/m2", "variant": None})["model"] == "prov/m2"
    assert agent_prefs.config_dict(agent_prefs.AgentConfig(model="", provider=None)) == {"model": ""}
    assert agent_prefs.config_dict({"model": None, "variant": "x", "bogus": "y"}) == {"variant": "x"}

    # {} resets a layer; everything survives a restart
    r = await put(api, "session", {}, session_id="s-1")
    assert r.json()["layers"]["session"] == {}
    await h.stop()
    h2 = await running_app()
    d = (await h2.api.get(URL, params={"feature": "review", "project": ws})).json()
    assert d["layers"]["feature"] == {"instructions": "Review carefully."} and d["effective"]["model"] == "prov/m1"
    assert d["layers"]["global"]["provider"] == "codex"
    r = await put(h2.api, "global", {})
    assert r.json()["layers"]["global"] == {} and (await h2.api.get("/api/v1/agent-defaults")).json()["provider"] is None


async def test_validation_and_no_model_leak(running_app):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    for body, code in (({"provider": "nope"}, "PROVIDER_UNAVAILABLE"), ({"model": "m"}, "MODEL_NEEDS_PROVIDER"),
                       ({"provider": "codex", "model": "-x"}, "INVALID_MODEL"), ({"system_id": "missing"}, "AGENT_SYSTEM_NOT_FOUND")):
        r = await put(api, "feature", body)
        assert r.status_code == 400 and r.json()["error"]["code"] == code, (body, r.text)
    assert (await put(api, "feature", {}, feature="bogus")).json()["error"]["code"] == "INVALID_FEATURE"
    assert (await put(api, "feature", {}, feature="*")).json()["error"]["code"] == "INVALID_PREFERENCE_SCOPE"
    assert (await put(api, "session", {})).json()["error"]["code"] == "INVALID_PREFERENCE_SCOPE"
    assert (await api.put(URL, json={"feature": "review", "scope": "feature", "config": {"extra": "x"}})).status_code == 400

    # a model of one provider never reaches another: a stronger layer naming another provider drops it
    await put(api, "global", {"provider": "codex", "model": "gpt-5", "variant": "high"})
    r = (await put(api, "feature", {"provider": "opencode"})).json()
    assert r["effective"] == {"provider": "opencode"}
    # clearing the provider goes back to the configuration's default, without the model chosen for another one
    r = (await put(api, "feature", {"provider": ""})).json()
    assert r["effective"] == {"provider": "opencode"} and r["sources"]["provider"] == "configured"
    # the same provider keeps the weaker model
    r = (await put(api, "feature", {"provider": "codex", "variant": "low"})).json()
    assert r["effective"] == {"provider": "codex", "model": "gpt-5", "variant": "low"}
    assert agent_prefs.resolve(h.ctx, "review", action={"provider": "opencode"}) == {"provider": "opencode"}

    # teams: only on features that can run one; a global team is skipped elsewhere, a deleted one everywhere
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    r = await put(api, "feature", {"system_id": s["id"]}, feature="development")
    assert r.json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE"
    r = await put(api, "global", {"system_id": s["id"]})
    assert r.status_code == 200 and r.json()["effective"]["system_id"] == s["id"]
    assert "system_id" not in agent_prefs.resolve(h.ctx, "development")
    assert agent_prefs.resolve(h.ctx, "discussion")["system_id"] == s["id"]
    try:
        agent_prefs.resolve(h.ctx, "development", action={"system_id": s["id"]})
        raise AssertionError("expected an error")
    except agent_prefs.ApiError as exc:
        assert exc.code == "AGENT_SYSTEM_NOT_HERE"
    await api.delete(f"/api/v1/agent-systems/{s['id']}")
    assert "system_id" not in agent_prefs.resolve(h.ctx, "discussion")


async def test_existing_session_model_wins_over_defaults(running_app):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    sid = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "model": "prov/old"})).json()["id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "prov/old"})
    reset = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode"})).json()["id"]
    await put(api, "global", {"provider": "codex", "model": "gpt-5"})
    await put(api, "feature", {"provider": "codex", "model": "gpt-5.1", "instructions": "x"})
    assert agent_prefs.resolve(h.ctx, "review", session_id=sid) == {"provider": "opencode", "model": "prov/old", "instructions": "x"}
    # a session on its provider's default model stays there (no default model is put back)
    d = (await api.get(URL, params={"feature": "review", "session_id": reset})).json()
    assert d["effective"] == {"provider": "opencode", "instructions": "x"} and d["sources"]["provider"] == "agent_session"
    # the session layer and the action's choice do change it
    await put(api, "session", {"provider": "opencode", "model": "prov/new"}, session_id=sid)
    assert agent_prefs.resolve(h.ctx, "review", session_id=sid)["model"] == "prov/new"
    assert agent_prefs.resolve(h.ctx, "review", session_id=sid, action={"provider": "codex"}) == {"provider": "codex", "instructions": "x"}


async def test_studio_workflows_must_exist_and_fit(running_app, monkeypatch):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    # a made-up workflow id is refused (no such store / definition), in a preference and in an action
    for sid in ("studio:w:d", "studio:nostore", "studio:"):
        r = await put(api, "feature", {"system_id": sid}, feature="chat")
        assert r.status_code == 400 and r.json()["error"]["code"] == "AGENT_SYSTEM_NOT_FOUND", (sid, r.text)
    assert (await put(api, "global", {"system_id": "studio:w:d"})).json()["error"]["code"] == "AGENT_SYSTEM_NOT_FOUND"
    try:
        agent_prefs.resolve(h.ctx, "chat", action={"system_id": "studio:w:d"})
        raise AssertionError("expected an error")
    except agent_prefs.ApiError as exc:
        assert exc.code == "AGENT_SYSTEM_NOT_FOUND"

    live = {"studio:main:wf1"}
    monkeypatch.setattr(agent_prefs, "studio_exists", lambda ctx, sid: sid in live)
    assert (await put(api, "feature", {"system_id": "studio:main:wf1"}, feature="review")).json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE"
    r = await put(api, "feature", {"system_id": "studio:main:wf1"}, feature="chat")
    assert r.status_code == 200 and r.json()["effective"]["system_id"] == "studio:main:wf1"
    assert (await put(api, "global", {"system_id": "studio:main:wf1"})).status_code == 200
    assert "system_id" not in agent_prefs.resolve(h.ctx, "local")  # a global Studio workflow: discussions and chats only
    assert agent_prefs.resolve(h.ctx, "discussion")["system_id"] == "studio:main:wf1"
    # a workflow that went away is skipped, not run
    live.clear()
    d = (await api.get(URL, params={"feature": "chat"})).json()
    assert d["layers"]["feature"] == {"system_id": "studio:main:wf1"} and "system_id" not in d["effective"]


async def test_team_overrides_only_from_the_teams_layer_up(running_app):
    from backend.app import agent_dispatch, agent_prefs, agent_systems

    h = await running_app()
    api = h.api
    # a team whose agents run different agent CLIs and models
    s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    body = {"name": "Mixed", "entry": "lead", "edges": [{"source": "lead", "target": "coder", "kind": "delegate"}],
            "agents": [{"id": "lead", "name": "Lead", "provider": "codex", "model": "gpt-5", "variant": "high"},
                       {"id": "coder", "name": "Coder", "provider": "opencode", "model": "prov/coder"},
                       {"id": "plain", "name": "Plain"}]}
    assert (await api.put(f"/api/v1/agent-systems/{s['id']}", json=body)).status_code == 200
    sid = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode", "model": "prov/old"})).json()["id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "prov/old", "variant": "max"})

    def agents(cfg):
        tree = agent_dispatch.team_spec(h.ctx, cfg)["tree"]
        return {a["id"]: (a.get("provider"), a.get("model"), a.get("variant")) for _, a in agent_systems.walk(tree)}

    # the app's default agent and an existing session's own model never reach the team's agents as overrides
    await put(api, "global", {"provider": "codex", "model": "gpt-5-mini", "variant": "low", "system_id": s["id"]})
    # (a member naming no agent CLI and no model runs the app's default agent with its default model and level: the
    # run's snapshot freezes them, so a default changed before the run starts does not reach it)
    assert h.ctx.providers.default_provider() == "codex"
    own = {"lead": ("codex", "gpt-5", "high"), "coder": ("opencode", "prov/coder", None), "plain": ("codex", "gpt-5-mini", "low")}
    eff = agent_prefs.resolve(h.ctx, "review", session_id=sid)
    assert eff["system_id"] == s["id"] and eff["provider"] == "opencode" and eff["model"] == "prov/old"  # regular fields kept
    assert not any(k.startswith("team_") for k in eff) and agents(eff) == own
    # a layer above the team's names an agent: that one is for every agent of the team
    r = (await put(api, "feature", {"provider": "opencode", "model": "prov/fast"})).json()
    assert r["effective"]["team_provider"] == "opencode" and r["effective"]["team_model"] == "prov/fast"
    # (a new model clears the reasoning level for the team's agents: "", not their own level kept with it)
    assert r["sources"]["team_provider"] == "feature" and r["effective"]["team_variant"] == ""
    assert set(agents(agent_prefs.resolve(h.ctx, "review", session_id=sid)).values()) == {("opencode", "prov/fast", None)}
    # a cleared team takes its overrides with it
    r = (await put(api, "project", {"system_id": ""})).json()
    assert "system_id" not in r["effective"] and not any(k.startswith("team_") for k in r["effective"])
    # the team chosen again above that layer (it is the team's layer now): its agents keep their own choices
    await put(api, "project", {"system_id": s["id"], "instructions": "x"})
    await put(api, "feature", {"provider": "opencode", "model": "prov/fast"})  # below the team's layer
    eff = agent_prefs.resolve(h.ctx, "review")
    assert eff["model"] == "prov/fast" and not any(k.startswith("team_") for k in eff) and agents(eff) == own
    # the session layer and the action are above it
    await put(api, "session", {"provider": "codex", "variant": "high"}, session_id=sid)
    eff = agent_prefs.resolve(h.ctx, "review", session_id=sid)
    assert (eff["team_provider"], eff.get("team_model"), eff["team_variant"]) == ("codex", None, "high")
    assert agents(eff) == {"lead": ("codex", "gpt-5", "high"), "coder": ("codex", None, "high"), "plain": ("codex", None, "high")}
    eff = agent_prefs.resolve(h.ctx, "review", session_id=sid, action={"model": "gpt-5.1"})  # bound to the session layer's codex
    assert (eff["team_provider"], eff["team_model"], eff["team_variant"]) == ("codex", "gpt-5.1", "")
    # a model without the agent CLI it is for (an action's) never goes to a team of several CLIs
    eff = agent_prefs.resolve(h.ctx, "review", action={"model": "prov/act"})
    assert eff["model"] == "prov/act" and not any(k.startswith("team_") for k in eff) and agents(eff) == own
    # the same provider with another model: the weaker reasoning level is not kept for it
    await put(api, "project", {"system_id": s["id"], "provider": "codex", "model": "gpt-5", "variant": "high"})
    eff = agent_prefs.resolve(h.ctx, "review", action={"provider": "codex", "model": "gpt-5-mini"})
    assert (eff["provider"], eff["model"], eff.get("variant")) == ("codex", "gpt-5-mini", None)
    assert (eff["team_provider"], eff["team_model"], eff["team_variant"]) == ("codex", "gpt-5-mini", "")
    d = (await api.get(URL, params={"feature": "review"})).json()
    assert d["effective"]["team_variant"] == "high" and d["sources"]["team_variant"] == "project"


async def test_team_model_never_crosses_agent_clis(running_app):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    oc = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode"})).json()["id"]
    await api.put(f"/api/v1/agent-sessions/{oc}/model", json={"model": "prov/old"})
    await put(api, "global", {"system_id": s["id"]})
    await put(api, "feature", {"provider": "codex", "model": "gpt-5", "variant": "high"})  # the team's agents: Codex
    # an existing OpenCode session and a model-only action: that model id is OpenCode's, never the Codex team's
    eff = agent_prefs.resolve(h.ctx, "review", session_id=oc, action={"model": "prov/new"})
    assert (eff["provider"], eff["model"]) == ("opencode", "prov/new")
    assert (eff["team_provider"], eff["team_model"], eff["team_variant"]) == ("codex", "gpt-5", "high")
    # … the same for a reasoning level alone
    eff = agent_prefs.resolve(h.ctx, "review", session_id=oc, action={"variant": "max"})
    assert eff["variant"] == "max" and eff["team_variant"] == "high"
    # without the OpenCode session the ordinary provider is the team's: the action's model is for both
    eff = agent_prefs.resolve(h.ctx, "review", action={"model": "gpt-5.1"})
    assert (eff["provider"], eff["model"], eff.get("variant")) == ("codex", "gpt-5.1", None)
    assert (eff["team_provider"], eff["team_model"], eff["team_variant"]) == ("codex", "gpt-5.1", "")


async def test_a_cleared_provider_carries_no_model(running_app):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    await put(api, "feature", {"provider": "codex", "model": "gpt-5", "variant": "high", "system_id": s["id"]})
    for action in ({"provider": "", "model": "m"}, {"provider": "", "variant": "low"}):
        try:
            agent_prefs.resolve(h.ctx, "review", action=action)
            raise AssertionError(f"expected an error for {action}")
        except agent_prefs.ApiError as exc:
            assert exc.code == "MODEL_NEEDS_PROVIDER"
        r = await put(api, "project", action)
        assert r.status_code == 400 and r.json()["error"]["code"] == "MODEL_NEEDS_PROVIDER"
    # clearing the provider (with empty model / level) clears the team's overrides: no orphaned model or level
    eff = agent_prefs.resolve(h.ctx, "review", action={"provider": "", "model": "", "variant": ""})
    assert eff["system_id"] == s["id"] and eff["provider"] == "opencode" and "model" not in eff
    assert not any(k.startswith("team_") for k in eff)
    eff = agent_prefs.resolve(h.ctx, "review", action={"provider": ""})
    assert not any(k.startswith("team_") for k in eff) and "variant" not in eff
    # a stored layer from before (a cleared provider with a model) is read without its model
    from backend.app.kv import kv_put

    kv_put(h.ctx, f"agent_prefs:project:{agent_prefs.project_id(h.ctx) or 'p'}", {"review": {"provider": "", "model": "m", "variant": "v"}})
    eff = agent_prefs.resolve(h.ctx, "review", project=agent_prefs.project_id(h.ctx) or "p")
    assert "model" not in eff and "variant" not in eff and not any(k.startswith("team_") for k in eff)


async def test_studio_workflow_from_a_real_catalog(running_app):
    from backend.app import agent_prefs
    from backend.app.studio import store
    from studio_support import Studio
    from test_force_catalog import text_graph

    h = await running_app()
    api = h.api
    path = store.store_path("prefs", h.ctx.settings.state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    st = Studio(path)
    try:
        st.new_project("Ask")
        wf = st.component("workflow", "Ask", text_graph("question"))
        sid = f"studio:prefs:{wf['definition']}"
        assert agent_prefs.studio_exists(h.ctx, sid)
        assert not agent_prefs.studio_exists(h.ctx, "studio:prefs:nope") and not agent_prefs.studio_exists(h.ctx, "studio:other:" + wf["definition"])
        other = st.component("workflow", "Worker", text_graph("task"))  # not a discussion answerer (no question port)
        assert (await put(api, "feature", {"system_id": f"studio:prefs:{other['definition']}"}, feature="chat")).json()["error"]["code"] == "AGENT_SYSTEM_NOT_FOUND"
        r = await put(api, "feature", {"system_id": sid}, feature="discussion")
        assert r.status_code == 200 and r.json()["effective"]["system_id"] == sid
        assert (await put(api, "feature", {"system_id": sid}, feature="review")).json()["error"]["code"] == "AGENT_SYSTEM_NOT_HERE"
        assert agent_prefs.resolve(h.ctx, "chat", action={"system_id": sid})["system_id"] == sid
    finally:
        st.close()
    path.unlink()  # the store went away: the saved workflow is skipped
    d = (await api.get(URL, params={"feature": "discussion"})).json()
    assert d["layers"]["feature"] == {"system_id": sid} and "system_id" not in d["effective"]


async def test_team_clears_are_kept_for_the_teams_agents(running_app):
    from backend.app import agent_dispatch, agent_prefs

    h = await running_app()
    api = h.api
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    await put(api, "global", {"system_id": s["id"]})
    # through the API: the layer above the team chooses Codex with its default model and level
    r = (await put(api, "feature", {"provider": "codex", "model": "", "variant": ""})).json()
    e = r["effective"]
    assert (e["team_provider"], e["team_model"], e["team_variant"]) == ("codex", "", "")
    assert r["sources"]["team_model"] == r["sources"]["team_variant"] == "feature"
    assert "model" not in e and "variant" not in e  # the ordinary configuration has non-empty values only
    # a key left out is not cleared: the agents keep their own
    e = (await put(api, "feature", {"provider": "codex"})).json()["effective"]
    assert e["team_provider"] == "codex" and "team_model" not in e and "team_variant" not in e
    # an action clears over a chosen model (and a new model clears the level); the job keeps the clears
    await put(api, "feature", {"provider": "codex", "model": "gpt-5", "variant": "high"})
    eff = agent_prefs.resolve(h.ctx, "review", action={"provider": "codex", "model": ""})
    assert (eff["team_model"], eff["team_variant"]) == ("", "") and "model" not in eff
    eff = agent_prefs.resolve(h.ctx, "review", action={"variant": ""})
    assert (eff["team_model"], eff["team_variant"]) == ("gpt-5", "") and eff["model"] == "gpt-5" and "variant" not in eff
    eff = agent_prefs.resolve(h.ctx, "review", action=agent_prefs.AgentConfig(model="gpt-5.1"))
    assert (eff["team_model"], eff["team_variant"]) == ("gpt-5.1", "")
    assert agent_dispatch.clean(eff)["team_variant"] == ""
    # without a team provider a clear means nothing: no empty team keys
    await put(api, "feature", {})
    eff = agent_prefs.resolve(h.ctx, "review", action={"model": "", "variant": ""})
    assert not any(k.startswith("team_") for k in eff)
    assert all(v for k, v in eff.items())


async def test_the_sessions_own_agent_is_shown_under_its_saved_overrides(running_app):
    h = await running_app()
    api = h.api
    sid = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode"})).json()["id"]
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "prov/own", "variant": "max"})
    reset = (await api.post("/api/v1/agent-sessions", json={"provider": "codex"})).json()["id"]
    d = (await api.get(URL, params={"feature": "review"})).json()
    assert d["agent_session"] is None  # no session asked
    assert (await api.get(URL, params={"feature": "review", "session_id": "not-a-session"})).json()["agent_session"] is None
    # a session on its provider's default model and level: the clears are shown
    d = (await api.get(URL, params={"feature": "review", "session_id": reset})).json()
    assert d["agent_session"] == {"provider": "codex", "model": "", "variant": ""}
    # a saved session layer changes the effective agent, never what is shown as the session's own
    r = (await put(api, "session", {"provider": "codex", "model": "gpt-5"}, session_id=sid)).json()
    assert r["agent_session"] == {"provider": "opencode", "model": "prov/own", "variant": "max"}
    assert r["layers"]["session"] == {"provider": "codex", "model": "gpt-5"}
    assert (r["effective"]["provider"], r["effective"]["model"]) == ("codex", "gpt-5") and "variant" not in r["effective"]
    assert r["sources"]["provider"] == "session"
    d = (await api.get(URL, params={"feature": "review", "session_id": sid})).json()
    assert d["agent_session"] == r["agent_session"] and d["effective"] == r["effective"]
    # reset: the session's own agent is effective again
    r = (await put(api, "session", {}, session_id=sid)).json()
    assert r["agent_session"] == {"provider": "opencode", "model": "prov/own", "variant": "max"}
    assert (r["effective"]["model"], r["effective"]["variant"]) == ("prov/own", "max")
    assert r["sources"]["model"] == "agent_session"


async def test_a_studio_workflow_gets_no_member_overrides(running_app, monkeypatch):
    from backend.app import agent_prefs

    h = await running_app()
    api = h.api
    monkeypatch.setattr(agent_prefs, "studio_exists", lambda ctx, sid: sid == "studio:main:wf1")
    # pinned at the feature layer with the agent chosen above it, in the same layer and in an action
    await put(api, "feature", {"system_id": "studio:main:wf1", "provider": "codex", "model": "gpt-5", "variant": ""}, feature="chat")
    await put(api, "project", {"provider": "codex", "model": "", "variant": "high"}, feature="chat")
    sid = (await api.post("/api/v1/agent-sessions", json={"provider": "opencode"})).json()["id"]
    await put(api, "session", {"provider": "opencode", "model": "prov/x"}, feature="chat", session_id=sid)
    d = (await api.get(URL, params={"feature": "chat", "session_id": sid})).json()
    for eff in (d["effective"], agent_prefs.resolve(h.ctx, "chat", session_id=sid, action={"provider": "codex", "model": ""}),
                agent_prefs.resolve(h.ctx, "chat", action={"system_id": "studio:main:wf1", "provider": "codex", "model": "m"})):
        assert eff["system_id"] == "studio:main:wf1" and not any(k.startswith("team_") for k in eff), eff
    assert not any(k.startswith("team_") for k in d["sources"])
    # a team chosen above it does get them (the overrides are a team's, not the workflow's)
    s = (await api.post("/api/v1/agent-systems", json={"template": "supervisor"})).json()
    eff = agent_prefs.resolve(h.ctx, "chat", action={"system_id": s["id"], "provider": "codex", "model": "m"})
    assert (eff["team_provider"], eff["team_model"]) == ("codex", "m")
