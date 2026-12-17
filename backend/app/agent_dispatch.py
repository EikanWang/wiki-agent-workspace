"""Agent preferences applied to the jobs the app runs (JobManager.enqueue_turn / enqueue_external).

A caller tags a job's context:

* `_agent_feature`: the task (an `agent_prefs.FEATURES` id) whose preferences the job uses;
* `_agent_action`: the request's own partial choice (provider / model / variant / system_id / instructions);
* `_agent_project`: the project of the preferences (default: the session's workspace);
* `_agent_new`: True when the job starts a fresh session (resolved without the session's own agent and model);
* `_agent_effective`: the final configuration, already resolved by the caller (wins: nothing is resolved).

The job manager resolves it once, when the job is queued, and keeps the result in the job's context
(`agent_config`, shown by `job_dict`): a job queued without tags but with an `agent_config` (a retry copying an
earlier job's context) keeps that one. A preference that cannot be resolved (an unknown feature, a disabled provider
chosen for the action) fails the job; it never falls back to another agent silently.

For a single-agent turn the configuration is for this turn only: the provider / model / variant it names are passed
to the CLI without changing the session; a provider other than the session's runs the turn in a fresh conversation
of that provider (the session's native conversation belongs to its own CLI and is never resumed by another one, nor
bound to this turn's). Its `instructions` are added once to the turn's prompt.

A `system_id` (a team, Agent Studio → Teams) on a task a team can do (`TEAM_FEATURES`) runs the job as a run of that
team instead (`team_runner`): the job reports the run's progress and settles with its result, and the caller's
completion callback runs as for a single turn. The run works in the job's folder, and read only when the job is
(`_read_only`, or a locked document). Jobs of the teams themselves never dispatch again. Wiki discussions and chats
answered by a team are not run here (annotations.py, with `team_spec`).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import inspect
import json
import logging
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .errors import ApiError

log = logging.getLogger("waw.agent_dispatch")

TAGS = ("_agent_feature", "_agent_action", "_agent_project", "_agent_new", "_agent_effective")
FIELDS = ("provider", "model", "variant", "system_id", "instructions")
# tasks whose job a team can do in place of one agent (the discussions' teams answer through annotations.py)
TEAM_FEATURES = ("review", "diff", "preview", "commit", "rendering", "analysis")
# jobs of the teams themselves (and of Studio workflows) never dispatch to a team again
TEAM_INTERNAL_KINDS = ("agentsys", "agentsys-answer")
SPEC_REQUIRED_TAG = "_agent_team_spec_required"  # the job runs only the given SPEC_TAG spec: without a valid one it fails
SPEC_TAG = "_agent_team_spec"  # a team_spec checked by the caller (in memory only: taken out before the job is stored)
_ISSUED: OrderedDict[str, str] = OrderedDict()  # token → digest of the specs team_spec made (only those are accepted)
_ISSUED_MAX = 512
INSTRUCTIONS_HEAD = "Additional instructions for this task (the user's agent preferences):"


class DispatchError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def app_context(jobs: Any) -> Any:
    """The AppContext the job manager works for (set as `jobs.ctx`, else the machine registry's)."""
    return getattr(jobs, "ctx", None) or getattr(getattr(jobs, "machines", None), "ctx", None)


def tagged(context: dict[str, Any]) -> bool:
    return any(k in context for k in ("_agent_feature", "_agent_effective"))


def clean(cfg: Any) -> dict[str, Any]:
    """The configuration a job keeps: the known fields that are non-empty strings, plus any JSON value of the rest."""
    if not isinstance(cfg, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in cfg.items():
        if k in FIELDS:
            if isinstance(v, str) and (v if k == "instructions" else v.strip()):
                out[k] = v if k == "instructions" else v.strip()
        else:
            try:
                out[k] = json.loads(json.dumps(v))
            except (TypeError, ValueError):
                continue
    return out


def resolve_for_job(ctx: Any, context: dict[str, Any], *, session_id: str | None, workspace_id: str | None) -> dict[str, Any] | None:
    """The job's agent configuration (None: the job uses no preferences). Raises DispatchError."""
    eff = context.get("_agent_effective")
    if eff is not None:
        if not isinstance(eff, dict):
            raise DispatchError("INVALID_AGENT_CONFIG", "the job's agent configuration is not an object")
        cfg = clean(eff)
        cfg.setdefault("source", "effective")
        if context.get("_agent_feature"):
            cfg.setdefault("feature", str(context["_agent_feature"]))
        return cfg
    feature = context.get("_agent_feature")
    if not feature:
        old = context.get("agent_config")
        return clean(old) if isinstance(old, dict) else None
    if ctx is None:
        raise DispatchError("AGENT_PREFS_UNAVAILABLE", "agent preferences cannot be resolved: the app is not ready")
    from . import agent_prefs

    project = context.get("_agent_project") or workspace_id or None
    new = bool(context.get("_agent_new"))
    try:
        out = agent_prefs.resolve(ctx, str(feature), project=project, session_id=None if new else session_id,
                                  action=context.get("_agent_action"))
        if inspect.isawaitable(out):  # pragma: no cover - resolve is synchronous
            raise DispatchError("AGENT_PREFS_FAILED", "agent preferences could not be resolved synchronously")
    except ApiError as exc:
        raise DispatchError(exc.code, exc.message)
    cfg = clean(out)
    cfg.update(feature=str(feature), source="resolved", **({"project": str(project)} if project else {}), **({"new": True} if new else {}))
    return cfg


def prepare(jobs: Any, *, session_id: str | None, kind: str, context: dict[str, Any]) -> dict[str, Any]:
    """The context a job is stored with: its `agent_config` (and `dispatch: "team"` when a team does it), or the
    reason it cannot run (`_agent_error`)."""
    if not tagged(context) and not isinstance(context.get("agent_config"), dict):
        return context
    ctx = dict(context)
    ctx.pop("_agent_error", None)
    workspace_id = None
    if session_id:
        try:
            from .models import AgentSession

            with jobs.db.read() as s:
                row = s.get(AgentSession, session_id)
                workspace_id = row.workspace_id if row is not None else None
        except Exception:  # pragma: no cover - a missing session fails later, in the run
            workspace_id = None
    try:
        cfg = resolve_for_job(app_context(jobs), ctx, session_id=session_id, workspace_id=workspace_id)
    except DispatchError as exc:
        ctx.pop("agent_config", None)
        ctx["_agent_error"] = {"code": exc.code, "message": exc.message}
        return ctx
    if cfg is None:
        return ctx
    cfg.pop("dispatch", None)
    if cfg.get("system_id") and kind not in TEAM_INTERNAL_KINDS and "_skill_list" not in ctx:
        cfg["dispatch"] = "team"
    ctx["agent_config"] = cfg
    return ctx


def config_of(context: dict[str, Any]) -> dict[str, Any] | None:
    cfg = context.get("agent_config")
    return cfg if isinstance(cfg, dict) else None


def with_instructions(prompt: str, cfg: dict[str, Any] | None) -> str:
    """The prompt with the configuration's instructions (once)."""
    text = ((cfg or {}).get("instructions") or "").strip()
    if not text:
        return prompt
    return f"{prompt}\n\n{INSTRUCTIONS_HEAD}\n{text}"


def turn_choice(cfg: dict[str, Any] | None, provider: str, model: str | None, variant: str | None
                ) -> tuple[str, str | None, str | None, bool]:
    """(provider, model, variant, foreign) of one turn of a session running `provider` / `model` / `variant`: foreign
    when the configuration names another provider (the turn does not resume the session's conversation)."""
    if not cfg:
        return provider, model, variant, False
    want = cfg.get("provider") or provider
    if want != provider:
        return want, cfg.get("model"), cfg.get("variant"), True
    if not cfg.get("provider") and not any(k in cfg for k in ("model", "variant")):
        return provider, model, variant, False
    return provider, cfg.get("model"), cfg.get("variant"), False


# ---------------------------------------------------------------------------------------------- teams

def team_spec(ctx: Any, config: dict[str, Any], *, read_only: bool = False) -> dict[str, Any]:
    """The team a configuration names (`config["system_id"]`), for one run.

    Returns {"kind": "system", "system_id", "name", "tree" (the checked snapshot a run of it works on, with this run's
    overrides), "overrides", "instructions"} or, for a Studio workflow (`studio:…`), {"kind": "studio", "system_id",
    "instructions"} (only discussions and chats run those: studio/discussions.py). Per-run overrides, applied to every
    agent of the snapshot (modules included) and never saved: `config["team"]` = {provider?, model?, variant?} (or
    `team_provider` / `team_model` / `team_variant`); a model or variant without a provider is only given to the agents
    whose provider is the run's default one or that name none. `read_only`: every agent of the run is read only.
    Raises ApiError (404 AGENT_SYSTEM_NOT_FOUND, 400 INVALID_MODULE / EMPTY_SYSTEM / UNKNOWN_PROVIDER, 503 (also
    PROVIDER_UNAVAILABLE: a member naming no agent when the app has no default one))."""
    from . import agent_systems

    sid = str((config or {}).get("system_id") or "").strip()
    if not sid:
        raise ApiError(400, "AGENT_SYSTEM_NOT_FOUND", "no agent system was chosen")
    instr = ((config or {}).get("instructions") or "").strip()
    if sid.startswith("studio:"):
        return {"kind": "studio", "system_id": sid, "instructions": instr}
    tree = agent_systems.prepare(ctx, sid)  # (a fresh copy: the overrides never reach the saved design)
    ov = team_overrides(config)
    if ov.get("provider") and ctx.providers is not None and ov["provider"] not in ctx.providers.adapters:
        raise ApiError(400, "UNKNOWN_PROVIDER", f"unknown or disabled provider '{ov['provider']}' for the team's agents")
    dflt = ctx.providers.default_provider() if ctx.providers is not None else None
    for _, a in agent_systems.walk(tree):
        if ov.get("provider"):
            if (a.get("provider") or dflt) != ov["provider"]:
                a["model"], a["variant"] = None, None  # (model ids are provider-specific)
            a["provider"] = ov["provider"]
        for k in ("model", "variant"):
            if k not in ov:
                continue  # inherited: the member's own (designed) value
            if ov[k] is None:
                a[k] = None  # cleared: the member runs its provider's own default (never the app's default model)
                a["cleared"] = sorted({*(a.get("cleared") or []), k})
            elif ov.get("provider") or (a.get("provider") or dflt) == dflt:
                a[k] = ov[k]  # (a model named without a provider is for the run's default provider)
        if not a.get("provider") and dflt:
            a["provider"] = dflt  # (frozen: a default changed before the run does not reach the checked snapshot)
        if not a.get("provider"):
            # (fail closed: a member left without an agent would run whichever default is chosen after the check)
            raise ApiError(503, "PROVIDER_UNAVAILABLE", f"{a.get('name') or a.get('id')}: no default agent provider "
                           "configured for the team's agents that name none")
        if a.get("provider") and not (a.get("model") or a.get("variant")) and ctx.providers is not None:
            # (frozen too: the app's default model and reasoning level of that provider, as the turns run them and the
            # receipts show them; a cleared model takes the level with it (the provider's own default for both), a
            # cleared level keeps the inherited model)
            a["model"], a["variant"] = inherited_default(ctx.providers, a["provider"], a.get("cleared"))
        a["defaults_resolved"] = True  # (also when it stays empty: no default chosen later reaches the run)
        if read_only:
            a["read_only"] = True
    spec = {"kind": "system", "system_id": sid, "name": tree["name"], "tree": tree, "overrides": ov,
            "instructions": instr, "read_only": read_only}
    token = new_token()
    spec["token"] = token
    _ISSUED[token] = _digest(spec)
    while len(_ISSUED) > _ISSUED_MAX:
        _ISSUED.popitem(last=False)
    return spec


def inherited_default(providers: Any, provider: str, cleared: Any) -> tuple[str | None, str | None]:
    """The app's default (model, level) a member naming neither inherits, after this run's clears."""
    cleared = set(cleared or [])
    if "model" in cleared:
        return None, None
    dm, dv = providers.default_model(provider)
    return dm or None, (None if "variant" in cleared else (dv or None))


def new_token() -> str:
    from .db import new_id

    return new_id()


def _digest(spec: dict[str, Any]) -> str:
    body = {k: spec.get(k) for k in ("system_id", "tree", "overrides", "read_only")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def spec_ok(spec: Any) -> bool:
    """Whether `spec` is a team spec team_spec issued and nobody changed since (it is not taken: see take_spec)."""
    if not isinstance(spec, dict) or spec.get("kind") != "system" or not isinstance(spec.get("token"), str):
        return False
    want = _ISSUED.get(spec["token"])
    return want is not None and _digest(spec) == want


def take_spec(context: dict[str, Any]) -> dict[str, Any] | None:
    """Takes the caller's checked team spec (SPEC_TAG) out of a job's context (it is never stored): only a spec made by
    team_spec in this process, unchanged (a JSON copy of it is fine), and only once; None for any other."""
    return claim_spec(context)[1]


def claim_spec(context: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    """(whether the caller gave a checked team spec or required one, the spec if it is valid) — both tags taken out
    of the context. A spec that was given but is not valid (changed, forged, used already, expired) is None."""
    required = bool(context.pop(SPEC_REQUIRED_TAG, False))
    given = context.pop(SPEC_TAG, None)
    if given is None:
        return required, None
    token = given.get("token") if isinstance(given, dict) else None
    want = _ISSUED.pop(token, None) if isinstance(token, str) else None
    if want is None or given.get("kind") != "system" or _digest(given) != want:
        log.warning("dropped a team spec this server did not make (or used already)")
        return True, None
    return True, given


def bind_spec(context: dict[str, Any], claimed: tuple[bool, dict[str, Any] | None]) -> dict[str, Any] | None:
    """Checks a claimed spec (claim_spec) against the job's prepared configuration, failing closed: a spec that was
    given (or required) and is not valid, or that is not for the configuration's team and overrides, fails the job
    (`_agent_error`; nothing is checked again). An accepted one is recorded on the job's configuration (`team_run`:
    the team and overrides the run uses). Returns the spec to run (None: none)."""
    present, spec = claimed
    if not present:
        return None
    cfg = config_of(context)
    if context.get("_agent_error"):
        return None
    if spec is None:
        context["_agent_error"] = {"code": "TEAM_SPEC_INVALID",
                                   "message": "the team checked for this job is no longer valid; start it again"}
        return None
    why = spec_mismatch(spec, cfg)
    if why:
        context["_agent_error"] = {"code": "TEAM_SPEC_MISMATCH", "message": why}
        return None
    cfg["team_run"] = team_receipt(spec, checked=True)
    return spec


def bind_external_spec(context: dict[str, Any], claimed: tuple[bool, dict[str, Any] | None]) -> None:
    """bind_spec for enqueue_external (a discussion answered by a team: the caller runs the spec itself): a spec given
    and valid for the configuration's team is recorded on the job (`team_run`); one given and not valid fails it."""
    present, spec = claimed
    if not present or context.get("_agent_error"):
        return
    if spec is None:
        context["_agent_error"] = {"code": "TEAM_SPEC_INVALID",
                                   "message": "the team checked for this answer is no longer valid; ask again"}
        return
    cfg = config_of(context)
    why = spec_mismatch(spec, {**cfg, "dispatch": "team"}) if cfg and cfg.get("system_id") else None
    if why:
        context["_agent_error"] = {"code": "TEAM_SPEC_MISMATCH", "message": why}
        return
    if cfg is None:
        cfg = context["agent_config"] = {"system_id": spec["system_id"], "source": "team"}
    cfg["team_run"] = team_receipt(spec, checked=True)


def team_receipt(spec: dict[str, Any], *, checked: bool = False) -> dict[str, Any]:
    """What a job keeps of the team that did it (`agent_config["team_run"]`): its id and name, the run's overrides and
    every agent as the run's snapshot has it (later edits of the team never change it). `path`: the module an agent
    is in ("" at the top)."""
    from . import agent_systems

    agents = [{"id": a.get("id"), "name": a.get("name"), "provider": a.get("provider") or None,
               "model": a.get("model") or None, "variant": a.get("variant") or None, "path": path,
               **({"read_only": True} if a.get("read_only") else {})}
              for path, a in agent_systems.walk(spec["tree"])]
    return {"system_id": spec["system_id"], "system_name": spec.get("name") or spec["tree"].get("name"),
            "overrides": dict(spec.get("overrides") or {}), "read_only": bool(spec.get("read_only")),
            "team_agents": agents, "checked": checked}


def with_team_spec(context: dict[str, Any], spec: dict[str, Any] | None) -> dict[str, Any]:
    """The job context carrying a team_spec checked by the caller (SPEC_TAG; taken out before the job is stored):
    enqueue_turn runs it, enqueue_external records it on the job (team_run). Studio specs carry nothing."""
    if spec is not None and spec.get("kind") == "system":
        context = {**context, SPEC_TAG: spec}
    return context


def spec_mismatch(spec: dict[str, Any], cfg: dict[str, Any] | None) -> str | None:
    """Why a checked spec is not the one of the configuration `cfg` (None: it is)."""
    if not cfg or cfg.get("dispatch") != "team":
        return "a team was checked for this job but its preferences do not give it to a team"
    if str(spec.get("system_id") or "") != str(cfg.get("system_id") or "").strip():
        return "the team checked for this job is not the one its preferences name"
    if dict(spec.get("overrides") or {}) != team_overrides(cfg):
        return "the team's agents and models checked for this job are not the ones its preferences give"
    return None


def checked_spec(given: dict[str, Any], cfg: dict[str, Any], *, read_only: bool = False) -> dict[str, Any]:
    """The caller's spec (bind_spec) for the job of configuration `cfg`, checked again, read only when the job is."""
    why = spec_mismatch(given, {**cfg, "dispatch": "team"})
    if why:
        raise ApiError(409, "TEAM_SPEC_MISMATCH", why)
    spec = copy.deepcopy(given)
    if read_only and not spec.get("read_only"):
        from . import agent_systems

        for _, a in agent_systems.walk(spec["tree"]):
            a["read_only"] = True
        spec["read_only"] = True
    return spec


def team_overrides(config: dict[str, Any] | None) -> dict[str, Any]:
    """The per-run team overrides of a configuration: `team_provider` / `team_model` / `team_variant` (or a `team`
    object with provider / model / variant; the top-level fields win). A field left out is inherited from each member's
    design; an empty model or variant (null or "") clears it (the provider's default); an empty provider is no override."""
    config = config or {}
    raw: dict[str, Any] = dict(config["team"]) if isinstance(config.get("team"), dict) else {}
    for k in ("provider", "model", "variant"):
        if f"team_{k}" in config:
            raw[k] = config[f"team_{k}"]
    out: dict[str, Any] = {}
    p = raw.get("provider")
    if isinstance(p, str) and p.strip():
        out["provider"] = p.strip()
    present = {k: raw[k] for k in ("model", "variant") if k in raw and (raw[k] is None or isinstance(raw[k], str))}
    if present:
        from .sessions import clean_model

        m, v = clean_model(present.get("model"), present.get("variant"))
        out.update({k: x for k, x in (("model", m), ("variant", v)) if k in present})
    return out


def team_job_ok(cfg: dict[str, Any], kind: str, context: dict[str, Any]) -> str | None:
    """Why the job tagged for a team cannot be done by one (None: it can)."""
    feature = str(cfg.get("feature") or "")
    if feature not in TEAM_FEATURES:
        return (f"a team cannot do this task here ({feature or kind}); wiki discussions and chats choose their team "
                "where the question is asked")
    if context.get("_remote"):
        return "a team cannot work in a development workspace on an SSH machine"
    if str(cfg.get("system_id") or "").startswith("studio:"):
        return "Studio workflows answer wiki discussions and Wiki chats only"
    return None


def team_runner(ctx: Any, spec: dict[str, Any], task: str, *, title: str, workdir: dict[str, Any] | None,
                attachments: list[str], state: dict[str, Any]):
    """runner(emit) for JobManager._run_external: starts a run of `spec`'s team on `task`, shows its progress (one
    replaced text part) and returns (status, result, error code, error message). `state["stopped"]`: stopped before it
    started; `state["run"]`: the run id (stop it with `team_stop(state)`)."""
    from . import agent_systems as asys

    async def runner(emit) -> tuple[str, str, str | None, str | None]:
        if state.get("stopped"):
            return "cancelled", "", "CANCELLED", "stopped before the team's run started"
        try:
            run = asys.start_run(ctx, spec["system_id"], task, title=title, attachments=attachments, workdir=workdir,
                                 tree=spec["tree"])
        except ApiError as exc:
            return "failed", "", exc.code, exc.message
        rid = run["id"]
        state["run"] = rid
        emit("agent_system", {"system_id": spec["system_id"], "name": spec["name"], "run_id": rid,
                              "overrides": spec.get("overrides") or {}, "read_only": bool(spec.get("read_only"))})
        shown: dict[str, Any] = {"text": None}

        def push() -> None:
            text = asys.progress(run)
            if text != shown["text"]:
                shown["text"] = text
                emit("delta", {"part_id": "agentsys", "text": text, "replace": True})

        asys._LISTENERS.setdefault(rid, []).append(push)
        push()
        t = asys._TASKS.get(rid)
        try:
            if t is not None:
                await asyncio.wait([t])  # (never raises: a stopped run settles as cancelled)
        except asyncio.CancelledError:  # the job itself is stopped (shutdown): the run and its turns stop first
            team_stop(state)
            await _settle(ctx, rid, t)
            raise
        finally:
            ls = asys._LISTENERS.get(rid, [])
            if push in ls:
                ls.remove(push)
            if not ls:
                asys._LISTENERS.pop(rid, None)
        await _settle(ctx, rid, None)
        done = asys.load_run(ctx, rid)
        if done["status"] == "completed":
            return "completed", done.get("result") or "", None, None
        if done["status"] == "cancelled":
            return "cancelled", asys.progress(done), "CANCELLED", done.get("error") or "the run was stopped"
        return ("failed", asys.progress(done), "AGENT_SYSTEM_FAILED",
                f"the agent system \"{done['name']}\" did not finish: {done.get('error') or done['status']}")

    return runner


SETTLE_ROUND = 30.0  # seconds between the stop requests sent again to a team's turns that have not ended yet


async def _settle(ctx: Any, rid: str, task: Any) -> None:
    """Waits for a team run and every turn it queued to have ended (their CLIs exited, their callbacks ran), so the
    job's own completion (an edit preview removing its copy, …) never runs while one of them still works. It never
    gives up: a turn still running after a round is asked to stop again. A cancellation of the waiting job itself is
    held until then and raised after."""
    from . import agent_systems as asys

    cancelled = False
    while task is not None and not task.done():
        try:
            await asyncio.shield(asyncio.wait([task], timeout=SETTLE_ROUND))
        except asyncio.CancelledError:
            cancelled = True
        if not task.done():
            log.warning("team run %s has not ended yet; still waiting", rid)
            task.cancel()
    jobs = getattr(ctx, "jobs", None)
    while jobs is not None:
        try:
            ids = [i for st in asys.load_run(ctx, rid).get("steps") or [] if (i := st.get("job_id"))]
        except Exception:  # pragma: no cover - the run's record is gone
            ids = []
        live = [i for i in ids if i in jobs._tasks]
        if not live:
            break
        try:
            if await asyncio.shield(jobs.settle(live, timeout=SETTLE_ROUND)):
                continue
        except asyncio.CancelledError:
            cancelled = True
            continue
        log.warning("team run %s: %d turns still running; stopping them again", rid, len(live))
        for j in live:
            try:
                await jobs.cancel(j)
            except Exception:  # pragma: no cover - already settled
                pass
    if cancelled:
        raise asyncio.CancelledError


def team_stop(state: dict[str, Any]) -> None:
    from . import agent_systems as asys

    state["stopped"] = True
    t = asys._TASKS.get(state.get("run") or "")
    if t is not None:
        t.cancel()


def team_workdir(cwd: Path | None, root: Path | None) -> dict[str, Any] | None:
    """Where a team doing a job works: the job's own folder (an edit preview's copy, a PR checkout), else the wiki."""
    if cwd is not None and (root is None or Path(cwd) != Path(root)):
        return {"path": str(cwd)}
    if root is not None:
        return {"path": str(root), "wiki": True}
    return None
