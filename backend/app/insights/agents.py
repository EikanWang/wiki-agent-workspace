"""Who answers a Repo Insights / AI Radar task that runs on the app's agent: the agent preferences (agent_prefs) of
the feature — "analysis" for work a person starts (it may be answered by an agent team), "background" for the
schedule's work (one agent) — under the task's own choice in the settings (repository, then settings), under the
run's own choice (`agent_config` of the request that started it). A task set to the model endpoint ("api") keeps it:
preferences never replace an endpoint, API key or model set in Repo Insights ⚙, and a run's own choice is the only
thing that moves an endpoint task to the agent.

`scope(j)` (entered by pipeline.start for each Insights / Radar job) carries the job's feature and own choice to the
model requests made inside it, and collects in j["agent_configs"] (task → configuration) what each task actually
ran with: shown as the receipt of the job and kept with the summaries, digests and reports it writes."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
from pathlib import Path
from typing import Any

from ..errors import ApiError

ANALYSIS, BACKGROUND = "analysis", "background"
CHOICE = ("provider", "model", "variant", "system_id", "instructions")
TEAM = ("team_provider", "team_model", "team_variant")  # a team's per-run overrides ("" model / level: cleared)
LIMITS = {"provider": 40, "model": 300, "variant": 40, "system_id": 96, "instructions": 20_000}
TURN_TIMEOUT = 1800.0  # one task's agent turn (or team run)
ORIGIN = "insights"  # sessions of these turns: hidden from session pickers

_RUN: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("insights_agent_run", default=None)


def task_model(task: str, v: Any) -> dict[str, Any]:
    """A valid task choice {mode, provider, model, variant, system_id, instructions}; a malformed one is refused (400),
    never coerced: not an object, a bad mode, a field that is not a string or too long. None: the agent preferences
    say; "": cleared on purpose (no team, the agent's default model, no instructions …)."""
    if not isinstance(v, dict):
        raise ApiError(400, "INVALID_AGENT_CONFIG", f"{task}: the task's model is an object {{mode, provider, model, …}}")
    mode = v.get("mode", "api")
    if not isinstance(mode, str) or mode not in ("api", "agent"):
        raise ApiError(400, "INVALID_MODE", f"{task}: mode is api or agent")
    out: dict[str, Any] = {"mode": mode}
    for k in CHOICE:
        x = v.get(k)
        if x is None:
            out[k] = None
            continue
        if not isinstance(x, str):
            raise ApiError(400, "INVALID_AGENT_CONFIG", f"{task}: {k} is a string (or null: as the agent preferences say)")
        x = x if k == "instructions" and x.strip() else x.strip()
        if len(x) > LIMITS[k]:
            raise ApiError(400, "INVALID_AGENT_CONFIG", f"{task}: {k} is longer than {LIMITS[k]} characters")
        out[k] = x
    return out


def choice(cfg: Any) -> dict[str, str]:
    """The fields of an agent choice that are given (a task's choice, a request's `agent_config`): "" is kept, a clear
    of what the preferences would give (agent_prefs.config_dict)."""
    from ..agent_prefs import config_dict

    return {k: v for k, v in config_dict(cfg).items() if k in CHOICE}


def overlay(base: dict[str, str], top: dict[str, str]) -> dict[str, str]:
    """`top` over `base`: a model belongs to the agent it was chosen for, a reasoning level to the model."""
    out = dict(base)
    if "provider" in top and top["provider"] != base.get("provider"):
        out.pop("model", None)
        out.pop("variant", None)
    elif "model" in top and top["model"] != base.get("model"):
        out.pop("variant", None)
    out.update(top)
    return out


# ---------------------------------------------------------------------- the job's scope

@contextlib.contextmanager
def scope(j: dict[str, Any]):
    """The model requests of job `j`: its feature (the schedule's work is background work), its own choice, and
    where the configurations they ran with are kept."""
    used = j.setdefault("agent_configs", {})
    tok = _RUN.set({"feature": BACKGROUND if j.get("scheduled") or j.get("background") else ANALYSIS, "action": choice(j.get("agent_action")), "used": used})
    try:
        yield
    finally:
        _RUN.reset(tok)


@contextlib.contextmanager
def collect():
    """What the model requests made inside it ran with (task → configuration), on their own (one day's summary of a
    job of many days; not those of a collect() inside it); every one is kept with the job's too."""
    run = current()
    mine: dict[str, Any] = {}
    tok = _RUN.set({**run, "used": mine, "job": run.get("job", run["used"])})
    try:
        yield mine
    finally:
        _RUN.reset(tok)


def current() -> dict[str, Any]:
    return _RUN.get() or {"feature": ANALYSIS, "action": {}, "used": {}}


def on_agent(cfg: dict[str, Any] | None) -> bool:
    """The task (`cfg`: its choice) runs on the app's agent in the current job."""
    return (cfg or {}).get("mode") == "agent" or bool(current()["action"])


def endpoint(ctx: Any) -> dict[str, Any]:
    from . import settings as st

    pub = st.llm_public(ctx)
    return {"mode": "api", "model": pub["model"], "base_url": pub["base_url"]}


def plan(ctx: Any, cfg: dict[str, Any] | None) -> dict[str, Any]:
    """The configuration the task will run with (nothing is started): the endpoint, or the agent preferences of the
    job's feature under the task's choice and the job's own choice."""
    run = current()
    if not on_agent(cfg):
        return endpoint(ctx)
    from .. import agent_prefs

    if ctx.providers is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "agents are not available")
    feature = run["feature"]
    action = overlay(choice(cfg) if (cfg or {}).get("mode") == "agent" else {}, run["action"])
    if feature == BACKGROUND:
        action.pop("system_id", None)  # background work is one agent
    eff = dict(agent_prefs.resolve(ctx, feature, action=action or None) or {})
    eff["provider"] = eff.get("provider") or ctx.providers.default_provider()
    if not eff["provider"]:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent configured")
    return {"mode": "agent", "feature": feature, **eff}


def check(ctx: Any, cfg: Any, feature: str = ANALYSIS) -> dict[str, str]:
    """A request's (or a task's) own agent choice, refused now (400) when it cannot run: an unknown or disabled agent,
    a team that does not exist or cannot answer here."""
    c = choice(cfg)
    if feature == BACKGROUND:
        c.pop("system_id", None)
    if c and ctx.providers is not None:
        from .. import agent_prefs

        agent_prefs.resolve(ctx, feature, action=c)
    return c


def validated(ctx: Any, task: str, v: Any) -> dict[str, Any]:
    """A task choice from the settings as it would be saved (task_model: malformed is refused), and, on the agent,
    one that can run (check: refused now, not when the schedule runs it)."""
    m = task_model(task, v)
    if m["mode"] == "agent":
        check(ctx, m)
    return m


def record(task: str, eff: dict[str, Any]) -> None:
    """`eff` as what `task` ran with in the current job (the same object: a turn completes it with what really ran)."""
    run = current()
    run["used"][task] = eff
    if run.get("job") is not None:
        run["job"][task] = eff


def public(eff: dict[str, Any] | None) -> dict[str, Any] | None:
    """A configuration as shown (`agent_config` of a receipt): never a key."""
    if not isinstance(eff, dict):
        return None
    out = {k: v for k, v in eff.items() if k in ("mode", "feature", "base_url", "system_run", "system_name", "team_agents", *CHOICE) and v}
    if eff.get("system_id"):
        out.update({k: eff[k] for k in TEAM if isinstance(eff.get(k), str)})  # ("" model / level: cleared for the team)
    return out


def cacheable(eff: dict[str, Any] | None) -> bool:
    """An answer of `eff` may be kept for the same request: not a team's (its agents, prompts and edges are edited
    in the Studio, not named by the configuration)."""
    return not (eff or {}).get("system_id")


def cache_key(eff: dict[str, Any]) -> str:
    """What an answer depends on besides its prompt: the configuration that writes it (not the feature or the run)."""
    c = public(eff) or {}
    return json.dumps({k: v for k, v in c.items() if k not in ("feature", "system_run", "system_name", "team_agents")}, sort_keys=True)


def receipts(j: dict[str, Any] | None) -> dict[str, Any]:
    return {t: public(c) for t, c in ((j or {}).get("agent_configs") or {}).items()}


# ---------------------------------------------------------------------- running

async def turn(ctx: Any, eff: dict[str, Any], prompt: str, title: str) -> str:
    """One read-only agent turn in a fresh session (hidden from session pickers), or a read-only run of the team
    `system_id` (the job manager dispatches it: the team's checked snapshot with this run's overrides); the final text.
    The job carries the feature, the run's choice and the final configuration (`_agent_effective`); `eff` is completed
    with what really ran (the team's agents, its run)."""
    if ctx.jobs is None or ctx.providers is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "agents are not available")
    from .. import agent_actions, agent_dispatch
    from ..models import Job, JobEvent

    final = {k: v for k, v in eff.items() if (k in CHOICE and v) or (k in TEAM and isinstance(v, str) and eff.get("system_id"))}
    p = agent_actions.Plan(eff.get("feature") or ANALYSIS, current()["action"], final, None, True)
    if final.get("system_id"):
        spec = agent_dispatch.team_spec(ctx, final, read_only=True)
        if spec["kind"] != "system":
            raise ApiError(400, "AGENT_SYSTEM_NOT_HERE", "Studio workflows answer wiki discussions and Wiki chats only")
        p.team_spec = json.loads(json.dumps(spec))
        dflt = ctx.providers.default_provider()
        eff["system_name"] = spec["name"]
        eff["team_agents"] = [{"id": a.get("id"), "name": a.get("name"), "provider": a.get("provider") or dflt,
                               "model": a.get("model"), "variant": a.get("variant")}
                              for _, a in agent_actions.team_agents(spec)]
        if not await agent_actions.available(ctx, final["provider"]):  # (the session is only the run's record)
            for name in ctx.providers.adapters:
                if await agent_actions.available(ctx, name):
                    final = {k: v for k, v in final.items() if k not in ("model", "variant")}
                    final["provider"] = name
                    p.effective = final
                    break
    sess, context = await agent_actions.start_session(ctx, p, title, ORIGIN)
    work = Path(ctx.settings.state_dir) / "insights-work"
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    done: asyncio.Future = asyncio.get_running_loop().create_future()

    async def on_complete(job_id: str) -> None:
        with ctx.db.read() as s:
            job = s.get(Job, job_id)
            ev = s.query(JobEvent).filter_by(job_id=job_id, type="completed").order_by(JobEvent.seq.desc()).first()
            text = (json.loads(ev.payload_json).get("text") or "") if ev else ""
            sysev = s.query(JobEvent).filter_by(job_id=job_id, type="agent_system").first()
            status, msg = (job.status, job.error_message) if job else ("failed", "the job is gone")
            ran = agent_actions.job_config(job)
        if ran and not eff.get("system_id"):
            eff.update({k: v for k, v in ran.items() if k in CHOICE})
        if sysev is not None:
            eff["system_run"] = json.loads(sysev.payload_json).get("run_id")
        if not done.done():
            if status == "completed":
                done.set_result(text)
            else:
                done.set_exception(ApiError(502, "AGENT_SYSTEM_FAILED" if eff.get("system_id") else "AGENT_FAILED",
                                            msg or f"the agent's turn ended: {status}"))

    ctx.jobs.enqueue_turn(session_id=sess.id, thread_id=None, prompt=prompt,
                          context={"_cwd": str(work), "_read_only": True, **context},
                          agent_message_id=None, kind="insights", on_complete=on_complete)
    if not eff.get("system_id"):
        eff.update({k: v for k, v in context["_agent_effective"].items() if k in CHOICE})
    return await asyncio.wait_for(done, TURN_TIMEOUT)
