"""Agent preferences applied to the jobs the app runs (agent_dispatch): one turn's agent / model / instructions, the
snapshot kept on the job, failures that never fall back, and jobs done by a team (its runs, resumed runs' models)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.app.errors import bad_request


def turns(state: Path) -> list[dict]:
    f = state / "opencode_turns.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def events_of(h, job_id: str) -> list[dict]:
    from backend.app.models import JobEvent

    with h.ctx.db.read() as s:
        return [{"type": r.type, **json.loads(r.payload_json)} for r in s.query(JobEvent).filter_by(job_id=job_id).order_by(JobEvent.seq)]


def session_row(h, sid: str):
    from backend.app.models import AgentSession

    with h.ctx.db.read() as s:
        r = s.get(AgentSession, sid)
        return {"provider": r.provider, "model": r.model, "variant": r.variant, "native_id": r.native_id, "status": r.status}


async def new_session(api, **body) -> str:
    r = await api.post("/api/v1/agent-sessions", json={"provider": "opencode", **body})
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


async def wait_run(api, rid: str, timeout: float = 60) -> dict:
    for _ in range(int(timeout * 10)):
        r = (await api.get(f"/api/v1/agent-runs/{rid}")).json()
        if r["status"] in ("completed", "failed", "cancelled", "interrupted"):
            return r
        await asyncio.sleep(0.1)
    raise AssertionError(f"run {rid} still {r['status']}")


async def design(api, agents: list[dict], edges: list[dict] | None = None) -> str:
    s = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()
    r = await api.put(f"/api/v1/agent-systems/{s['id']}", json={"name": "Team", "agents": agents, "edges": edges or [],
                                                                 "entry": agents[0]["id"]})
    assert r.status_code == 200, r.text
    return s["id"]


async def test_one_turn_choice_runs_without_changing_the_session(running_app, fake_env):
    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    sid = await new_session(api, model="prov/old")
    await api.put(f"/api/v1/agent-sessions/{sid}/model", json={"model": "prov/old", "variant": "high"})
    cfg = {"provider": "opencode", "model": "prov/new", "variant": "low", "instructions": "Be brief."}
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="hello", context={"_agent_effective": cfg},
                            agent_message_id=None, kind="test")
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed", ev[-1]
    t = turns(fake_env)[-1]
    assert t["model"] in ("prov/new", "prov/new#low") and t["prompt"].count("Be brief.") == 1
    running = next(e for e in ev if e["type"] == "running")["payload"]
    assert (running["model"], running["variant"]) == ("prov/new", "low")
    job = (await api.get(f"/api/v1/jobs/{jid}")).json()
    assert job["agent_config"] == {**cfg, "source": "effective"}
    with h.ctx.db.read() as s:
        from backend.app.models import Job

        assert s.get(Job, jid).prompt == "hello"  # (the instructions are given to the turn, not stored in its prompt)
    row = session_row(h, sid)
    assert (row["provider"], row["model"], row["variant"]) == ("opencode", "prov/old", "high") and row["native_id"]
    native = row["native_id"]
    # another agent CLI for one turn: a new conversation of that CLI, never bound to the session
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="hi codex", context={"_agent_effective": {"provider": "codex", "model": "gpt-x"}},
                            agent_message_id=None, kind="test")
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed", ev[-1]
    assert (fake_env / "codex_last_model").read_text() == "gpt-x"
    assert any(e["type"] == "notice" and "new conversation" in e["payload"]["message"] for e in ev)
    assert next(e for e in ev if e["type"] == "running")["payload"]["native_session_id"] is None
    assert session_row(h, sid) == row
    # the session's next own turn resumes its own conversation with its own model
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="again", context={}, agent_message_id=None, kind="test")
    assert (await api.wait_job(jid))[-1]["type"] == "completed"
    t = turns(fake_env)[-1]
    assert t["session"] == native and t["model"] in ("prov/old", "prov/old#high")
    assert (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"] is None


async def test_feature_tags_are_resolved_once_with_the_right_session(running_app, fake_env, monkeypatch):
    from backend.app import agent_prefs

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    calls = []

    def resolve(ctx, feature, *, project=None, session_id=None, action=None):
        calls.append({"feature": feature, "project": project, "session_id": session_id, "action": action})
        return {"provider": "opencode", "model": "prov/r", "instructions": "Mind the style guide."}

    monkeypatch.setattr(agent_prefs, "resolve", resolve)
    sid = await new_session(api)
    ctx0 = {"_agent_feature": "analysis", "_agent_action": {"variant": "low"}}
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", context=ctx0, agent_message_id=None, kind="test")
    ws = h.ctx.workspace_id
    assert calls == [{"feature": "analysis", "project": ws, "session_id": sid, "action": {"variant": "low"}}]
    assert (await api.wait_job(jid))[-1]["type"] == "completed"
    assert turns(fake_env)[-1]["prompt"].count("Mind the style guide.") == 1
    cfg = (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]
    assert cfg == {"provider": "opencode", "model": "prov/r", "instructions": "Mind the style guide.", "feature": "analysis",
                   "source": "resolved", "project": ws}
    # a fresh session: resolved without the session; another project
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="test",
                            context={"_agent_feature": "analysis", "_agent_new": True, "_agent_project": "other"})
    assert calls[-1] == {"feature": "analysis", "project": "other", "session_id": None, "action": None}
    await api.wait_job(jid)
    # a retry copying the job's context keeps its configuration (nothing resolved again)
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        old = {k: v for k, v in json.loads(s.get(Job, jid).context_json).items() if not k.startswith("_agent")}
    n = len(calls)
    jid2 = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", context=old, agent_message_id=None, kind="test")
    assert len(calls) == n
    assert (await api.get(f"/api/v1/jobs/{jid2}")).json()["agent_config"]["project"] == "other"
    await api.wait_job(jid2)
    # pre-resolved by the caller: wins, nothing resolved
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="test",
                            context={"_agent_feature": "analysis", "_agent_effective": {"model": "prov/x"}})
    assert len(calls) == n
    assert (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"] == {"model": "prov/x", "source": "effective", "feature": "analysis"}
    await api.wait_job(jid)
    assert turns(fake_env)[-1]["model"] == "prov/x"


async def test_preferences_that_cannot_apply_fail_the_job_and_its_callback_still_runs(running_app, fake_env, monkeypatch):
    from backend.app import agent_prefs

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs

    def resolve(ctx, feature, **kw):
        raise bad_request("unknown or disabled provider 'nope'", "PROVIDER_UNAVAILABLE")

    monkeypatch.setattr(agent_prefs, "resolve", resolve)
    sid = await new_session(api)
    done: list[str] = []

    async def cb(job_id):
        done.append(job_id)

    before = len(turns(fake_env))
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", context={"_agent_feature": "analysis"},
                            agent_message_id=None, kind="test", on_complete=cb)
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "failed" and ev[-1]["payload"]["code"] == "PROVIDER_UNAVAILABLE"
    assert done == [jid] and len(turns(fake_env)) == before
    job = (await api.get(f"/api/v1/jobs/{jid}")).json()
    assert job["status"] == "failed" and job["agent_config"] is None
    # an external job: its work never starts
    ran: list[int] = []

    async def runner(emit):
        ran.append(1)
        return "completed", "x", None, None

    jid = jobs.enqueue_external(session_id=sid, thread_id=None, prompt="q", context={"_agent_feature": "discussion"},
                                agent_message_id=None, kind="agentsys-answer", runner=runner, cancel=lambda: None, on_complete=cb)
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "failed" and not ran and done[-1] == jid


async def test_external_jobs_keep_their_configuration_and_never_dispatch(running_app):
    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    sid = await new_session(api)

    async def runner(emit):
        return "completed", "done", None, None

    jid = jobs.enqueue_external(session_id=sid, thread_id=None, prompt="q", agent_message_id=None, kind="agentsys-answer",
                                context={"_agent_effective": {"system_id": "t1", "feature": "discussion"}}, runner=runner, cancel=lambda: None)
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed" and ev[-1]["payload"]["text"] == "done"
    assert (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"] == {"system_id": "t1", "feature": "discussion", "source": "effective"}


async def test_a_team_does_an_analysis_job_read_only_with_the_callers_callback(running_app, fake_env, tmp_path):
    from backend.app import agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead", "role": "answers", "provider": "opencode", "model": "prov/lead"}])
    saved = json.dumps(agent_systems.system(h.ctx, team), sort_keys=True)
    sid = await new_session(api, model="prov/single")
    work = tmp_path / "checkout"
    work.mkdir()
    done: list[str] = []

    async def cb(job_id):
        done.append(job_id)

    cfg = {"feature": "analysis", "system_id": team, "instructions": "Cite the files.", "team_model": "prov/teamx",
           "provider": "opencode", "model": "prov/single"}
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="Rank these PRs.", agent_message_id=None, kind="priority",
                            context={"_cwd": str(work), "_read_only": True, "_agent_effective": cfg}, on_complete=cb)
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed", ev[-1]
    rid = next(e["payload"]["run_id"] for e in ev if e["type"] == "agent_system")
    run = await wait_run(api, rid)
    assert run["status"] == "completed" and ev[-1]["payload"]["text"] == run["result"] and done == [jid]
    assert run["task"].count("Cite the files.") == 1 and run["workdir"] == {"path": str(work)}
    assert all(a["read_only"] and a["model"] == "prov/teamx" for _, a in agent_systems.walk(run["system"]))
    assert json.dumps(agent_systems.system(h.ctx, team), sort_keys=True) == saved  # the design is unchanged
    with h.ctx.db.read() as s:
        inner = [json.loads(s.get(Job, st["job_id"]).context_json) for st in run["steps"]]
        relay = json.loads(s.get(Job, jid).context_json)
    assert relay["agent_config"]["dispatch"] == "team"
    # the team's own turns: read only, the run's model, never dispatched again
    assert all(c["_read_only"] and c["agent_config"]["model"] == "prov/teamx" and "dispatch" not in c["agent_config"] for c in inner)
    assert turns(fake_env)[-1]["model"] == "prov/teamx" and turns(fake_env)[-1]["cwd"] == str(work)
    assert session_row(h, sid)["model"] == "prov/single" and session_row(h, sid)["native_id"] is None


async def test_a_team_is_never_replaced_by_one_agent(running_app, fake_env):
    from backend.app import agent_systems

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead"}])
    sid = await new_session(api)
    before, runs = len(turns(fake_env)), len(agent_systems._index(h.ctx))
    for cfg, code in (({"feature": "development", "system_id": team}, "TEAM_NOT_SUPPORTED"),
                      ({"feature": "review", "system_id": "studio:w:d"}, "TEAM_NOT_SUPPORTED"),
                      ({"feature": "review", "system_id": "gone"}, "AGENT_SYSTEM_NOT_FOUND"),
                      ({"feature": "review", "system_id": team, "team_provider": "nope"}, "UNKNOWN_PROVIDER")):
        jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", context={"_agent_effective": cfg},
                                agent_message_id=None, kind="review")
        ev = await api.wait_job(jid)
        assert ev[-1]["type"] == "failed" and ev[-1]["payload"]["code"] == code, (cfg, ev[-1])
    assert len(turns(fake_env)) == before and len(agent_systems._index(h.ctx)) == runs
    # stopped while queued: settles cancelled, no run starts
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="review",
                            context={"_agent_effective": {"feature": "review", "system_id": team}})
    await jobs.cancel(jid)
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "cancelled" and len(agent_systems._index(h.ctx)) == runs


async def test_team_overrides_clear_and_inherit_and_ignore_the_global_defaults(running_app):
    from backend.app import agent_dispatch, agent_systems

    h = await running_app()
    team = await design(h.api, [{"id": "lead", "name": "Lead", "provider": "codex", "model": "gpt-5", "variant": "high"},
                                {"id": "coder", "name": "Coder", "provider": "opencode", "model": "prov/coder", "variant": "low"},
                                {"id": "plain", "name": "Plain"}])
    saved = json.dumps(agent_systems.system(h.ctx, team), sort_keys=True)
    h.ctx.providers.defaults = {"provider": "opencode", "model": "prov/global", "variant": "max"}

    def agents(cfg, **kw):
        tree = agent_dispatch.team_spec(h.ctx, {"system_id": team, **cfg}, **kw)["tree"]
        return {a["id"]: (a.get("provider"), a.get("model"), a.get("variant")) for _, a in agent_systems.walk(tree)}

    # (a member naming no agent CLI and no model gets the default agent, model and level, frozen in the snapshot)
    own = {"lead": ("codex", "gpt-5", "high"), "coder": ("opencode", "prov/coder", "low"), "plain": ("opencode", "prov/global", "max")}
    # the configuration's own (single-agent) fields never reach the members (the app's defaults only those naming none)
    assert agents({"provider": "opencode", "model": "prov/global", "variant": "max"}) == own
    assert agents({"team_provider": "", "team": {"provider": ""}}) == own
    # an empty model / variant clears it for every member; a field left out is inherited
    assert agents({"team_model": ""}) == {"lead": ("codex", None, "high"), "coder": ("opencode", None, "low"), "plain": ("opencode", None, None)}
    # (only the level cleared: a member naming neither keeps inheriting the default model)
    assert agents({"team_variant": None}) == {"lead": ("codex", "gpt-5", None), "coder": ("opencode", "prov/coder", None),
                                              "plain": ("opencode", "prov/global", None)}
    # a model without a provider: only for the members of the default agent CLI (or naming none)
    assert agents({"team_model": "prov/m"}) == {**own, "coder": ("opencode", "prov/m", "low"), "plain": ("opencode", "prov/m", None)}
    # a provider: every member; models of another provider are dropped unless one is given
    assert agents({"team_provider": "codex"}) == {"lead": ("codex", "gpt-5", "high"), "coder": ("codex", None, None), "plain": ("codex", None, None)}
    assert set(agents({"team_provider": "codex", "team_model": "gpt-x", "team_variant": "low"}).values()) == {("codex", "gpt-x", "low")}
    # top-level fields win over the `team` object; read only for every member
    assert agents({"team": {"provider": "codex", "model": "a"}, "team_model": "b"})["plain"] == ("codex", "b", None)
    assert all(a["read_only"] for _, a in agent_systems.walk(agent_dispatch.team_spec(h.ctx, {"system_id": team}, read_only=True)["tree"]))
    assert json.dumps(agent_systems.system(h.ctx, team), sort_keys=True) == saved
    assert agent_dispatch.team_spec(h.ctx, {"system_id": "studio:w:d", "instructions": " x "}) == {
        "kind": "studio", "system_id": "studio:w:d", "instructions": "x"}


async def test_resumed_runs_use_this_runs_models_without_keeping_them(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, ctx = h.api, h.ctx
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/a", "variant": "low"}])
    saved = json.dumps(agent_systems.system(ctx, team), sort_keys=True)

    async def run(resume=None, **cfg):
        tree = agent_dispatch.team_spec(ctx, {"system_id": team, **cfg})["tree"] if cfg else None
        r = await wait_run(api, agent_systems.start_run(ctx, team, "task", resume=resume, tree=tree)["id"])
        assert r["status"] == "completed", r
        with ctx.db.read() as s:
            job = s.get(Job, r["steps"][-1]["job_id"])
            used = json.loads(job.context_json)["agent_config"]
        return r, used, turns(fake_env)[-1]

    r1, used, t = await run()
    sess = r1["sessions"]["lead"]
    assert used["model"] == "prov/a" and t["model"] in ("prov/a", "prov/a#low")
    native = session_row(h, sess)["native_id"]
    # the next run goes on with the same session, with this run's model for its turns only
    r2, used, t = await run(resume=r1["id"], team_model="prov/b", team_variant="")
    assert r2["sessions"]["lead"] == sess and t["session"] == native
    assert (used["model"], used.get("variant")) == ("prov/b", None) and t["model"] == "prov/b"
    assert (session_row(h, sess)["model"], session_row(h, sess)["variant"]) == ("prov/a", "low")
    # and the one after it, without overrides, runs the design's model again
    r3, used, t = await run(resume=r2["id"])
    assert r3["sessions"]["lead"] == sess and t["session"] == native and t["model"] in ("prov/a", "prov/a#low")
    # another agent CLI: never the earlier session
    r4, used, t = await run(resume=r3["id"], team_provider="codex", team_model="gpt-x")
    assert r4["sessions"]["lead"] != sess and used["provider"] == "codex"
    assert (fake_env / "codex_last_model").read_text() == "gpt-x" and session_row(h, sess)["provider"] == "opencode"
    # the global default model does not reach a member that names its own
    ctx.providers.defaults = {"provider": "opencode", "model": "prov/global"}
    r5, used, t = await run(resume=r3["id"])
    assert r5["sessions"]["lead"] == sess and used["model"] == "prov/a"
    assert json.dumps(agent_systems.system(ctx, team), sort_keys=True) == saved


async def test_a_turn_stopped_while_it_starts_never_keeps_running(running_app, fake_env, monkeypatch):
    from backend.app.agents import base as agents_base

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    sid = await new_session(api)
    adapter = h.ctx.providers.adapters["opencode"]
    # stopped while the turn is being prepared (no process yet): nothing starts
    real_key = agents_base.active_key
    target: dict[str, str] = {}

    def key():
        if target.get("pre"):
            jobs._cancel_requested.add(target["pre"])  # (what cancel() does when no process runs yet)
        return real_key()

    monkeypatch.setattr(agents_base, "active_key", key)
    before = len(turns(fake_env))
    target["pre"] = jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="hello", context={},
                                            agent_message_id=None, kind="test")
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "cancelled" and len(turns(fake_env)) == before
    target.clear()
    # stopped while the process starts (cancel() found no handle yet): the process is stopped once it is there
    real = adapter.resume_turn

    async def resume(turn):
        await jobs.cancel(started["id"])
        return await real(turn)

    started: dict[str, str] = {}
    monkeypatch.setattr(adapter, "resume_turn", resume)
    started["id"] = jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="[[sleep:20]] slow", context={},
                                            agent_message_id=None, kind="test")
    ev = await asyncio.wait_for(api.wait_job(jid), 15)
    assert ev[-1]["type"] == "cancelled" and jid not in jobs._handles and jid not in jobs._cancel_requested
    monkeypatch.setattr(adapter, "resume_turn", real)
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="after", context={}, agent_message_id=None, kind="test")
    assert (await api.wait_job(jid))[-1]["type"] == "completed"  # (the stop request did not outlive its job)


async def test_stopping_a_team_job_waits_for_its_turns_before_the_callback(running_app, fake_env):
    from backend.app import agent_systems
    from backend.app.models import Job, JobEvent

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode"}])
    sid = await new_session(api)
    seen: list[list[str]] = []

    async def cb(job_id):
        with h.ctx.db.read() as s:
            rid = next(json.loads(e.payload_json)["run_id"] for e in s.query(JobEvent).filter_by(job_id=job_id, type="agent_system"))
        run = agent_systems.load_run(h.ctx, rid)
        with h.ctx.db.read() as s:
            seen.append([s.get(Job, st["job_id"]).status for st in run["steps"] if st.get("job_id")])
        assert not any(st.get("job_id") in jobs._tasks for st in run["steps"])

    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="[[sleep:30]] look", agent_message_id=None, kind="preview",
                            context={"_agent_effective": {"feature": "preview", "system_id": team}}, on_complete=cb)
    for _ in range(200):  # the team's first turn is running
        await asyncio.sleep(0.05)
        with h.ctx.db.read() as s:
            if s.query(Job).filter(Job.kind == "agentsys", Job.status == "running").count():
                break
    else:
        raise AssertionError("team did not start its first turn")
    await jobs.cancel(jid)
    ev = await asyncio.wait_for(api.wait_job(jid), 20)
    assert ev[-1]["type"] == "cancelled", ev[-1]
    assert seen and seen[0] and all(x in ("cancelled", "failed") for x in seen[0])


async def test_a_callers_checked_team_spec_is_used_once_never_stored_and_fails_closed(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/lead"}])
    sid = await new_session(api)
    cfg = {"feature": "review", "system_id": team, "team_model": "prov/checked"}

    async def run(context):
        jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="review", context=context)
        with h.ctx.db.read() as s:
            stored = json.loads(s.get(Job, jid).context_json)
        assert agent_dispatch.SPEC_TAG not in stored and agent_dispatch.SPEC_REQUIRED_TAG not in stored
        return jid, (await api.wait_job(jid))[-1], stored

    spec = json.loads(json.dumps(agent_dispatch.team_spec(h.ctx, cfg)))  # (a JSON copy, as callers keep it)
    # the design changes after the check: the run is the checked snapshot's, and the job's receipt says so
    body = agent_systems.system(h.ctx, team)
    await api.put(f"/api/v1/agent-systems/{team}", json={**{k: body[k] for k in ("name", "entry", "edges")},
                                                         "agents": [{**body["agents"][0], "model": "prov/later"}]})
    before = len(turns(fake_env))
    jid, last, stored = await run({"_agent_effective": cfg, agent_dispatch.SPEC_TAG: spec})
    assert last["type"] == "completed", last
    assert turns(fake_env)[-1]["model"] == "prov/checked"
    lead = {"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/checked", "variant": None, "path": ""}
    assert stored["agent_config"]["team_run"] == {"system_id": team, "system_name": "Team", "overrides": {"model": "prov/checked"},
                                                  "read_only": False, "team_agents": [lead], "checked": True}
    receipt = (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"]
    assert receipt["checked"] is True and receipt["team_agents"] == [lead]  # (the checked snapshot's, not "prov/later")
    n = len(turns(fake_env))
    assert n > before
    # a spec whose overrides are not the job's: rejected, nothing runs
    spec2 = agent_dispatch.team_spec(h.ctx, cfg)
    _, last, _ = await run({"_agent_effective": {**cfg, "team_model": "prov/other"}, agent_dispatch.SPEC_TAG: spec2})
    assert last["type"] == "failed" and last["payload"]["code"] == "TEAM_SPEC_MISMATCH"
    # another team than the job's
    other = await design(api, [{"id": "x", "name": "X"}])
    _, last, _ = await run({"_agent_effective": cfg, agent_dispatch.SPEC_TAG: agent_dispatch.team_spec(h.ctx, {"system_id": other})})
    assert last["type"] == "failed" and last["payload"]["code"] == "TEAM_SPEC_MISMATCH"
    # used already, forged, evicted, or required and missing: fails closed (never checked again from the preferences)
    forged = {**spec, "tree": {**spec["tree"], "agents": [{**spec["tree"]["agents"][0], "model": "prov/forged"}]}}
    evicted = agent_dispatch.team_spec(h.ctx, cfg)
    agent_dispatch._ISSUED.pop(evicted["token"])
    for extra in ({agent_dispatch.SPEC_TAG: spec}, {agent_dispatch.SPEC_TAG: forged}, {agent_dispatch.SPEC_TAG: evicted},
                  {agent_dispatch.SPEC_TAG: {"kind": "system", "system_id": team, "tree": spec["tree"]}},
                  {agent_dispatch.SPEC_REQUIRED_TAG: True}):
        _, last, _ = await run({"_agent_effective": cfg, **extra})
        assert last["type"] == "failed" and last["payload"]["code"] == "TEAM_SPEC_INVALID", (extra.keys(), last)
    assert len(turns(fake_env)) == n
    # a job whose checked spec was lost (a restart while it was queued) does not run unchecked either
    spec3 = agent_dispatch.team_spec(h.ctx, cfg)
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="review",
                            context={"_agent_effective": cfg, agent_dispatch.SPEC_TAG: spec3})
    jobs._team_specs.pop(jid, None)
    last = (await api.wait_job(jid))[-1]
    assert last["type"] == "failed" and last["payload"]["code"] == "TEAM_SPEC_INVALID"
    assert len(turns(fake_env)) == n


async def test_cleared_team_models_run_the_providers_own_default_not_the_apps(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, ctx = h.api, h.ctx
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/a", "variant": "low"},
                              {"id": "free", "name": "Free", "provider": "opencode"}],
                        [{"source": "lead", "target": "free", "kind": "delegate"}])
    ctx.providers.defaults = {"provider": "opencode", "model": "prov/global", "variant": "max"}
    orch = agent_systems.Orchestrator.__new__(agent_systems.Orchestrator)
    orch.ctx = ctx
    tree = agent_dispatch.team_spec(ctx, {"system_id": team, "team_model": "", "team_variant": None})["tree"]
    want = {a["id"]: orch.wanted_model(a) for _, a in agent_systems.walk(tree)}
    assert want["lead"] == {"provider": "opencode", "source": "team"}  # (cleared: no --model, not the app's)
    assert want["free"] == {"provider": "opencode", "source": "team"}
    # inherited (no override): the design's model; a member naming none gets the app's default
    tree = agent_dispatch.team_spec(ctx, {"system_id": team})["tree"]
    want = {a["id"]: orch.wanted_model(a) for _, a in agent_systems.walk(tree)}
    assert want["lead"] == {"provider": "opencode", "model": "prov/a", "variant": "low", "source": "team"}
    assert want["free"] == {"provider": "opencode", "model": "prov/global", "variant": "max", "source": "team"}
    # end to end: the run's turn is given no model
    spec = agent_dispatch.team_spec(ctx, {"system_id": team, "team_model": "", "team_variant": ""})
    r = await wait_run(api, agent_systems.start_run(ctx, team, "task", tree=spec["tree"])["id"])
    assert r["status"] == "completed", r
    with ctx.db.read() as s:
        used = json.loads(s.get(Job, r["steps"][0]["job_id"]).context_json)["agent_config"]
    assert "model" not in used and "variant" not in used
    m = str(turns(fake_env)[-1]["model"])
    assert "prov/global" not in m and "prov/a" not in m and not turns(fake_env)[-1]["variant"]
    assert not any("cleared" in a for a in agent_systems.system(ctx, team)["agents"])  # (never in the design)


async def test_a_cli_cancelled_while_its_process_is_created_is_stopped(tmp_path, monkeypatch):
    import signal
    import sys

    from backend.app.agents.base import SubprocessTurn

    marker = tmp_path / "ran"
    class Turn(SubprocessTurn):
        async def events(self):  # pragma: no cover - not read here
            yield None

    t = Turn([sys.executable, "-c", f"import time; time.sleep(30); open({str(marker)!r}, 'w').write('x')"], cwd=tmp_path)
    real = asyncio.create_subprocess_exec

    async def slow_create(*a, **kw):
        proc = await real(*a, **kw)
        await t.cancel()  # (cancel() runs while create_subprocess_exec has not returned yet: no process to stop)
        return proc

    import backend.app.agents.base as base

    monkeypatch.setattr(base.asyncio, "create_subprocess_exec", slow_create)
    await t.start()
    # (stopped by its signal, long before its 30 s sleep ends: it never wrote the file)
    assert t.cancelled and t.proc.returncode in (-signal.SIGTERM, -signal.SIGKILL)
    assert not marker.exists()


async def test_team_cleanup_waits_past_the_settle_round_until_turns_end(running_app, fake_env, monkeypatch):
    from backend.app import agent_dispatch

    h = await running_app()
    jobs = h.ctx.jobs
    monkeypatch.setattr(agent_dispatch, "SETTLE_ROUND", 0.2)
    rounds = []
    real = jobs.settle

    async def settle(ids, timeout=120.0):
        rounds.append(timeout)
        return await real(ids, timeout=timeout)

    monkeypatch.setattr(jobs, "settle", settle)
    stops = []

    async def cancel(job_id):  # (a turn that does not stop when asked: the cleanup still waits for it)
        stops.append(job_id)
        return {"job_id": job_id, "status": "cancelling"}

    monkeypatch.setattr(jobs, "cancel", cancel)
    sid = await new_session(h.api)
    child = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="[[sleep:1.5]] x", context={}, agent_message_id=None, kind="test")
    monkeypatch.setattr("backend.app.agent_systems.load_run", lambda ctx, rid: {"steps": [{"job_id": child}]})
    await agent_dispatch._settle(h.ctx, "r", None)
    from backend.app.models import Job

    with h.ctx.db.read() as s:
        assert s.get(Job, child).status == "completed"
    assert child not in jobs._tasks and len(rounds) >= 3 and stops  # (the first rounds timed out: it kept waiting)


def test_team_override_clears_from_the_resolver_are_kept(tmp_path):
    from backend.app import agent_dispatch

    cfg = agent_dispatch.clean({"system_id": "t", "team_model": "", "team_variant": "", "team_provider": "codex", "model": ""})
    assert cfg == {"system_id": "t", "team_model": "", "team_variant": "", "team_provider": "codex"}
    assert agent_dispatch.team_overrides(cfg) == {"provider": "codex", "model": None, "variant": None}


async def test_team_jobs_keep_the_team_they_ran_with_after_it_is_edited(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems

    h = await running_app()
    api, jobs = h.api, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/a", "variant": "low"},
                              {"id": "plain", "name": "Plain"}], [{"source": "lead", "target": "plain", "kind": "delegate"}])
    sid = await new_session(api)
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="priority",
                            context={"_read_only": True, "_agent_effective": {"feature": "analysis", "system_id": team, "team_variant": ""}})
    assert (await api.wait_job(jid))[-1]["type"] == "completed"
    want = {"system_id": team, "system_name": "Team", "overrides": {"variant": None}, "read_only": True, "checked": False,
            "team_agents": [{"id": "lead", "name": "Lead", "provider": "opencode", "model": "prov/a", "variant": None, "path": "", "read_only": True},
                            # (the default agent CLI, frozen when the run was checked)
                            {"id": "plain", "name": "Plain", "provider": "opencode", "model": None, "variant": None, "path": "", "read_only": True}]}
    assert (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"] == want
    # the team is renamed and its agents change: the job's record does not
    body = agent_systems.system(h.ctx, team)
    r = await api.put(f"/api/v1/agent-systems/{team}", json={"name": "Renamed", "entry": "lead", "edges": body["edges"],
                                                             "agents": [{**body["agents"][0], "provider": "codex", "model": "gpt-x", "name": "Boss"},
                                                                        body["agents"][1]]})
    assert r.status_code == 200, r.text
    assert (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"] == want
    # a discussion answered by a team (enqueue_external): the caller's checked spec is recorded the same way
    spec = agent_dispatch.team_spec(h.ctx, {"system_id": team})

    async def runner(emit):
        return "completed", "answer", None, None

    jid = jobs.enqueue_external(session_id=sid, thread_id=None, prompt="q", agent_message_id=None, kind="agentsys-answer",
                                context=agent_dispatch.with_team_spec({"_agent_effective": {"feature": "discussion", "system_id": team}}, spec),
                                runner=runner, cancel=lambda: None)
    assert (await api.wait_job(jid))[-1]["type"] == "completed"
    got = (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"]
    assert got["system_name"] == "Renamed" and got["checked"] is True
    assert [(a["id"], a["name"], a["provider"], a["model"]) for a in got["team_agents"]] == [
        ("lead", "Boss", "codex", "gpt-x"), ("plain", "Plain", "opencode", None)]
    # the same spec again (used already) or one of another team: the answer fails closed, its runner never starts
    ran = []

    async def runner2(emit):
        ran.append(1)
        return "completed", "x", None, None

    other = await design(api, [{"id": "x", "name": "X"}])
    for given, code in ((spec, "TEAM_SPEC_INVALID"), (agent_dispatch.team_spec(h.ctx, {"system_id": other}), "TEAM_SPEC_MISMATCH")):
        jid = jobs.enqueue_external(session_id=sid, thread_id=None, prompt="q", agent_message_id=None, kind="agentsys-answer",
                                    context=agent_dispatch.with_team_spec({"_agent_effective": {"feature": "discussion", "system_id": team}}, given),
                                    runner=runner2, cancel=lambda: None)
        last = (await api.wait_job(jid))[-1]
        assert last["type"] == "failed" and last["payload"]["code"] == code
    assert not ran
    assert agent_dispatch.with_team_spec({"a": 1}, {"kind": "studio", "system_id": "studio:w"}) == {"a": 1}


async def test_nested_provider_only_members_freeze_the_actual_defaults_everywhere(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, ctx, jobs = h.api, h.ctx, h.ctx.jobs
    inner = await design(api, [{"id": "w", "name": "Worker", "provider": "opencode"},  # provider only
                               {"id": "own", "name": "Own", "provider": "opencode", "model": "prov/own"}])
    outer = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()["id"]
    r = await api.put(f"/api/v1/agent-systems/{outer}", json={
        "name": "Outer", "entry": "lead", "edges": [{"source": "lead", "target": "m", "kind": "delegate"}],
        "agents": [{"id": "lead", "name": "Lead", "provider": "opencode"},
                   {"id": "m", "name": "M", "role": "the inner team", "type": "module", "system_id": inner}]})
    assert r.status_code == 200, r.text
    ctx.providers.defaults = {"provider": "opencode", "model": "prov/dflt", "variant": "high"}

    def agents(spec):
        return {(p, a["id"]): (a.get("provider"), a.get("model"), a.get("variant")) for p, a in agent_systems.walk(spec["tree"])}

    spec = agent_dispatch.team_spec(ctx, {"system_id": outer})
    frozen = {("", "lead"): ("opencode", "prov/dflt", "high"), ("m", "w"): ("opencode", "prov/dflt", "high"),
              ("m", "own"): ("opencode", "prov/own", None)}  # (a member's own model: never the default)
    assert agents(spec) == frozen
    # explicit clears and run overrides win over the defaults, at every level
    assert agents(agent_dispatch.team_spec(ctx, {"system_id": outer, "team_model": ""})) == {
        ("", "lead"): ("opencode", None, None), ("m", "w"): ("opencode", None, None), ("m", "own"): ("opencode", None, None)}
    # only the level cleared: the provider-only members keep the inherited default model (nested too)
    assert agents(agent_dispatch.team_spec(ctx, {"system_id": outer, "team_variant": ""})) == {
        ("", "lead"): ("opencode", "prov/dflt", None), ("m", "w"): ("opencode", "prov/dflt", None), ("m", "own"): ("opencode", "prov/own", None)}
    assert set(agents(agent_dispatch.team_spec(ctx, {"system_id": outer, "team_model": "prov/x"})).values()) == {("opencode", "prov/x", None)}
    # the defaults change after the check: the run, its turns and the job's receipt use the frozen values
    cfg = {"feature": "review", "system_id": outer}
    spec = agent_dispatch.team_spec(ctx, cfg)
    ctx.providers.defaults = {"provider": "opencode", "model": "prov/later", "variant": "low"}
    sid = await new_session(api)
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="review",
                            context=agent_dispatch.with_team_spec({"_agent_effective": cfg}, spec))
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed", ev[-1]
    receipt = (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"]
    assert {(a["path"], a["id"]): (a["provider"], a["model"], a["variant"]) for a in receipt["team_agents"]} == frozen
    run = agent_systems.load_run(ctx, next(e["payload"]["run_id"] for e in ev if e["type"] == "agent_system"))
    with ctx.db.read() as s:
        used = [json.loads(s.get(Job, st["job_id"]).context_json)["agent_config"] for st in run["steps"] if st.get("job_id")]
    assert used and all((u["model"], u.get("variant")) == ("prov/dflt", "high") for u in used if u.get("model") != "prov/own")
    assert not any("later" in json.dumps(u) for u in used)


async def test_a_run_stopped_before_it_starts_is_settled(running_app):
    from backend.app import agent_systems

    h = await running_app()
    team = await design(h.api, [{"id": "lead", "name": "Lead"}])
    run = agent_systems.start_run(h.ctx, team, "task")
    rid = run["id"]
    agent_systems._TASKS[rid].cancel()  # (before the run's task ever ran: its own cleanup never runs)
    for _ in range(50):
        await asyncio.sleep(0.02)
        if rid not in agent_systems._TASKS:
            break
    assert rid not in agent_systems._TASKS and rid not in agent_systems._LIVE
    done = await wait_run(h.api, rid, timeout=5)
    assert done["status"] == "cancelled" and done["finished"]


async def test_a_snapshot_resolved_without_defaults_stays_without_them(running_app, fake_env):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.models import Job

    h = await running_app()
    api, ctx, jobs = h.api, h.ctx, h.ctx.jobs
    team = await design(api, [{"id": "lead", "name": "Lead", "provider": "opencode"}])
    ctx.providers.defaults = {}  # (no app default model when the team is checked)
    cfg = {"feature": "review", "system_id": team}
    spec = agent_dispatch.team_spec(ctx, cfg)
    (lead,) = [a for _, a in agent_systems.walk(spec["tree"])]
    assert (lead["provider"], lead["model"], lead["variant"], lead["defaults_resolved"]) == ("opencode", None, None, True)
    # a default chosen afterwards reaches neither the turns nor the receipt
    ctx.providers.defaults = {"provider": "opencode", "model": "prov/late", "variant": "max"}
    orch = agent_systems.Orchestrator.__new__(agent_systems.Orchestrator)
    orch.ctx = ctx
    assert orch.wanted_model(lead) == {"provider": "opencode", "source": "team"}
    sid = await new_session(api)
    jid = jobs.enqueue_turn(session_id=sid, thread_id=None, prompt="p", agent_message_id=None, kind="review",
                            context=agent_dispatch.with_team_spec({"_agent_effective": cfg}, spec))
    ev = await api.wait_job(jid)
    assert ev[-1]["type"] == "completed", ev[-1]
    receipt = (await api.get(f"/api/v1/jobs/{jid}")).json()["agent_config"]["team_run"]
    assert [(a["model"], a["variant"]) for a in receipt["team_agents"]] == [(None, None)]
    run = agent_systems.load_run(ctx, next(e["payload"]["run_id"] for e in ev if e["type"] == "agent_system"))
    with ctx.db.read() as s:
        used = [json.loads(s.get(Job, st["job_id"]).context_json)["agent_config"] for st in run["steps"] if st.get("job_id")]
    assert used and not any("late" in json.dumps(u) or "max" in json.dumps(u) for u in used)
    assert not any("late" in str(t.get("model")) for t in turns(fake_env))
    # a snapshot not made by team_spec (a plain run of the design) still takes the app's default, after its clears
    plain = {"id": "x", "provider": "opencode"}
    assert orch.wanted_model(plain) == {"provider": "opencode", "model": "prov/late", "variant": "max", "source": "team"}
    assert orch.wanted_model({**plain, "cleared": ["variant"]}) == {"provider": "opencode", "model": "prov/late", "source": "team"}
    assert orch.wanted_model({**plain, "cleared": ["model"]}) == {"provider": "opencode", "source": "team"}


async def test_a_team_member_without_any_default_agent_is_refused_when_checked(running_app, monkeypatch):
    from backend.app import agent_dispatch, agent_systems
    from backend.app.errors import ApiError

    h = await running_app()
    ctx = h.ctx
    team = await design(h.api, [{"id": "lead", "name": "Lead"},  # (names no agent: the run's default one)
                                {"id": "own", "name": "Own", "provider": "opencode"}],
                        [{"source": "lead", "target": "own", "kind": "delegate"}])
    # agent CLIs enabled but no default one (none detected when the server started, none chosen in the app)
    monkeypatch.setattr(ctx.providers, "defaults", {})
    monkeypatch.setattr(ctx.providers.settings, "default_provider", None)
    assert ctx.providers.default_provider() is None and "opencode" in ctx.providers.adapters
    try:
        agent_dispatch.team_spec(ctx, {"system_id": team})
    except ApiError as exc:
        assert (exc.status, exc.code) == (503, "PROVIDER_UNAVAILABLE") and "Lead" in exc.message
    else:
        raise AssertionError("a member without an agent was marked resolved")
    # a per-run agent for the whole team, or every member naming its own, still runs
    spec = agent_dispatch.team_spec(ctx, {"system_id": team, "team_provider": "opencode"})
    assert {a["id"]: a["provider"] for _, a in agent_systems.walk(spec["tree"])} == {"lead": "opencode", "own": "opencode"}
    # a default chosen afterwards makes the check pass, frozen into the snapshot
    monkeypatch.setattr(ctx.providers, "defaults", {"provider": "opencode", "model": "prov/later"})
    spec = agent_dispatch.team_spec(ctx, {"system_id": team})
    assert {a["id"]: (a["provider"], a["model"]) for _, a in agent_systems.walk(spec["tree"])} == {
        "lead": ("opencode", "prov/later"), "own": ("opencode", "prov/later")}


async def test_insights_receipts_keep_the_module_path_of_each_agent(running_app, fake_env):
    from backend.app.insights import agents as insights_agents
    from backend.app.insights import llm
    from backend.app.insights import settings as st
    from backend.app.models import Job
    from test_insights_agents import _in_job, _reply

    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    api = h.api
    inner = await design(api, [{"id": "w", "name": "Worker", "provider": "opencode"}])
    outer = (await api.post("/api/v1/agent-systems", json={"template": "blank"})).json()["id"]
    r = await api.put(f"/api/v1/agent-systems/{outer}", json={
        "name": "Outer", "entry": "lead", "edges": [{"source": "lead", "target": "m", "kind": "delegate"}],
        "agents": [{"id": "lead", "name": "Lead", "provider": "opencode"},
                   {"id": "m", "name": "M", "role": "the inner team", "type": "module", "system_id": inner}]})
    assert r.status_code == 200, r.text
    h.ctx.providers.defaults = {"provider": "opencode", "model": "prov/dflt", "variant": "high"}
    st.save(h.ctx, {"llm": {"report": {"mode": "agent", "system_id": outer}}})
    _reply(fake_env, "by the team")
    j: dict = {}
    assert await _in_job(j, llm.complete(h.ctx, "report", "write it")) == "by the team"
    got = insights_agents.receipts(j)["report"]
    assert {(a["path"], a["id"]): (a["provider"], a["model"], a["variant"]) for a in got["team_agents"]} == {
        ("", "lead"): ("opencode", "prov/dflt", "high"), ("m", "w"): ("opencode", "prov/dflt", "high")}
    assert got["system_name"] == "Outer"
    # the same agents as the job's own team receipt
    with h.ctx.db.read() as s:
        job = s.query(Job).filter_by(kind="insights").order_by(Job.created_at.desc()).first()
        team_run = json.loads(job.context_json)["agent_config"]["team_run"]
    assert [{k: a[k] for k in ("id", "name", "provider", "model", "variant", "path")} for a in team_run["team_agents"]] == got["team_agents"]
