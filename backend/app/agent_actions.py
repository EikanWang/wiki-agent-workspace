"""The agent of a one-shot action (commit message, document preview, answer rewrite): the agent configuration
chosen for the action (agent_prefs: the action's choice over the user's preferences for the feature) on a fresh
session of its own, and the configuration that actually ran, kept in the job's context for the result's receipt."""

from __future__ import annotations

import json
from typing import Any

from . import agent_prefs
from .deps import AppContext
from .errors import ApiError
from .models import AgentSession, Job


class Plan:
    """The configuration of an action's run, resolved before anything is started."""

    def __init__(self, feature: str, chosen: dict[str, Any], effective: dict[str, Any], base: AgentSession | None,
                 explicit: bool):
        self.feature, self.chosen, self.effective, self.base = feature, chosen, effective, base
        self.explicit = explicit  # a provider / model / reasoning level was chosen for the feature or the action
        self.team_spec: dict[str, Any] | None = None  # the team's checked run snapshot (agent_dispatch.team_spec)

    @property
    def provider(self) -> str:
        return str(self.effective["provider"])


def _layers(ctx: AppContext, feature: str) -> list[dict[str, str]]:
    ls = agent_prefs.layers(ctx, feature, agent_prefs.project_id(ctx) or None, None)
    return [ls["feature"], ls["project"]]


def _usable(ctx: AppContext, cfg: dict[str, str]) -> dict[str, str]:
    """A layer as resolving uses it: a provider that is no longer available drops the layer's agent and model."""
    assert ctx.providers is not None
    p = cfg.get("provider")
    if p and p not in ctx.providers.adapters:
        return {k: v for k, v in cfg.items() if k not in ("provider", "model", "variant")}
    return cfg


def provider_configured(ctx: AppContext, feature: str) -> bool:
    """Whether the feature's or project's preference chooses the agent CLI (a cleared one too: the configured
    default); a provider that is no longer available is not a choice (resolving skips it)."""
    return any("provider" in _usable(ctx, c) for c in _layers(ctx, feature))


def model_chosen(ctx: AppContext, feature: str, chosen: dict[str, Any]) -> bool:
    """Whether the action or the feature's / project's preference chooses (or clears) the agent, model or level."""
    if any(k in chosen for k in ("provider", "model", "variant")):
        return True
    return any(k in _usable(ctx, c) for c in _layers(ctx, feature) for k in ("provider", "model", "variant"))


async def available(ctx: AppContext, provider: str | None) -> bool:
    assert ctx.providers is not None
    if not provider or provider not in ctx.providers.adapters:
        return False
    return bool((await ctx.providers.capabilities(provider)).available)


async def plan(ctx: AppContext, feature: str, *, base: AgentSession | None = None, action: Any = None,
               check=None, session_id: str | None = None) -> Plan:
    """The configuration resolved for `feature` (agent_prefs: the action's own choice over the preferences);
    `check(provider, effective)` may refuse it; what it returns (a team's checked run spec) is kept for the run. With `session_id` (a session whose agent the action runs with) that
    session's agent wins over the preferences. A team's run keeps its session only as a record: the session is on the
    resolved agent when it is available, else on any available one (a team does not need the default agent)."""
    assert ctx.providers is not None
    chosen = agent_prefs.config_dict(action) if action is not None else {}
    eff = dict(agent_prefs.resolve(ctx, feature, session_id=session_id, action=chosen or None) or {})
    provider = eff.get("provider") or ctx.providers.default_provider()
    if eff.get("system_id") and not await available(ctx, provider):
        for name in ctx.providers.adapters:
            if await available(ctx, name):
                provider = name
                eff.pop("model", None)
                eff.pop("variant", None)
                break
    if not provider:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
    eff["provider"] = provider
    out = Plan(feature, chosen, eff, base, model_chosen(ctx, feature, chosen) or session_id is not None)
    if check is not None:
        spec = await check(provider, eff)
        out.team_spec = spec if isinstance(spec, dict) else None
    return out


async def start_session(ctx: AppContext, p: Plan, title: str, origin: str) -> tuple[AgentSession, dict[str, Any]]:
    """A new session (origin `origin`) on the plan's configuration, and the job context that tells the run what it is:
    the feature, the action's own choice and the final configuration (which wins, as the session actually has it).
    With nothing chosen for the model, the session `base` (of the same provider) gives it; otherwise the resolved
    model / variant are used, also when cleared (the provider's default)."""
    from . import agent_dispatch
    from .sessions import SessionService

    if p.team_spec is not None and not agent_dispatch.spec_ok(p.team_spec):  # (changed or expired: never run unchecked)
        raise ApiError(409, "TEAM_SPEC_INVALID", "the team checked for this run is no longer valid; start it again")
    svc = SessionService(ctx)
    sess = await svc.create_for_provider(p.provider, title, inherit_from=p.base)
    eff = p.effective
    if p.explicit or p.base is None or p.base.provider != p.provider:
        sess = svc.set_model(sess.id, eff.get("model"), eff.get("variant"))
    else:
        sess = svc.set_model(sess.id, p.base.model, p.base.variant)
    with ctx.db.write() as s:
        row = s.get(AgentSession, sess.id)
        if row is not None:
            row.origin = origin
    eff = {**eff, "model": sess.model, "variant": sess.variant}
    context: dict[str, Any] = {"_agent_feature": p.feature, "_agent_action": p.chosen, "_agent_new": True, "_agent_effective": eff}
    if p.team_spec is not None:
        context[agent_dispatch.SPEC_TAG] = p.team_spec  # (the run uses this snapshot: not prepared again after the plan)
        context[agent_dispatch.SPEC_REQUIRED_TAG] = True
    return sess, context


async def fresh_session(ctx: AppContext, feature: str, title: str, origin: str, *, base: AgentSession | None = None,
                        action: Any = None, check=None, session_id: str | None = None) -> tuple[AgentSession, dict[str, Any]]:
    p = await plan(ctx, feature, base=base, action=action, check=check, session_id=session_id)
    return await start_session(ctx, p, title, origin)


def on_session(ctx: AppContext, feature: str, sess: AgentSession, action: Any = None) -> dict[str, Any]:
    """The job context of an action run in an existing session: the session's agent and model unless the action or
    the session's preference changes them (the job runner then runs that turn alone, leaving the session as it is)."""
    chosen = agent_prefs.config_dict(action) if action is not None else {}
    eff = dict(agent_prefs.resolve(ctx, feature, session_id=sess.id, action=chosen or None) or {})
    eff.setdefault("provider", sess.provider)
    return {"_agent_feature": feature, "_agent_action": chosen, "_agent_effective": eff}


def team_spec(ctx: AppContext, eff: dict[str, Any]) -> dict[str, Any] | None:
    """The checked run spec of the configuration's team (agent_dispatch.team_spec: its snapshot with this run's
    overrides; JSON, kept in the job's context), None without a team. Raises ApiError when the team cannot run."""
    if not eff.get("system_id"):
        return None
    from . import agent_dispatch

    spec = agent_dispatch.team_spec(ctx, eff)
    if spec["kind"] != "system":
        raise ApiError(400, "AGENT_SYSTEM_NOT_HERE", "Studio workflows answer wiki discussions and Wiki chats only")
    return json.loads(json.dumps(spec))  # (agent_dispatch.team_spec freezes the default agent of members naming none)


def team_agents(spec: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """(path, agent) of every agent of a team run spec, modules included; [] without one."""
    if not spec:
        return []
    from . import agent_systems

    return list(agent_systems.walk(spec["tree"]))


def job_config(job: Job | None) -> dict[str, Any] | None:
    """The agent configuration a job ran with (stored by the job runner; else the one it was started with)."""
    if job is None:
        return None
    try:
        c = json.loads(job.context_json or "{}")
    except ValueError:
        return None
    out = c.get("agent_config") or c.get("_agent_effective")
    return out if isinstance(out, dict) else None
