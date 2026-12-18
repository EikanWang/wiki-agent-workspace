"""The agent of one-shot actions (commit message drafts, document previews, answer rewrites): the agent chosen for the
action or configured for its feature runs on a fresh session, and the configuration that ran is kept for the receipt."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.app.models import AgentSession, Job
from conftest import Api

PREFS = "/api/v1/agent-preferences"


def _last_turn(fake_env: Path) -> dict:
    return json.loads((fake_env / "opencode_turns.jsonl").read_text().splitlines()[-1])


def _job(api: Api, job_id: str) -> tuple[Job, AgentSession]:
    ctx = api.c._transport.app.state.ctx
    with ctx.db.read() as s:
        job = s.get(Job, job_id)
        return job, s.get(AgentSession, job.session_id)


async def _feature(api: Api, feature: str, config: dict) -> None:
    r = await api.put(PREFS, json={"feature": feature, "scope": "feature", "config": config})
    assert r.status_code == 200, r.text


async def test_commit_draft_uses_the_feature_preference_and_the_actions_choice(api: Api, workspace: Path, fake_env: Path):
    (workspace / "docs" / "new.md").write_text("# New\n")
    await _feature(api, "commit", {"provider": "opencode", "model": "prov/commit", "variant": "low"})
    r = await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"]})
    assert r.status_code == 202, r.text
    out = r.json()
    assert out["agent_config"]["provider"] == "opencode" and out["agent_config"]["model"] == "prov/commit"
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    assert _last_turn(fake_env)["model"] in ("prov/commit", "prov/commit#low")
    job, sess = _job(api, out["job_id"])
    ctx = json.loads(job.context_json)
    assert ctx["_agent_feature"] == "commit" and ctx["_agent_new"] is True and ctx["_agent_action"] == {}
    assert sess.origin == "commit" and sess.model == "prov/commit" and sess.variant == "low"

    # this draft only: another model and instructions; the preference is unchanged
    action = {"model": "prov/once", "variant": "high", "instructions": "Mention the ticket."}
    r = await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "agent_config": action})
    out = r.json()
    assert out["agent_config"]["model"] == "prov/once" and out["agent_config"]["instructions"] == "Mention the ticket."
    await api.wait_job(out["job_id"])
    assert _last_turn(fake_env)["model"] in ("prov/once", "prov/once#high")
    job, _ = _job(api, out["job_id"])
    assert json.loads(job.context_json)["_agent_action"] == action
    assert (await api.get(PREFS, params={"feature": "commit"})).json()["effective"]["model"] == "prov/commit"

    # a disabled provider is refused, not silently replaced
    r = await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    r = await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "agent_config": {"bogus": "x"}})
    assert r.status_code == 400


async def test_preview_runs_with_the_chosen_agent_and_reports_it(api: Api, fake_env: Path):
    doc = await api.open_doc()
    did = doc["document_id"]
    await _feature(api, "preview", {"provider": "opencode", "model": "prov/preview"})
    r = await api.post(f"/api/v1/documents/{did}/previews", json={
        "instruction": "Change it. [[edit:docs/guide.md:::device code.:::PREVIEWED code.]]", "base_sha256": doc["sha256"],
        "agent_config": {"variant": "high"}})
    assert r.status_code == 201, r.text
    pv = r.json()
    assert pv["agent_config"]["model"] == "prov/preview" and pv["agent_config"]["variant"] == "high"
    assert (await api.wait_job(pv["job_id"]))[-1]["type"] == "completed"
    for _ in range(50):
        p = (await api.get(f"/api/v1/previews/{pv['preview_id']}")).json()
        if p["status"] != "pending":
            break
        await asyncio.sleep(0.1)
    assert p["status"] == "ready", p
    assert p["agent_config"]["provider"] == "opencode" and p["agent_config"]["model"] == "prov/preview"
    assert _last_turn(fake_env)["model"] in ("prov/preview", "prov/preview#high")
    _, sess = _job(api, pv["job_id"])
    assert sess.origin == "preview" and sess.model == "prov/preview" and sess.variant == "high"

    # an agent that cannot run isolated previews is refused before anything is copied or started
    r = await api.post(f"/api/v1/documents/{did}/previews", json={
        "instruction": "x", "base_sha256": doc["sha256"], "agent_config": {"provider": "nope"}})
    assert r.status_code == 400


async def test_answer_rewrite_with_a_chosen_agent_and_a_rerun(api: Api, fake_env: Path):
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": "Why?"})
    out = r.json()
    await api.wait_job(out["job_id"])
    url = f"/api/v1/threads/{out['thread_id']}/messages/{out['agent_message_id']}/form"

    # nothing configured for rewrites: the agent that gave the answer
    st = (await api.post(url, json={"format": "html"})).json()
    first = st["renderings"][0]["job_id"]
    await api.wait_job(first)
    st = (await api.get(url)).json()
    assert st["renderings"][0]["status"] == "completed" and st["renderings"][0]["agent_config"]["provider"] == "opencode"
    job, _ = _job(api, first)
    assert json.loads(job.context_json)["_agent_feature"] == "rendering"

    # a kept rewrite is not redone by a plain switch, only by a rerun (here with another model)
    st = (await api.post(url, json={"format": "html"})).json()
    assert st["renderings"][0]["job_id"] == first
    st = (await api.post(url, json={"format": "html", "rerun": True, "agent_config": {"model": "prov/render", "variant": "low"}})).json()
    again = st["renderings"][0]["job_id"]
    assert again != first
    await api.wait_job(again)
    assert _last_turn(fake_env)["model"] in ("prov/render", "prov/render#low")
    page = (await api.get(url)).json()["renderings"][0]
    assert page["status"] == "completed" and page["agent_config"]["model"] == "prov/render"
    _, sess = _job(api, again)
    assert sess.origin == "render" and sess.model == "prov/render"

    # a rewrite preference wins over the answer's agent
    await _feature(api, "rendering", {"provider": "opencode", "model": "prov/pref"})
    st = (await api.post(url, json={"format": "html", "rerun": True})).json()
    await api.wait_job(st["renderings"][0]["job_id"])
    assert (await api.get(url)).json()["renderings"][0]["agent_config"]["model"] == "prov/pref"


async def test_a_feature_that_clears_the_model_runs_the_providers_default(api: Api, workspace: Path, fake_env: Path):
    (workspace / "docs" / "new.md").write_text("# New\n")
    r = await api.put(PREFS, json={"feature": "commit", "scope": "global", "config": {"provider": "opencode", "model": "prov/global", "variant": "high"}})
    assert r.status_code == 200, r.text
    await _feature(api, "commit", {"model": "", "variant": ""})
    out = (await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"]})).json()
    assert "model" not in out["agent_config"] or out["agent_config"]["model"] is None
    await api.wait_job(out["job_id"])
    assert not _last_turn(fake_env).get("model")
    _, sess = _job(api, out["job_id"])
    assert sess.model is None and sess.variant is None


async def test_the_effective_config_keeps_the_resolvers_extra_fields(api: Api, monkeypatch):
    from backend.app import agent_actions, agent_prefs

    ctx = api.c._transport.app.state.ctx
    extra = {"provider": "opencode", "model": "prov/m", "system_id": "team", "team_provider": "codex", "team_model": "gpt-x", "team_variant": "low"}
    monkeypatch.setattr(agent_prefs, "resolve", lambda *a, **k: dict(extra))
    sess, context = await agent_actions.fresh_session(ctx, "commit", "Commit messages", "commit")
    eff = context["_agent_effective"]
    assert {k: eff[k] for k in ("team_provider", "team_model", "team_variant", "system_id")} == {
        "team_provider": "codex", "team_model": "gpt-x", "team_variant": "low", "system_id": "team"}
    assert eff["model"] == sess.model == "prov/m" and eff["variant"] is None


# ---------------------------------------------------------------------------------------------- teams on previews

EDIT = "Change it. [[edit:docs/guide.md:::device code.:::PREVIEWED code.]]"


async def _team(api: Api, name: str, agents: list[dict], entry: str, **kw) -> dict:
    s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    r = await api.put(f"/api/v1/agent-systems/{s['id']}", json={"name": name, "agents": agents, "edges": [], "entry": entry, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _no_isolation(api: Api, *names: str) -> None:
    import dataclasses

    reg = api.c._transport.app.state.ctx.providers
    for n in names:
        reg._caps[n] = dataclasses.replace(reg._caps[n], preview_isolation="unavailable")


async def _preview_dirs(api: Api) -> list[Path]:
    root = Path(api.c._transport.app.state.ctx.settings.state_dir) / "previews"
    return list(root.glob("preview-*")) if root.exists() else []


async def test_a_team_previews_in_the_isolated_copy_without_the_default_agent(api: Api, workspace: Path):
    doc = await api.open_doc()
    before = (workspace / "docs" / "guide.md").read_bytes()
    team = await _team(api, "Editors", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex"}], "lead")
    await api.get("/api/v1/providers")  # (capabilities known)
    _no_isolation(api, "opencode")  # the default agent cannot isolate; the team's agent (codex) can
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": EDIT, "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 201, r.text
    pv = r.json()
    assert pv["agent_config"]["system_id"] == team["id"]
    assert (await api.wait_job(pv["job_id"]))[-1]["type"] == "completed"
    for _ in range(50):
        p = (await api.get(f"/api/v1/previews/{pv['preview_id']}")).json()
        if p["status"] != "pending":
            break
        await asyncio.sleep(0.1)
    assert p["status"] == "ready", p
    assert "+TorchInductor converts the graph into PREVIEWED code." in p["unified"]
    assert (workspace / "docs" / "guide.md").read_bytes() == before  # the team worked in the copy
    assert p["agent_config"]["system_id"] == team["id"] and p["agent_config"].get("dispatch") == "team"


async def test_a_team_with_a_nested_agent_that_cannot_isolate_is_refused_before_copying(api: Api):
    doc = await api.open_doc()
    inner = await _team(api, "Inner", [{"id": "checker", "name": "Checker", "role": "check", "provider": "antigravity"}], "checker")
    team = await _team(api, "Outer", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex"},
                                      {"id": "inner", "name": "Inner", "role": "the inner team", "type": "module", "system_id": inner["id"]}], "lead")
    await api.get("/api/v1/providers")
    _no_isolation(api, "antigravity")
    ctx = api.c._transport.app.state.ctx
    with ctx.db.read() as s:
        sessions = s.query(AgentSession).count()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": EDIT, "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 409 and r.json()["error"]["code"] == "PREVIEW_UNAVAILABLE", r.text
    assert "inner/checker" in r.json()["error"]["message"]
    assert not await _preview_dirs(api)
    with ctx.db.read() as s:
        assert s.query(AgentSession).count() == sessions  # nothing started
    # once the nested agent's CLI can isolate, the same team is accepted
    import dataclasses

    ctx.providers._caps["antigravity"] = dataclasses.replace(ctx.providers._caps["antigravity"], preview_isolation="copy")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": "x", "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])


# ---------------------------------------------------------------------------------------------- sessions

async def test_a_draft_in_a_chosen_session_keeps_it_and_its_history(api: Api, workspace: Path, fake_env: Path):
    (workspace / "docs" / "new.md").write_text("# New\n")
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": "Hello"})
    await api.wait_job(r.json()["job_id"])
    ctx = api.c._transport.app.state.ctx
    with ctx.db.read() as s:
        sid = s.get(Job, r.json()["job_id"]).session_id
        mine = s.get(AgentSession, sid)
        native, model = mine.native_id, mine.model
    out = (await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "session_id": sid})).json()
    assert out["session_id"] == sid and out["agent_config"]["provider"] == "opencode"
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    with ctx.db.read() as s:
        row = s.get(AgentSession, sid)
        assert row.native_id == native and row.model == model and row.origin != "commit"
    assert native and _last_turn(fake_env)["session"] == native  # resumed in the session's own conversation
    # a model for this draft alone: the session keeps its own
    out = (await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "session_id": sid,
                                                             "agent_config": {"model": "prov/once"}})).json()
    assert out["session_id"] == sid and out["agent_config"]["model"] == "prov/once"
    await api.wait_job(out["job_id"])
    assert _last_turn(fake_env)["model"].startswith("prov/once")
    with ctx.db.read() as s:
        assert s.get(AgentSession, sid).model == model
    r = await api.post("/api/v1/git/draft-message", json={"paths": ["docs/new.md"], "session_id": "nope"})
    assert r.status_code == 404


async def test_a_preview_keeps_the_document_sessions_model_unless_one_is_chosen(api: Api):
    doc = await api.open_doc()
    did = doc["document_id"]
    await api.put("/api/v1/agent-defaults", json={"provider": "opencode", "model": "prov/global", "variant": "high"})
    r = await api.post(f"/api/v1/documents/{did}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": "Hello",
                             "model_choice": {"provider": "opencode", "model": "prov/doc", "variant": "low"}})
    await api.wait_job(r.json()["job_id"])
    ctx = api.c._transport.app.state.ctx
    from backend.app.models import Document

    with ctx.db.write() as s:
        sid = s.get(Job, r.json()["job_id"]).session_id
        s.get(Document, did).default_session_id = sid

    async def preview(**kw) -> AgentSession:
        r = await api.post(f"/api/v1/documents/{did}/previews", json={"instruction": "x", "base_sha256": doc["sha256"], **kw})
        assert r.status_code == 201, r.text
        await api.wait_job(r.json()["job_id"])
        return _job(api, r.json()["job_id"])[1]

    sess = await preview()  # nothing chosen: the document session's model
    assert (sess.model, sess.variant) == ("prov/doc", "low")
    sess = await preview(agent_config={"model": "", "variant": ""})  # cleared for this preview: the provider's default
    assert (sess.model, sess.variant) == (None, None)
    await _feature(api, "preview", {"model": "", "variant": ""})  # cleared by the preference
    sess = await preview()
    assert (sess.model, sess.variant) == (None, None)
    await _feature(api, "preview", {"provider": "opencode", "model": "prov/pref"})
    assert (await preview()).model == "prov/pref"


# ---------------------------------------------------------------------------------------------- rewrites

async def _answer(api: Api) -> str:
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": "Why?"})
    out = r.json()
    await api.wait_job(out["job_id"])
    return f"/api/v1/threads/{out['thread_id']}/messages/{out['agent_message_id']}/form"


async def test_a_refused_rerun_keeps_the_saved_rewrite(api: Api, monkeypatch):
    url = await _answer(api)
    st = (await api.post(url, json={"format": "html"})).json()
    await api.wait_job(st["renderings"][0]["job_id"])
    kept = (await api.get(url)).json()
    await api.post(url, json={"format": "markdown"})  # shown as written
    r = await api.post(url, json={"format": "html", "rerun": True, "agent_config": {"provider": "nope"}})
    assert r.status_code == 400
    after = (await api.get(url)).json()
    assert after["shown"] == "markdown" and after["renderings"][0]["content"] == kept["renderings"][0]["content"]
    assert after["renderings"][0]["status"] == "completed" and after["renderings"][0]["job_id"] == kept["renderings"][0]["job_id"]

    # a start that fails after the check restores it too
    from backend.app import agent_actions

    async def broken(*a, **k):
        raise RuntimeError("cannot start")
    monkeypatch.setattr(agent_actions, "start_session", broken)
    try:
        await api.post(url, json={"format": "html", "rerun": True})
    except RuntimeError:
        pass
    after = (await api.get(url)).json()
    assert after["shown"] == "markdown" and after["renderings"][0]["status"] == "completed"
    assert after["renderings"][0]["job_id"] == kept["renderings"][0]["job_id"]


async def test_reruns_are_explicit_and_wait_for_a_running_rewrite(api: Api, monkeypatch):
    url = await _answer(api)
    r = await api.post(url, json={"format": "markdown", "rerun": True})  # the form it was written in
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOTHING_TO_REWRITE"
    jobs = api.c._transport.app.state.ctx.jobs
    gate, real_run = asyncio.Event(), jobs._run

    async def held(job_id: str) -> None:  # the first rewrite stays queued until released
        await gate.wait()
        await real_run(job_id)
    monkeypatch.setattr(jobs, "_run", held)
    try:
        st = (await api.post(url, json={"format": "html"})).json()
        job = st["renderings"][0]["job_id"]
        monkeypatch.setattr(jobs, "_run", real_run)
        await api.post(url, json={"format": "markdown"})  # the running rewrite is hidden
        r = await api.post(url, json={"format": "html", "rerun": True})
        assert r.status_code == 409 and r.json()["error"]["code"] == "RENDERING_RUNNING"
        assert (await api.get(url)).json()["renderings"][0]["job_id"] == job
    finally:
        gate.set()
    await api.wait_job(job)
    st = (await api.post(url, json={"format": "html", "rerun": True})).json()
    assert st["renderings"][0]["job_id"] != job  # never the kept one


async def test_the_rewrites_agent_follows_the_answers_session_unless_the_preference_chooses(api: Api):
    url = await _answer(api)
    agent_url = url + "/agent"
    own = (await api.get(agent_url)).json()["session_id"]
    assert own  # nothing configured: the answer's session
    await _feature(api, "rendering", {"instructions": "Be brief."})
    assert (await api.get(agent_url)).json()["session_id"] == own  # instructions alone do not choose the agent
    await _feature(api, "rendering", {"provider": ""})  # cleared: the configured default agent
    assert (await api.get(agent_url)).json()["session_id"] is None
    await _feature(api, "rendering", {"provider": "codex"})
    assert (await api.get(agent_url)).json()["session_id"] is None
    st = (await api.post(url, json={"format": "html"})).json()
    await api.wait_job(st["renderings"][0]["job_id"])
    assert (await api.get(url)).json()["renderings"][0]["agent_config"]["provider"] == "codex"
    # a preference for a provider that is no longer available is skipped: back to the answer's session
    from backend.app import agent_prefs

    ctx = api.c._transport.app.state.ctx
    agent_prefs.save_layer(ctx, "rendering", "feature", {"provider": "gone"})
    assert (await api.get(agent_url)).json()["session_id"] == own


def _server_mode(api: Api, *names: str) -> None:
    import dataclasses

    reg = api.c._transport.app.state.ctx.providers
    for n in names:
        reg._caps[n] = dataclasses.replace(reg._caps[n], mode="server")


async def test_an_opencode_server_cannot_preview_in_the_copy_nor_as_a_nested_member(api: Api):
    doc = await api.open_doc()
    await api.get("/api/v1/providers")
    _server_mode(api, "opencode")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={"instruction": EDIT, "base_sha256": doc["sha256"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "PREVIEW_UNAVAILABLE" and "server" in r.json()["error"]["message"]
    inner = await _team(api, "Inner", [{"id": "helper", "name": "Helper", "role": "help", "provider": "opencode"}], "helper")
    team = await _team(api, "Outer", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex"},
                                      {"id": "inner", "name": "Inner", "role": "the inner team", "type": "module", "system_id": inner["id"]}], "lead")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": EDIT, "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 409 and "inner/helper" in r.json()["error"]["message"], r.text
    assert not await _preview_dirs(api)
    # a codex-only team is fine
    solo = await _team(api, "Solo", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex"}], "lead")
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": EDIT, "base_sha256": doc["sha256"], "agent_config": {"system_id": solo["id"]}})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])


async def test_the_checked_team_snapshot_is_kept_for_the_run(api: Api, monkeypatch):
    doc = await api.open_doc()
    team = await _team(api, "Editors", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex", "model": "m-1"}], "lead")
    from backend.app import agent_systems, previews

    ctx = api.c._transport.app.state.ctx
    copied = previews._copy_workspace

    def copy_then_edit(root, dest):  # the team is changed while the workspace is copied
        copied(root, dest)
        sysd = agent_systems.system(ctx, team["id"])
        sysd["agents"][0]["model"] = "m-2"
        agent_systems._save_system(ctx, team["id"], sysd)

    monkeypatch.setattr(previews, "_copy_workspace", copy_then_edit)
    with ctx.db.read() as s:
        before = {r.id for r in s.query(AgentSession).all()}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": "x", "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 201, r.text
    assert agent_systems.system(ctx, team["id"])["agents"][0]["model"] == "m-2"
    await api.wait_job(r.json()["job_id"])
    job, _ = _job(api, r.json()["job_id"])
    assert "_agent_team_spec" not in json.loads(job.context_json)  # (in memory only)
    with ctx.db.read() as s:
        members = [x for x in s.query(AgentSession).all() if x.id not in before and x.origin == agent_systems.ORIGIN]
    assert members and {x.model for x in members} == {"m-1"}  # the checked snapshot ran, not the edited team


async def test_a_team_member_on_the_default_agent_keeps_the_checked_one_when_the_default_changes(api: Api, monkeypatch):
    doc = await api.open_doc()
    team = await _team(api, "Plain", [{"id": "lead", "name": "Lead", "role": "edit"}], "lead")  # no CLI named
    from backend.app import agent_prefs, agent_systems, previews

    ctx = api.c._transport.app.state.ctx
    await api.get("/api/v1/providers")
    _no_isolation(api, "antigravity")
    assert ctx.providers.default_provider() == "opencode"
    copied = previews._copy_workspace

    def copy_then_change(root, dest):  # the default agent changes while the workspace is copied
        copied(root, dest)
        agent_prefs.save_layer(ctx, "preview", "global", {"provider": "antigravity"})

    monkeypatch.setattr(previews, "_copy_workspace", copy_then_change)
    with ctx.db.read() as s:
        before = {r.id for r in s.query(AgentSession).all()}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json={
        "instruction": "x", "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}})
    assert r.status_code == 201, r.text
    assert ctx.providers.default_provider() == "antigravity"
    await api.wait_job(r.json()["job_id"])
    with ctx.db.read() as s:
        members = [x for x in s.query(AgentSession).all() if x.id not in before and x.origin == agent_systems.ORIGIN]
    assert members and {x.provider for x in members} == {"opencode"}  # the checked default, not the new one
    agent_prefs.save_layer(ctx, "preview", "global", {})


async def test_a_preview_whose_checked_team_is_no_longer_valid_fails_closed(api: Api, monkeypatch):
    doc = await api.open_doc()
    team = await _team(api, "Editors", [{"id": "lead", "name": "Lead", "role": "edit", "provider": "codex"}], "lead")
    from backend.app import agent_dispatch, previews

    ctx = api.c._transport.app.state.ctx
    copied = previews._copy_workspace

    def copy_then_expire(root, dest):  # the checked spec expires (or is changed) while the workspace is copied
        copied(root, dest)
        agent_dispatch._ISSUED.clear()

    monkeypatch.setattr(previews, "_copy_workspace", copy_then_expire)
    with ctx.db.read() as s:
        sessions, jobs = s.query(AgentSession).count(), s.query(Job).count()
    body = {"instruction": "x", "base_sha256": doc["sha256"], "agent_config": {"system_id": team["id"]}}
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "TEAM_SPEC_INVALID", r.text
    assert not await _preview_dirs(api)
    with ctx.db.read() as s:
        assert (s.query(AgentSession).count(), s.query(Job).count()) == (sessions, jobs)  # nothing started

    # dropped by the job manager after the caller's check: the job fails, the team is never checked again
    monkeypatch.setattr(agent_dispatch, "spec_ok", lambda spec: True)
    again = []
    real = agent_dispatch.team_spec
    monkeypatch.setattr(agent_dispatch, "team_spec", lambda *a, **k: again.append(1) or real(*a, **k))
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/previews", json=body)
    assert r.status_code == 201, r.text
    events = await api.wait_job(r.json()["job_id"])
    assert events[-1]["type"] == "failed" and "TEAM_SPEC_INVALID" in json.dumps(events[-1]), events[-1]
    assert len(again) == 1  # (only the preview's own check)


async def test_the_preview_picker_starts_from_the_document_session_when_the_preview_would(api: Api):
    doc = await api.open_doc()
    did = doc["document_id"]
    r = await api.post(f"/api/v1/documents/{did}/threads", json={
        "whole_document": True, "version_sha256": doc["sha256"], "question": "Hello",
        "model_choice": {"provider": "opencode", "model": "prov/doc", "variant": "low"}})
    await api.wait_job(r.json()["job_id"])
    ctx = api.c._transport.app.state.ctx
    from backend.app.models import Document

    with ctx.db.write() as s:
        sid = s.get(Job, r.json()["job_id"]).session_id
        s.get(Document, did).default_session_id = sid
    url = f"/api/v1/documents/{did}/previews/agent"
    assert (await api.get(url)).json()["session_id"] == sid  # same agent as the preferences give: its model is kept
    await _feature(api, "preview", {"instructions": "Be careful."})
    assert (await api.get(url)).json()["session_id"] == sid  # instructions alone do not choose the model
    await _feature(api, "preview", {"provider": "opencode", "model": "prov/pref"})
    assert (await api.get(url)).json()["session_id"] is None  # the preference's model
    await _feature(api, "preview", {"provider": "codex"})
    assert (await api.get(url)).json()["session_id"] is None  # another agent
    r = await api.post(f"/api/v1/documents/{did}/previews", json={"instruction": "x", "base_sha256": doc["sha256"]})
    assert r.status_code == 201 and r.json()["agent_config"]["provider"] == "codex", r.text
    await api.wait_job(r.json()["job_id"])


async def test_retrying_a_failed_rewrite_keeps_its_one_shot_agent_unless_replaced(api: Api):
    from backend.app.models import MessageRendering

    url = await _answer(api)
    ctx = api.c._transport.app.state.ctx
    st = (await api.post(url, json={"format": "html", "agent_config": {"provider": "codex", "model": "gpt-once"}})).json()
    job_id = st["renderings"][0]["job_id"]
    await api.wait_job(job_id)
    with ctx.db.write() as s:  # the rewrite failed (e.g. its agent erred)
        j = s.get(Job, job_id)
        j.status, j.error_code, j.error_message = "failed", "AGENT_ERROR", "boom"
        s.query(MessageRendering).filter_by(job_id=j.id).update({"status": "failed", "content": ""})
    assert (await api.get(url)).json()["renderings"][0]["status"] == "failed"
    # after a reload the page no longer has the choice: Retry sends none, and the rewrite keeps the one it had
    st = (await api.post(url, json={"format": "html"})).json()
    again = st["renderings"][0]["job_id"]
    assert again != job_id
    await api.wait_job(again)
    cfg = (await api.get(url)).json()["renderings"][0]["agent_config"]
    assert (cfg["provider"], cfg["model"]) == ("codex", "gpt-once")
    with ctx.db.read() as s:
        assert json.loads(s.get(Job, again).context_json)["_agent_action"] == {"provider": "codex", "model": "gpt-once"}
    # failed again, then retried with an explicit choice: that one replaces it
    with ctx.db.write() as s:
        j = s.get(Job, again)
        j.status, j.error_code, j.error_message = "failed", "AGENT_ERROR", "boom"
        s.query(MessageRendering).filter_by(job_id=j.id).update({"status": "failed", "content": ""})
    st = (await api.post(url, json={"format": "html", "agent_config": {}})).json()
    await api.wait_job(st["renderings"][0]["job_id"])
    cfg = (await api.get(url)).json()["renderings"][0]["agent_config"]
    assert cfg["provider"] != "codex" or cfg.get("model") != "gpt-once"
