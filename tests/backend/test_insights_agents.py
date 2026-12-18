"""Repo Insights / AI Radar on the agent preferences: a task on the model endpoint keeps it, a task on the agent runs
with the Analysis preferences (Background tasks for the schedule's work, one agent), under the task's own choice and
the run's own choice; what ran is kept for the receipts."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from backend.app.insights import agents, llm
from backend.app.insights import settings as st
from backend.app.models import Job

PREFS = "/api/v1/agent-preferences"


async def _pref(api, feature: str, config: dict) -> None:
    r = await api.put(PREFS, json={"feature": feature, "scope": "feature", "config": config})
    assert r.status_code == 200, r.text


def _turns(fake_env: Path) -> list[dict]:
    p = fake_env / "opencode_turns.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _reply(fake_env: Path, *texts: str) -> None:
    (fake_env / "opencode_replies.json").write_text(json.dumps(list(texts)))


def _job_context(ctx) -> dict:
    with ctx.db.read() as s:
        job = s.query(Job).filter_by(kind="insights").order_by(Job.created_at.desc()).first()
        return json.loads(job.context_json)


@pytest.fixture(autouse=True)
async def _own_jobs_and_plans(monkeypatch):
    """The job table, its tasks and the schedulers' plans are module-wide: a run another test left "running" would
    hold Insights' and AI Radar's ticks. What a test leaves running is stopped after it."""
    from backend.app.insights import pipeline as pl
    from backend.app.insights import scheduler
    from backend.app.radar import scheduler as radar_scheduler

    tasks: set[asyncio.Task] = set()
    monkeypatch.setattr(pl, "_jobs", {})
    monkeypatch.setattr(pl, "_tasks", tasks)
    monkeypatch.setattr(scheduler, "plan", {"running": None, "due": [], "reports_due": [], "deferred": None, "checked": None})
    monkeypatch.setattr(radar_scheduler, "state", {"running": None, "next": None, "held": None})
    yield
    left = [t for t in tasks if not t.done()]
    for t in left:
        t.cancel()
    if left:
        await asyncio.wait_for(asyncio.gather(*left, return_exceptions=True), 30)


async def _until_done(j: dict, timeout: float = 120) -> dict:
    """`j` once it has ended (a deadline, not a count of polls: parallel test workers make it slow)."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while j["status"] == "running":
        assert loop.time() < end, f"job {j['id']} still running: {j.get('step')}"
        await asyncio.sleep(0.05)
    return j


async def _in_job(j: dict, coro):
    with agents.scope(j):
        return await coro


async def test_an_endpoint_task_keeps_its_endpoint_and_key(running_app, fake_env):
    h = await running_app()
    st.save_secrets(h.ctx, {"api_key": "sk-mine", "base_url": "https://llm.example/v1", "model": "my-model"})
    await _pref(h.api, "analysis", {"provider": "opencode", "model": "prov/analysis"})
    eff = agents.plan(h.ctx, st.task_cfg(h.ctx, "daily"))
    assert eff == {"mode": "api", "model": "my-model", "base_url": "https://llm.example/v1"}  # preferences do not move it
    assert "sk-mine" not in json.dumps(agents.public(eff))
    # unknown tasks of other features (review learning) stay on the endpoint
    assert agents.plan(h.ctx, st.task_cfg(h.ctx, "review_learning"))["mode"] == "api"
    assert _turns(fake_env) == []


async def test_agent_tasks_follow_analysis_and_background_preferences(running_app, fake_env):
    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    await _pref(h.api, "analysis", {"provider": "opencode", "model": "prov/analysis", "variant": "high", "instructions": "Be brief."})
    await _pref(h.api, "background", {"provider": "opencode", "model": "prov/night"})
    st.save(h.ctx, {"llm": {"report": {"mode": "agent"}}})  # nothing of its own: the preferences say

    j: dict = {}
    _reply(fake_env, "the report")
    assert await _in_job(j, llm.complete(h.ctx, "report", "write it")) == "the report"
    assert _turns(fake_env)[-1]["model"] in ("prov/analysis", "prov/analysis#high")
    c = _job_context(h.ctx)
    assert c["_agent_feature"] == "analysis" and c["_agent_new"] is True and c["_read_only"] is True
    assert c["_agent_effective"]["instructions"] == "Be brief." and c["_agent_effective"]["model"] == "prov/analysis"
    got = agents.receipts(j)["report"]
    assert got["mode"] == "agent" and got["feature"] == "analysis" and got["model"] == "prov/analysis" and got["variant"] == "high"

    sched: dict = {"scheduled": True}  # the schedule's work: Background tasks
    _reply(fake_env, "nightly")
    assert await _in_job(sched, llm.complete(h.ctx, "report", "write it")) == "nightly"
    assert _turns(fake_env)[-1]["model"] == "prov/night"
    assert _job_context(h.ctx)["_agent_feature"] == "background"
    assert agents.receipts(sched)["report"]["model"] == "prov/night"
    assert llm.request_chars(h.ctx, "report") == st.load(h.ctx)["agent_max_chars"]


async def test_the_tasks_choice_and_the_runs_choice_win(running_app, fake_env):
    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    await _pref(h.api, "analysis", {"provider": "opencode", "model": "prov/analysis", "instructions": "Be brief."})
    st.save(h.ctx, {"llm": {"commits": {"mode": "agent", "provider": "opencode", "model": "prov/task"}}})
    j: dict = {}
    _reply(fake_env, "a", "b", "c")
    await _in_job(j, llm.complete(h.ctx, "commits", "x"))
    assert _turns(fake_env)[-1]["model"] == "prov/task"
    assert agents.receipts(j)["commits"]["instructions"] == "Be brief."  # the rest still from the preferences

    run = {"agent_action": {"model": "prov/once", "instructions": "Only facts."}}
    await _in_job(run, llm.complete(h.ctx, "commits", "x"))
    assert _turns(fake_env)[-1]["model"] == "prov/once"
    c = _job_context(h.ctx)
    assert c["_agent_action"] == {"model": "prov/once", "instructions": "Only facts."}
    assert c["_agent_effective"]["instructions"] == "Only facts."

    # a run's own choice moves even an endpoint task to the agent (and only that run)
    run2 = {"agent_action": {"provider": "opencode"}}
    await _in_job(run2, llm.complete(h.ctx, "daily", "x"))
    assert agents.receipts(run2)["daily"]["mode"] == "agent"
    assert agents.plan(h.ctx, st.task_cfg(h.ctx, "daily"))["mode"] == "api"


async def test_bad_choices_are_refused_before_anything_runs(running_app, fake_env):
    h = await running_app()
    api = h.api
    r = await api.put("/api/v1/insights/settings", json={"llm": {"daily": {"mode": "agent", "provider": "nope"}}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    r = await api.put("/api/v1/radar/settings", json={"llm": {"mode": "agent", "provider": "nope"}})
    assert r.status_code == 400
    r = await api.post("/api/v1/insights/reports", json={"repo": "acme/proj", "period": "custom", "since": "2026-11-01",
                                                         "until": "2026-11-02", "agent_config": {"provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    r = await api.post("/api/v1/insights/run", json={"repo": "acme/proj", "kind": "daily", "since": "2026-11-01",
                                                     "agent_config": {"system_id": "no-such-team"}})
    assert r.status_code == 400
    r = await api.post("/api/v1/radar/reports", json={"period": "week", "agent_config": {"bogus": "x"}})
    assert r.status_code in (400, 422)
    # a valid team / agent choice is kept with the settings
    s = (await api.put("/api/v1/insights/settings", json={"llm": {"daily": {"mode": "agent", "provider": "opencode", "instructions": "Short."}}})).json()
    assert s["llm"]["daily"] == {"mode": "agent", "provider": "opencode", "model": None, "variant": None, "system_id": None, "instructions": "Short."}
    s = (await api.put("/api/v1/radar/settings", json={"llm": {"mode": "agent", "model": None}})).json()
    assert s["llm"]["mode"] == "agent" and s["llm"]["system_id"] is None
    assert _turns(fake_env) == []


async def test_a_real_team_answers_read_only_with_its_overrides_but_not_background_work(running_app, fake_env):
    from backend.app.models import JobEvent
    from test_agent_systems import agent, design, wait_run

    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    team = await design(h.api, {"name": "Insights team", "entry": "lead", "agents": [agent("lead")], "edges": []})
    # the task's own team, with one model for every agent of it (the team's per-run overrides) and instructions
    st.save(h.ctx, {"llm": {"report": {"mode": "agent", "system_id": team["id"], "provider": "opencode", "model": "prov/team",
                                       "instructions": "Cite."}}})
    _reply(fake_env, "by the team")
    j: dict = {}
    assert await _in_job(j, llm.complete(h.ctx, "report", "write it")) == "by the team"
    lead = _turns(fake_env)[-1]
    assert lead["model"] == "prov/team" and "write it" in lead["prompt"] and "Cite." in lead["prompt"]
    with h.ctx.db.read() as s:
        job = s.query(Job).filter_by(kind="insights").order_by(Job.created_at.desc()).first()
        c = json.loads(job.context_json)
        sysev = json.loads(s.query(JobEvent).filter_by(job_id=job.id, type="agent_system").one().payload_json)
    # dispatched by the job manager: a team run of the checked snapshot, read only, in the Insights work folder
    assert c["agent_config"]["dispatch"] == "team" and c["agent_config"]["system_id"] == team["id"] and c["_read_only"] is True
    assert sysev["read_only"] is True and sysev["overrides"] == {"provider": "opencode", "model": "prov/team", "variant": None}  # (a new model: its level cleared)
    run = await wait_run(h.api, sysev["run_id"])
    assert run["status"] == "completed"
    got = agents.receipts(j)["report"]
    assert got["system_id"] == team["id"] and got["system_run"] == sysev["run_id"] and got["system_name"] == "Insights team"
    assert got["team_provider"] == "opencode" and got["team_model"] == "prov/team" and got["team_variant"] == ""
    assert [a["model"] for a in got["team_agents"]] == ["prov/team"]
    # the schedule's work: one agent, the team is not used
    _reply(fake_env, "alone")
    n = len(_turns(fake_env))
    assert await _in_job({"scheduled": True}, llm.complete(h.ctx, "report", "write it")) == "alone"
    assert len(_turns(fake_env)) == n + 1 and _job_context(h.ctx).get("agent_config", {}).get("dispatch") != "team"


async def test_explicit_clears_are_kept_one_agent_and_the_default_model(running_app, fake_env):
    from test_agent_systems import agent, design

    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    team = await design(h.api, {"name": "T", "entry": "lead", "agents": [agent("lead")], "edges": []})
    await _pref(h.api, "analysis", {"provider": "opencode", "system_id": team["id"], "model": "prov/pref", "instructions": "Pref."})
    # "" clears what the preferences give: one agent (not their team), the agent's default model, no instructions
    s = (await h.api.put("/api/v1/insights/settings", json={"llm": {"report": {"mode": "agent", "system_id": "", "model": "", "instructions": ""}}})).json()
    assert s["llm"]["report"] == {"mode": "agent", "provider": None, "model": "", "variant": None, "system_id": "", "instructions": ""}
    assert st.task_cfg(h.ctx, "report")["system_id"] == ""
    _reply(fake_env, "one agent")
    j: dict = {}
    assert await _in_job(j, llm.complete(h.ctx, "report", "write it")) == "one agent"
    t = _turns(fake_env)[-1]
    assert t["model"] is None and "Pref." not in t["prompt"]
    c = _job_context(h.ctx)
    assert "system_id" not in c["agent_config"] and "dispatch" not in c["agent_config"]
    assert "system_id" not in agents.receipts(j)["report"] and "instructions" not in agents.receipts(j)["report"]
    # a run's own clear wins too (the task has none of its own now)
    st.save(h.ctx, {"llm": {"report": {"mode": "agent"}}})
    assert st.task_cfg(h.ctx, "report")["system_id"] is None
    _reply(fake_env, "cleared by the run")
    run = {"agent_action": {"system_id": ""}}
    assert await _in_job(run, llm.complete(h.ctx, "report", "write it")) == "cleared by the run"
    assert _turns(fake_env)[-1]["model"] == "prov/pref" and "system_id" not in agents.receipts(run)["report"]


async def test_repository_choices_are_checked_when_saved(running_app, fake_env):
    h = await running_app()
    s = (await h.api.get("/api/v1/insights/settings")).json()
    bad = [{**r, "llm": {"daily": {"mode": "agent", "provider": "nope"}}} if i == 0 else r for i, r in enumerate(s["repos"])]
    r = await h.api.put("/api/v1/insights/settings", json={"repos": bad})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    bad = [{**r, "llm": {"daily": {"mode": "agent", "system_id": "no-such-team"}}} if i == 0 else r for i, r in enumerate(s["repos"])]
    assert (await h.api.put("/api/v1/insights/settings", json={"repos": bad})).status_code in (400, 404)
    assert all(r["llm"] == {} for r in (await h.api.get("/api/v1/insights/settings")).json()["repos"])  # nothing saved
    ok = [{**r, "llm": {"daily": {"mode": "agent", "provider": "opencode"}}} if i == 0 else r for i, r in enumerate(s["repos"])]
    assert (await h.api.put("/api/v1/insights/settings", json={"repos": ok})).status_code == 200


async def test_kept_partial_answers_belong_to_their_configuration(running_app, tmp_path, fake_env):
    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    st.save(h.ctx, {"data_dir": str(tmp_path / "ins"), "llm": {"daily": {"mode": "agent", "provider": "opencode", "model": "prov/a"}}})
    _reply(fake_env, "A", "B")
    j: dict = {}
    assert await _in_job(j, llm._kept(h.ctx, "daily", "the same part", [])) == "A"
    st.save(h.ctx, {"llm": {"daily": {"mode": "agent", "provider": "opencode", "model": "prov/b"}}})
    assert await _in_job(j, llm._kept(h.ctx, "daily", "the same part", [])) == "B"  # another model: asked again
    n = len(_turns(fake_env))
    st.save(h.ctx, {"llm": {"daily": {"mode": "agent", "provider": "opencode", "model": "prov/a"}}})
    j2: dict = {}
    assert await _in_job(j2, llm._kept(h.ctx, "daily", "the same part", [])) == "A"  # prov/a's answer, kept
    assert len(_turns(fake_env)) == n and agents.receipts(j2)["daily"]["model"] == "prov/a"


async def _daily_setup(running_app, tmp_path, fake_env):
    from test_insights import make, proj_nodes

    h, gh, _ = await make(running_app, tmp_path, proj_nodes())
    h.ctx.extra.pop("insights_llm")
    await _pref(h.api, "analysis", {"provider": "opencode", "model": "prov/day"})
    await _pref(h.api, "background", {"provider": "opencode", "model": "prov/night"})
    st.save(h.ctx, {"llm": {t: {"mode": "agent"} for t in ("daily", "terms", "check")}})
    return h, gh


async def test_daily_receipts_are_per_day_and_cleared_when_made_without_a_model(running_app, tmp_path, fake_env):
    from backend.app.insights import pipeline as pl
    from backend.app.insights import store

    h, gh = await _daily_setup(running_app, tmp_path, fake_env)
    j = pl.new_job("daily", "acme/proj", agent_action={"model": "prov/once"})
    with agents.scope(j):
        await pl.daily_summary(h.ctx, "acme/proj", "2026-11-03", j)
        await pl.daily_summary(h.ctx, "acme/proj", "2026-10-20", j)  # a quiet day: no model
    busy = store.daily(h.ctx, "acme/proj", "2026-11-03")["path"]
    quiet = store.daily(h.ctx, "acme/proj", "2026-10-20")["path"]
    assert store.read_agents(busy)["daily"]["model"] == "prov/once"
    assert store.read_agents(quiet) is None  # not the job's receipts of the other day
    assert agents.receipts(j)["daily"]["model"] == "prov/once"
    # made again without a model (nothing left that day): its receipt is gone too
    gh.nodes = {}
    for f in (tmp_path / "insights").rglob("2026-11-03.json"):
        f.unlink()
    with agents.scope(pl.new_job("daily", "acme/proj")):
        await pl.daily_summary(h.ctx, "acme/proj", "2026-11-03", None, force=True)
    again = store.daily(h.ctx, "acme/proj", "2026-11-03")["path"]
    assert "No notable activity" in store.body(again) and store.read_agents(again) is None
    r = (await h.api.get("/api/v1/insights/file", params={"path": again})).json()
    assert r["agent_configs"] is None


async def test_the_scheduled_daily_run_uses_the_background_preferences(running_app, tmp_path, fake_env):
    import datetime as dt

    from backend.app.insights import pipeline as pl
    from backend.app.insights import scheduler, store

    h, _ = await _daily_setup(running_app, tmp_path, fake_env)
    st.save(h.ctx, {"repos": [{"repo": "acme/proj", "highlights": False, "schedule": {"enabled": True, "time": "05:35"}}],
                    "llm": {"daily": {"mode": "agent", "system_id": "", "model": "prov/task-own"}}})
    late = dt.datetime(2026, 11, 3, 22, 0, tzinfo=dt.timezone.utc)
    assert await scheduler.tick(h.ctx, late) == ["acme/proj"]
    started = pl.jobs("acme/proj")
    assert len(started) == 1 and started[0]["scheduled"]
    j = await _until_done(started[0])
    assert j["status"] == "done", j
    assert _job_context(h.ctx)["_agent_feature"] == "background"
    assert {t["model"] for t in _turns(fake_env)} == {"prov/task-own"}  # the task's own model, on Background tasks
    md = store.daily(h.ctx, "acme/proj", "2026-11-02")["path"]
    got = store.read_agents(md)["daily"]
    assert got["feature"] == "background" and got["model"] == "prov/task-own" and "system_id" not in got
    # without a model of its own, the schedule's work takes the Background tasks model
    st.save(h.ctx, {"llm": {"daily": {"mode": "agent"}}})
    j2 = pl.new_job("daily", "acme/proj", scheduled=True)
    with agents.scope(j2):
        await pl.daily_summary(h.ctx, "acme/proj", "2026-11-03", j2)
    assert _turns(fake_env)[-1]["model"] == "prov/night" and agents.receipts(j2)["daily"]["feature"] == "background"


def test_daily_summary_receipts_are_kept_beside_it(tmp_path):
    from backend.app.insights import store

    md = tmp_path / "summary_a_b_0D_2026-11-04_23-59-59.md"
    md.write_text("Summary of a/b from 2026-11-04 00-00-00 to 2026-11-04 23-59-59:\n\nx\n")
    store.write_agents(md, {"daily": {"mode": "agent", "provider": "opencode"}})
    assert store.read_agents(md) == {"daily": {"mode": "agent", "provider": "opencode"}}
    assert [r["name"] for r in store._scan(tmp_path, "summary")] == [md.name]  # not taken for a summary


async def test_ai_radars_scheduled_digest_and_report_use_the_background_preferences(running_app, tmp_path, fake_env):
    import datetime as dt

    from backend.app.radar import reports as rp
    from backend.app.radar import scheduler
    from backend.app.radar import settings as rst
    from backend.app.radar import store as rstore
    from backend.app.insights import pipeline as pl
    from test_radar import ago, make, web_for

    h, web, _, _ = await make(running_app, tmp_path)
    h.ctx.extra.pop("insights_llm")
    web_for(web, [("Recent post", "https://lab.example/p/1", ago(1), "Recent.")])
    await _pref(h.api, "analysis", {"provider": "opencode", "model": "prov/day"})
    await _pref(h.api, "background", {"provider": "opencode", "model": "prov/night"})
    rst.save(h.ctx, {"llm": {"mode": "agent"}, "schedule": {"enabled": True, "time": "09:00", "reports": {"quarter": True}}})
    rstore.save_digest(h.ctx, "daily", "2026-11-25", "# old\n\n- 🆕 **Old trick**: x", {"items": 1, "topics": []})
    later = dt.datetime(2026, 11, 30, 2, 0, tzinfo=dt.timezone.utc)
    j = await _until_done(pl.job(scheduler.tick(h.ctx, later)))
    assert j["status"] == "done", j
    assert j["background"] and agents.receipts(j)["AI Radar daily digest"]["feature"] == "background"
    assert agents.receipts(j)["AI Radar daily digest"]["model"] == "prov/night"
    shown = (await h.api.get(f"/api/v1/radar/jobs/{j['id']}")).json()["agent_configs"]  # the job's receipt as shown
    assert shown["AI Radar daily digest"]["model"] == "prov/night"
    day = j["result"]["daily"]["day"]  # (the digest's day: what was fetched, by the real clock)
    r = await h.api.get(f"/api/v1/radar/digests/daily/{day}")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["agent_configs"]["AI Radar daily digest"]["model"] == "prov/night"
    j = await _until_done(pl.job(scheduler.tick(h.ctx, later)))  # the week's report, by the schedule
    assert j["status"] == "done", j
    m = rp.reports(h.ctx)[0]
    assert m["scheduled"] and m["agent_configs"]["AI Radar report"]["feature"] == "background"
    assert {t["model"] for t in _turns(fake_env)} == {"prov/night"}


async def test_a_new_model_drops_the_reasoning_level_of_the_old_one(running_app, fake_env):
    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    st.save(h.ctx, {"llm": {"report": {"mode": "agent", "provider": "opencode", "model": "prov/a", "variant": "high"}}})
    with agents.scope({}):
        assert agents.plan(h.ctx, st.task_cfg(h.ctx, "report"))["variant"] == "high"
    with agents.scope({"agent_action": {"model": "prov/b"}}):  # the run's model: the task's level was for prov/a
        eff = agents.plan(h.ctx, st.task_cfg(h.ctx, "report"))
    assert eff["model"] == "prov/b" and not eff.get("variant")
    with agents.scope({"agent_action": {"model": "prov/b", "variant": "low"}}):  # unless the run gives its own
        assert agents.plan(h.ctx, st.task_cfg(h.ctx, "report"))["variant"] == "low"
    with agents.scope({"agent_action": {"model": "prov/a"}}):  # the same model: its level stays
        assert agents.plan(h.ctx, st.task_cfg(h.ctx, "report"))["variant"] == "high"
    assert agents.overlay({"provider": "x", "model": "m", "variant": "v"}, {"model": "n"}) == {"provider": "x", "model": "n"}
    assert agents.overlay({"provider": "x", "model": "m", "variant": "v"}, {"model": "n", "variant": ""}) == {"provider": "x", "model": "n", "variant": ""}


async def test_a_teams_partial_answers_are_not_kept(running_app, tmp_path, fake_env):
    from test_agent_systems import agent, design

    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    team = await design(h.api, {"name": "T", "entry": "lead", "agents": [agent("lead")], "edges": []})
    st.save(h.ctx, {"data_dir": str(tmp_path / "ins"), "llm": {"daily": {"mode": "agent", "provider": "opencode", "system_id": team["id"]}}})
    _reply(fake_env, "first", "after the team was edited")
    assert await _in_job({}, llm._kept(h.ctx, "daily", "the same part", [])) == "first"
    # (the team may be edited in the Studio meanwhile: its agents, prompts, edges are not in the configuration)
    assert await _in_job({}, llm._kept(h.ctx, "daily", "the same part", [])) == "after the team was edited"
    assert not list((tmp_path / "ins" / "parts").glob("*.md"))
    assert not agents.cacheable({"system_id": team["id"]}) and agents.cacheable({"provider": "opencode"}) and agents.cacheable(None)


async def test_malformed_task_choices_are_refused_not_coerced(running_app, fake_env):
    h = await running_app()
    before = (await h.api.get("/api/v1/insights/settings")).json()
    bad = [
        {"llm": {"report": {"mode": "agent", "model": 5}}},
        {"llm": {"report": {"mode": "agent", "system_id": ["t"]}}},
        {"llm": {"report": {"mode": "agent", "instructions": {"x": 1}}}},
        {"llm": {"report": {"mode": "agent", "provider": True}}},
        {"llm": {"report": {"mode": "agent", "model": "m" * 301}}},
        {"llm": {"report": "agent"}},
        {"llm": {"report": {"mode": ["agent"]}}},
    ]
    for patch in bad:
        r = await h.api.put("/api/v1/insights/settings", json=patch)
        assert r.status_code == 400 and r.json()["error"]["code"] in ("INVALID_AGENT_CONFIG", "INVALID_MODE"), (patch, r.text)
    rows = before["repos"]
    for own in ({"daily": {"mode": "agent", "model": 7}}, {"daily": "api"}, ["daily"]):
        r = await h.api.put("/api/v1/insights/settings", json={"repos": [{**rows[0], "llm": own}, *rows[1:]]})
        assert r.status_code == 400, (own, r.text)
    after = (await h.api.get("/api/v1/insights/settings")).json()
    assert after["llm"] == before["llm"] and [r["llm"] for r in after["repos"]] == [r["llm"] for r in rows]  # nothing saved
    # what is saved is what was checked: "" kept, None as the preferences say, instructions as written
    ok = await h.api.put("/api/v1/insights/settings", json={"llm": {"report": {"mode": "agent", "provider": " opencode ", "model": "",
                                                                              "instructions": "  Cite.\n"}}})
    assert ok.status_code == 200
    assert ok.json()["llm"]["report"] == {"mode": "agent", "provider": "opencode", "model": "", "variant": None, "system_id": None,
                                         "instructions": "  Cite.\n"}
    # AI Radar's choice too
    r = await h.api.put("/api/v1/radar/settings", json={"llm": {"mode": "agent", "model": 5}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_AGENT_CONFIG"
    r = await h.api.put("/api/v1/radar/settings", json={"llm": {"mode": "agent", "provider": "nope"}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    assert (await h.api.get("/api/v1/radar/settings")).json()["llm"]["mode"] == "api"


async def test_a_teams_incomplete_daily_answer_is_asked_again_not_a_crash(running_app, tmp_path, fake_env):
    from backend.app.errors import ApiError
    from test_agent_systems import agent, design

    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    team = await design(h.api, {"name": "T", "entry": "lead", "agents": [agent("lead")], "edges": []})
    st.save(h.ctx, {"data_dir": str(tmp_path / "ins"), "llm": {"daily": {"mode": "agent", "provider": "opencode", "system_id": team["id"]}}})
    urls = ["https://github.com/acme/proj/issues/1", "https://github.com/acme/proj/pull/2"]
    texts = [f"- item {u}" for u in urls]
    # the team's first answer leaves one item out (its answers are not kept: nothing to remove), then each half is whole
    _reply(fake_env, f"- one {urls[0]}", f"- one {urls[0]}", f"- two {urls[1]}")
    n = len(_turns(fake_env))
    out = await _in_job({}, llm.summarize(h.ctx, "daily", texts, "Summarize.", item_urls=urls))
    assert urls[0] in out and urls[1] in out and len(_turns(fake_env)) == n + 3
    assert not list((tmp_path / "ins" / "parts").glob("*.md"))
    # still left out after the retries: the incomplete summary's error, not an IndexError
    _reply(fake_env, "nothing", "nothing", "nothing")
    try:
        await _in_job({}, llm.summarize(h.ctx, "daily", texts[:1], "Summarize.", item_urls=urls[:1]))
    except ApiError as exc:
        assert exc.code == "INCOMPLETE_SUMMARY"
    else:
        raise AssertionError("an incomplete summary was accepted")


async def test_an_incomplete_kept_answer_is_removed_but_not_another(running_app, tmp_path, fake_env):
    h = await running_app()
    h.ctx.extra.pop("insights_llm", None)
    st.save(h.ctx, {"data_dir": str(tmp_path / "ins"), "llm": {"daily": {"mode": "agent", "provider": "opencode"}}})
    urls = ["https://github.com/acme/proj/issues/1", "https://github.com/acme/proj/pull/2"]
    _reply(fake_env, f"- one {urls[0]}", f"- one {urls[0]}", f"- two {urls[1]}")
    out = await _in_job({}, llm.summarize(h.ctx, "daily", [f"- item {u}" for u in urls], "Summarize.", item_urls=urls))
    assert urls[0] in out and urls[1] in out
    assert not list((tmp_path / "ins" / "parts").glob("*.md"))  # (the clipped answer gone; the whole ones once used)
