"""Agent preferences: which agent CLI, model, reasoning level, team and extra instructions each agent task uses.

A preference is a partial `AgentConfig` (provider, model, variant, system_id, instructions) kept in four layers, from
weakest to strongest:

* **global**: every task. Its provider / model / variant are the app's default agent (kv `agent_defaults`, the same
  value as `/agent-defaults`), its team and instructions are kept in kv `agent_prefs`.
* **feature**: one task (`FEATURES`), kv `agent_prefs` → `features`.
* **project**: one task in one project (a `workspaces.id` by default), kv `agent_prefs:project:<project>`.
* **session**: one task in one session, kv `agent_prefs:session:<session id>`.

`resolve` merges them. A field missing from a layer keeps the weaker value; an empty string clears it. A model and
reasoning level always belong to the provider of the layer that set them: a stronger layer that names another provider
(or clears it) drops them, so a model id never reaches another agent CLI. An existing agent session's provider / model
/ variant win over the global, feature and project layers (a session whose model was reset keeps the provider's
default); only the session layer and the action's own choice change them. A team (`system_id`) is only used on the
tasks that can run one (`systems` in `FEATURES`), Studio workflows (`studio:…`) only in wiki discussions and chats.
Responses also carry `agent_session`: the existing session's own provider / model / variant (`""`: its provider's
default; null: no such agent session), what the session layer's overrides are applied over, so an editor can show it
whatever the saved session layer says.

Settings that became unavailable (a disabled provider, a deleted team or Studio workflow) are skipped when resolving;
in a request's action they are refused. A new model drops the weaker reasoning level unless the same layer sets one.

With a team, the effective configuration also has `team_provider` / `team_model` / `team_variant` (read by
`agent_dispatch.team_spec`, shown in `effective` / `sources`; never for a Studio workflow, which has no members to
override): the overrides for the team's agents, merged only from
the layers at or above the one that chose the team (a model or reasoning level only with the provider it is for). With
a `team_provider`, `team_model` / `team_variant` may be "": cleared explicitly (a layer's empty model / level, or the
level a new team model drops), so every agent of the team uses the provider's default rather than its own; a missing
key means not overridden (each agent keeps its own). Every other field of the effective configuration is non-empty. The global provider / model / variant (the app's default agent)
and an existing session's own agent never reach a team's agents, which otherwise keep their own (a team of several
agent CLIs stays one). The plain provider / model / variant are resolved as without a team.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request
from .kv import kv_get, kv_put

router = APIRouter()

FIELDS = ("provider", "model", "variant", "system_id", "instructions")
GLOBAL = "*"
# id → (label, may be answered by a team)
FEATURES: dict[str, tuple[str, bool]] = {
    "discussion": ("Wiki discussions", True),
    "chat": ("Wiki chats", True),
    "local": ("Local chats", True),
    "machine": ("Machine chats", True),
    "review": ("Pull request reviews", True),
    "development": ("Development", False),
    "root_cause": ("Root cause analysis", False),
    "diff": ("Diff explanations", True),
    "commit": ("Commit messages", True),
    "preview": ("Edit previews", True),
    "rendering": ("Renderings", True),
    "learning": ("Review learning", False),
    "analysis": ("Analysis", True),
    "background": ("Background tasks", False),
    "studio": ("Agent Studio", False),
}
STUDIO_FEATURES = ("discussion", "chat")  # Studio workflows answer wiki discussions and Wiki chats only
SCOPES = ("global", "feature", "project", "session")
KEY = "agent_prefs"
DEFAULTS_KEY = "agent_defaults"
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,199}$")
_LOCK = threading.Lock()


class AgentConfig(BaseModel):
    """A partial agent configuration: a field left out (or null) is inherited, an empty string clears it."""

    model_config = ConfigDict(extra="forbid")
    provider: str | None = Field(None, max_length=40)
    model: str | None = Field(None, max_length=300)
    variant: str | None = Field(None, max_length=40)
    system_id: str | None = Field(None, max_length=96)
    instructions: str | None = Field(None, max_length=20_000)


class PrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature: str = Field(max_length=40)
    project: str | None = Field(None, max_length=200)
    session_id: str | None = Field(None, max_length=200)
    scope: Literal["global", "feature", "project", "session"]
    config: AgentConfig = Field(default_factory=AgentConfig)


def config_dict(obj: Any) -> dict[str, str]:
    """The fields set in an AgentConfig (or a dict of its fields), without unset or None ones ("" is kept: a clear)."""
    if obj is None:
        return {}
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(exclude_unset=True, exclude_none=True)
    if not isinstance(obj, dict):
        return {}
    return {k: v.strip() if k != "instructions" else v for k, v in obj.items()
            if k in FIELDS and isinstance(v, str)}


def project_id(ctx: AppContext) -> str:
    """The default project of preferences: the active workspace (wiki folder) of the request."""
    return ctx.workspace_id or ""


# ---------------------------------------------------------------------------------------------- storage

def _feature(feature: str) -> str:
    if feature != GLOBAL and feature not in FEATURES:
        raise bad_request(f"unknown agent feature '{feature}'", "INVALID_FEATURE")
    return feature


def _ident(value: str | None, what: str) -> str | None:
    value = (value or "").strip() or None
    if value is not None and not ID_RE.match(value):
        raise bad_request(f"invalid {what}", "INVALID_PREFERENCE_SCOPE")
    return value


def _store(ctx: AppContext) -> dict[str, Any]:
    v = kv_get(ctx, KEY, {})
    return v if isinstance(v, dict) else {}


def _map(ctx: AppContext, key: str) -> dict[str, Any]:
    v = kv_get(ctx, key, {})
    return v if isinstance(v, dict) else {}


def _global_layer(ctx: AppContext) -> dict[str, str]:
    d = (ctx.providers.defaults if ctx.providers is not None else None) or kv_get(ctx, DEFAULTS_KEY, {}) or {}
    out = {k: d[k] for k in ("provider", "model", "variant") if isinstance(d.get(k), str) and d[k]}
    out.update({k: v for k, v in config_dict(_store(ctx).get("global")).items() if v and k in ("system_id", "instructions")})
    return out


def layers(ctx: AppContext, feature: str, project: str | None, session_id: str | None) -> dict[str, dict[str, str]]:
    """The raw partial configs of the four layers for one feature."""
    out = {"global": _global_layer(ctx), "feature": {}, "project": {}, "session": {}}
    if feature == GLOBAL:
        return out
    out["feature"] = config_dict((_store(ctx).get("features") or {}).get(feature))
    if project:
        out["project"] = config_dict(_map(ctx, f"{KEY}:project:{project}").get(feature))
    if session_id:
        out["session"] = config_dict(_map(ctx, f"{KEY}:session:{session_id}").get(feature))
    return out


def studio_exists(ctx: AppContext, sid: str) -> bool:
    """Whether `studio:<store>:<definition>` is a Studio workflow that can answer discussions now."""
    parts = sid.split(":")
    if len(parts) != 3 or not all(parts):
        return False
    try:
        from .studio import discussions
        from .studio.routes import _host

        host = _host(ctx, parts[1])
        return any(c.id == sid for c in host.session.read(discussions.choices, host.path.stem))
    except Exception:  # no such store, an unusable one, …: not available
        return False


def _system_ok(ctx: AppContext, feature: str, sid: str) -> str | None:
    """Why the team `sid` cannot answer `feature` (None: it can; GLOBAL: it exists)."""
    studio = sid.startswith("studio:")
    if studio:
        if not studio_exists(ctx, sid):
            return "AGENT_SYSTEM_NOT_FOUND"
    else:
        from .agent_systems import systems

        if sid not in systems(ctx):
            return "AGENT_SYSTEM_NOT_FOUND"
    if feature == GLOBAL:
        return None
    if not FEATURES[feature][1] or (studio and feature not in STUDIO_FEATURES):
        return "AGENT_SYSTEM_NOT_HERE"
    return None


def _validate(ctx: AppContext, feature: str, scope: str, cfg: dict[str, str]) -> dict[str, str]:
    from .sessions import clean_model

    assert ctx.providers is not None
    provider = cfg.get("provider")
    if provider and provider not in ctx.providers.adapters:
        raise bad_request(f"unknown or disabled provider '{provider}'", "PROVIDER_UNAVAILABLE")
    if (cfg.get("model") or cfg.get("variant")) and not provider:
        # a model id is provider-specific: it is only kept together with the provider it was chosen for
        raise bad_request("a model or reasoning level needs the provider it is for", "MODEL_NEEDS_PROVIDER")
    if "model" in cfg or "variant" in cfg:
        model, variant = clean_model(cfg.get("model"), cfg.get("variant"))
        for k, v in (("model", model), ("variant", variant)):
            if k in cfg:
                cfg[k] = v or ""
    sid = cfg.get("system_id")
    if sid:
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$", sid):
            raise bad_request("invalid agent system id", "AGENT_SYSTEM_NOT_FOUND")
        # a global team is kept for every feature but only used on those it can answer
        why = _system_ok(ctx, GLOBAL if scope == "global" else feature, sid)
        if why:
            raise bad_request("no such agent system" if why == "AGENT_SYSTEM_NOT_FOUND"
                              else f"an agent system cannot answer {FEATURES[feature][0].lower()}", why)
    if scope == "global":  # nothing below the global layer to clear: an empty value is simply no value
        cfg = {k: v for k, v in cfg.items() if v}
    return cfg


def save_layer(ctx: AppContext, feature: str, scope: str, cfg: dict[str, str], *, project: str | None = None,
               session_id: str | None = None) -> None:
    """Replace one layer (an empty config removes it)."""
    assert ctx.providers is not None
    with _LOCK:
        if scope == "global":
            value = {k: cfg.get(k) or None for k in ("provider", "model", "variant")}
            kv_put(ctx, DEFAULTS_KEY, value)
            ctx.providers.defaults = value
            store = _store(ctx)
            rest = {k: v for k, v in cfg.items() if k in ("system_id", "instructions") and v}
            if rest:
                store["global"] = rest
            else:
                store.pop("global", None)
            kv_put(ctx, KEY, store)
            return
        if scope == "feature":
            store = _store(ctx)
            feats = store.get("features") if isinstance(store.get("features"), dict) else {}
            _set(feats, feature, cfg)
            store["features"] = feats
            kv_put(ctx, KEY, store)
            return
        key = f"{KEY}:project:{project}" if scope == "project" else f"{KEY}:session:{session_id}"
        m = _map(ctx, key)
        _set(m, feature, cfg)
        kv_put(ctx, key, m)


def _set(m: dict[str, Any], feature: str, cfg: dict[str, str]) -> None:
    if cfg:
        m[feature] = cfg
    else:
        m.pop(feature, None)


# ---------------------------------------------------------------------------------------------- resolving

def _agent_session(ctx: AppContext, session_id: str | None):
    if not session_id:
        return None
    from .models import AgentSession

    with ctx.db.read() as s:
        return s.get(AgentSession, session_id)


def _apply_model(eff: dict[str, str], src: dict[str, str], name: str, cfg: dict[str, Any], *, whole: bool = False,
                 fallback: str | None = None, prefix: str = "", clears: bool = False) -> None:
    """Apply a layer's provider / model / variant to `eff`: another (or a cleared) provider drops the weaker model and
    reasoning level, another model the weaker reasoning level (it was chosen for that model). `whole`: the layer sets
    all three (an existing session: an unset model is its provider's default). `fallback`: the provider a cleared
    provider falls back to. `clears` (the team's overrides): a model or level the layer clears, and the level a new
    model drops, are kept as "" (cleared, not inherited)."""
    P, M, V = prefix + "provider", prefix + "model", prefix + "variant"

    def put(k: str, v: str | None, by: str = name, clear: bool = False) -> None:
        if v or (clear and clears):
            eff[k], src[k] = v or "", by
        else:
            eff.pop(k, None)
            src.pop(k, None)

    if "provider" in cfg:
        p = cfg["provider"] or None
        if p != eff.get(P) or whole:
            put(M, None)
            put(V, None)
        if p:
            put(P, p)
        elif fallback:
            put(P, fallback, "configured")
        else:
            put(P, None)
    if "model" in cfg:
        m = cfg["model"] or None
        if m != (eff.get(M) or None) and "variant" not in cfg:
            put(V, None, clear=True)
        put(M, m, clear=True)
    if "variant" in cfg:
        put(V, cfg["variant"] or None, clear=True)


def _merge(ctx: AppContext, feature: str, steps: list[tuple[str, dict[str, Any]]], *, strict_last: bool = False
           ) -> tuple[dict[str, str], dict[str, str]]:
    assert ctx.providers is not None
    eff: dict[str, str] = {}
    src: dict[str, str] = {}
    configured = ctx.settings.default_provider
    configured = configured if configured and configured in ctx.providers.adapters else None
    if configured:
        eff["provider"], src["provider"] = configured, "configured"
    usable: list[tuple[str, dict[str, Any], str | None]] = []
    team_at: int | None = None  # the step that chose the effective team
    for i, (name, cfg) in enumerate(steps):
        strict = strict_last and i == len(steps) - 1
        p = cfg.get("provider")
        if p and p not in ctx.providers.adapters:
            if strict:
                raise bad_request(f"unknown or disabled provider '{p}'", "PROVIDER_UNAVAILABLE")
            cfg = {k: v for k, v in cfg.items() if k not in ("provider", "model", "variant")}  # unavailable now
        elif "provider" in cfg and not p:  # a cleared provider: no model / reasoning level can be meant for it
            cfg = {k: v for k, v in cfg.items() if k not in ("model", "variant") or not v}
        _apply_model(eff, src, name, cfg, whole=name == "agent_session", fallback=configured)
        usable.append((name, cfg, eff.get("provider")))  # (the provider its model / variant are for)
        if "system_id" in cfg:
            sid = cfg["system_id"]
            why = _system_ok(ctx, feature, sid) if sid else None
            if why and strict:
                raise bad_request("this agent system cannot answer here" if why == "AGENT_SYSTEM_NOT_HERE"
                                  else "no such agent system", why)
            if not why:  # a global team only on the tasks it can answer; a deleted team is skipped
                team_at = i if sid else None  # (the layer `sources` names for the team)
                if sid:
                    eff["system_id"], src["system_id"] = sid, name
                else:
                    eff.pop("system_id", None)
                    src.pop("system_id", None)
        if "instructions" in cfg:
            if cfg["instructions"]:
                eff["instructions"], src["instructions"] = cfg["instructions"], name
            else:
                eff.pop("instructions", None)
                src.pop("instructions", None)
    if team_at is not None and not eff["system_id"].startswith("studio:"):  # (a Studio workflow has no members to override)
        # the team's agents keep their own agent and model, except for what is explicitly chosen at or above the layer
        # that chose the team; never the app's default agent (global) nor an existing session's own model
        for name, cfg, bound in usable[team_at:]:
            if name in ("global", "agent_session"):
                continue
            part = {k: cfg[k] for k in ("provider", "model", "variant") if k in cfg}
            if not part.get("provider") and (not eff.get("team_provider") or eff["team_provider"] != bound):
                # a model id is only given to the team's agents with the agent CLI it is for: without a provider of
                # its own it is the ordinary effective provider's, which must be the team's overridden one
                part = {k: v for k, v in part.items() if k == "provider"}
            _apply_model(eff, src, name, part, prefix="team_", clears=True)
        if not eff.get("team_provider"):  # a clear means something only for the agent CLI it is for
            for k in ("team_model", "team_variant"):
                if eff.get(k) == "":
                    eff.pop(k)
                    src.pop(k, None)
    return eff, src


def _resolve(ctx: AppContext, feature: str, project: str | None, session_id: str | None, action: Any = None
             ) -> tuple[dict[str, dict[str, str]], dict[str, str], dict[str, str], dict[str, str] | None]:
    ls = layers(ctx, feature, project, session_id)
    steps: list[tuple[str, dict[str, Any]]] = [(n, dict(ls[n])) for n in ("global", "feature", "project")]
    row = _agent_session(ctx, session_id)
    own = None
    if row is not None:  # the session's own agent: all three, "" for its provider's default model / level
        own = {"provider": row.provider, "model": row.model or "", "variant": row.variant or ""}
        steps.append(("agent_session", dict(own)))
    steps.append(("session", dict(ls["session"])))
    act = config_dict(action)
    if "provider" in act and not act["provider"] and (act.get("model") or act.get("variant")):
        raise bad_request("a model or reasoning level needs the provider it is for (the provider was cleared)",
                          "MODEL_NEEDS_PROVIDER")
    if act.get("model") or act.get("variant"):
        from .sessions import clean_model

        m, v = clean_model(act.get("model"), act.get("variant"))
        act.update({k: x or "" for k, x in (("model", m), ("variant", v)) if k in act})
    if act:
        steps.append(("action", act))
    eff, src = _merge(ctx, feature, steps, strict_last=bool(act))
    return ls, eff, src, own


def resolve(ctx: AppContext, feature: str, *, project: str | None = None, session_id: str | None = None,
            action: Any = None) -> dict[str, str]:
    """The effective agent configuration of a task: non-empty fields (`team_model` / `team_variant` may be "", an
    explicit clear for the team's agents, see the module doc). `project` defaults to the active
    workspace; `action` (an AgentConfig or dict) is the request's own choice and wins over every layer."""
    feature = _feature(feature)
    project = project or project_id(ctx) or None
    return _resolve(ctx, feature, project, session_id, action)[1]


def _response(ctx: AppContext, feature: str, project: str | None, session_id: str | None) -> dict[str, Any]:
    ls, eff, src, own = _resolve(ctx, feature, project, session_id)
    return {"feature": feature, "project": project or "",
            "features": [{"id": k, "label": v[0], "systems": v[1]} for k, v in FEATURES.items()],
            "layers": ls, "agent_session": own, "effective": eff, "sources": src}


@router.get("/agent-preferences")
def get_preferences(feature: str = Query(GLOBAL, max_length=40), project: str | None = Query(None, max_length=200),
                    session_id: str | None = Query(None, max_length=200), ctx: AppContext = Depends(require_auth)):
    feature = _feature(feature)
    project = _ident(project, "project") or project_id(ctx) or None
    return _response(ctx, feature, project, _ident(session_id, "session id"))


@router.put("/agent-preferences")
def put_preferences(body: PrefsIn, ctx: AppContext = Depends(require_auth_mutating)):
    feature = _feature(body.feature)
    project = _ident(body.project, "project") or project_id(ctx) or None
    session_id = _ident(body.session_id, "session id")
    if body.scope != "global" and feature == GLOBAL:
        raise bad_request("choose a feature for this preference (the global one applies to every feature)", "INVALID_PREFERENCE_SCOPE")
    if body.scope == "project" and not project:
        raise bad_request("no project for this preference", "INVALID_PREFERENCE_SCOPE")
    if body.scope == "session" and not session_id:
        raise ApiError(400, "INVALID_PREFERENCE_SCOPE", "a session preference needs its session_id")
    cfg = _validate(ctx, feature, body.scope, config_dict(body.config))
    save_layer(ctx, feature, body.scope, cfg, project=project, session_id=session_id)
    return _response(ctx, feature, project, session_id)
