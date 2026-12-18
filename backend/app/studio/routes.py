"""The Agent Studio API under /api/v1/studio: stores (list, status, init, reset), the catalog, projects, drafts and
revisions, typed run inputs, runs (launch, reads, events and their stream, waits and replies, debug commands,
Rounds, historical forks, usage).

Every route delegates: authoring to `service`, runs to `runs` (the reused workflow engine), the store file to
`store`. The WAW sign-in and CSRF guard every route (`deps.require_auth` / `require_auth_mutating`); within a store,
the `X-Studio-Token` header names one of its synthetic principals (none: the signed-in user, the local owner).
Background drivers are the workflow engine's own (`workflows.routes._spawn`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError
from ..workflows.routes import _spawn
from . import host as hostmod
from . import access, categories, debug, discussion, forks, machine, observations, planner, quickagent, release, runs, service, store

log = logging.getLogger(__name__)
router = APIRouter(prefix="/studio")
TOKEN_HEADER = "x-studio-token"
STREAM_POLL_SECONDS = 0.4
TICK_SECONDS = 30
# init and reset build a store file in several steps: they hold this lock (creation only), and a read that meets a
# store being made waits for it rather than report a half-made store (`_checked`)
_CREATING = threading.Lock()
_MADE = [0]  # stores made or reset so far in this process (a read that overlapped one reads again)


# --------------------------------------------------------------------------- stores
def _path(ctx: AppContext, name: str) -> Path:
    try:
        return store.store_path(name, ctx.settings.state_dir)
    except store.Invalid as exc:
        raise ApiError(400, "bad_store_name", str(exc), location="store") from None


def _checked(path: Path) -> dict[str, Any] | None:
    """The store's validated status (`store.validated`: a full check once per open and per file change, not per
    request), or None when it has no file. A read that overlapped an init or reset waits for it, then reads again."""
    for last in (False, True):
        made, busy = _MADE[0], _CREATING.locked()
        try:
            res = store.validated(path) if path.exists() else None
            if res is not None or last or not (busy or _CREATING.locked() or _MADE[0] != made):
                return res
        except store.Invalid:
            if last or not (busy or _CREATING.locked() or _MADE[0] != made):
                raise
        with _CREATING:
            pass
    return None  # pragma: no cover


def _creating(fn, path: Path) -> Any:
    with _CREATING:
        try:
            return fn(path)
        finally:
            _MADE[0] += 1


def _host(ctx: AppContext, name: str) -> hostmod.Host:
    path = _path(ctx, name)
    try:
        if _checked(path) is None:
            raise ApiError(404, "store_missing", f"the store {name} is not initialized")
    except store.Invalid as exc:
        raise ApiError(409, "store_unusable", f"{name}: {exc}") from None
    return hostmod.host_for(path)


def _actor(request: Request, h: hostmod.Host) -> str:
    return h.session.read(service.principal_for_token, request.headers.get(TOKEN_HEADER) or None)


async def _host_actor(ctx: AppContext, name: str, request: Request) -> tuple[hostmod.Host, str]:
    """`_host` and `_actor` for an async route, off the event loop (they read the store file)."""
    def get() -> tuple[hostmod.Host, str]:
        h = _host(ctx, name)
        return h, _actor(request, h)
    return await asyncio.to_thread(get)


def _status(ctx: AppContext, name: str) -> dict[str, Any]:
    path = _path(ctx, name)
    out: dict[str, Any] = {"name": name, "default": name == ctx.settings.studio_store}
    try:
        meta = _checked(path)
        out["exists"] = meta is not None or path.exists()
        out |= meta or {}
    except store.Invalid as exc:
        out |= {"exists": path.exists(), "ready": False, "problem": str(exc)}
    if out.get("ready"):
        try:
            out["catalogSha256"] = hostmod.host_for(path).session.read(service.catalog_digest)
        except store.Invalid as exc:
            out |= {"ready": False, "problem": str(exc)}
    out.setdefault("ready", False)
    return out


@router.get("/health")
def health(ctx: AppContext = Depends(require_auth)):
    """The Studio's health: the default store's status (no store file is created)."""
    st = _status(ctx, ctx.settings.studio_store)
    return {"ok": bool(st.get("ready")), "defaultStore": ctx.settings.studio_store, "store": st,
            "designTime": {"enabled": False, "reason": "Design Time is a later milestone"},
            "debugger": {"stepModes": list(debug.MODES)}}  # the `mode` values a step command accepts


@router.get("/stores")
def list_stores(ctx: AppContext = Depends(require_auth)):
    folder = Path(ctx.settings.state_dir) / "agent-studio"
    names = sorted({p.name[:-len(".sqlite3")] for p in folder.glob("*.sqlite3")} | {ctx.settings.studio_store}) \
        if folder.exists() else [ctx.settings.studio_store]
    return {"default": ctx.settings.studio_store,
            "stores": [_status(ctx, n) for n in names if store.STORE_NAME.fullmatch(n)]}


@router.get("/discussion-workflows")
def discussion_workflows(ctx: AppContext = Depends(require_auth)):
    from .discussions import choices

    items = []
    for st in list_stores(ctx)["stores"]:
        if st["ready"]:
            name = st["name"]
            for choice in _host(ctx, name).session.read(choices, name):
                items.append({"id": choice.id, "name": choice.name, "workspace": name})
    return {"workflows": items}


@router.get("/stores/{name}")
def store_status(name: str, ctx: AppContext = Depends(require_auth)):
    return _status(ctx, name)


@router.post("/stores/{name}/init")
def init_store(name: str, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth_mutating)):
    """Create (or finish creating) a store; an initialized store is left as it is. With {"create": true} only a store
    that has no file yet is made: an existing one is left untouched (409 store_exists), checked under the creation
    lock so two concurrent creates make it once and the other is refused."""
    path = _path(ctx, name)
    path.parent.mkdir(parents=True, exist_ok=True)

    def make(p: Path) -> Any:
        if body.get("create") is True and p.exists():
            raise ApiError(409, "store_exists", f"the store {name} already exists", location="store")
        return store.initialize(p)
    try:
        _creating(make, path)
    except store.Invalid as exc:
        raise ApiError(409, "store_unusable", f"{name}: {exc}") from None
    return _status(ctx, name)


@router.post("/stores/{name}/reset")
def reset_store(name: str, body: dict[str, Any] = Body(default_factory=dict),
                ctx: AppContext = Depends(require_auth_mutating)):
    """Delete and re-initialize one store. The body must repeat its name: {"confirm": <store>}."""
    if body.get("confirm") != name:
        raise ApiError(400, "confirm_required", "repeat the store name in confirm to reset it", location="confirm")
    path = _path(ctx, name)
    hostmod.forget(path)
    try:
        _creating(store.reset, path)
    except store.Invalid as exc:
        raise ApiError(409, "store_unusable", f"{name}: {exc}") from None
    return _status(ctx, name)


@router.post("/stores/{name}/remove")
def remove_store(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    if name == ctx.settings.studio_store:
        raise service.conflict("The default workspace cannot be removed.", "default_store")
    if body.get("confirm") != name or not body.get("store"):
        raise ApiError(400, "confirm_required", "Confirm the workspace name and identity.")
    h = _host(ctx, name)

    def remove(path: Path):
        with h.session.lock:
            with store.connection(path) as db, store.atomic(db):
                store.check_fixed(db, expected_store=body["store"])
                actor = service.principal_for_token(db, request.headers.get(TOKEN_HEADER))
                service.require_cap(db, actor, "local", "admin")
                # Count every project, including ones the current principal cannot list.
                if body.get("withProjects") is not True and \
                        db.execute("SELECT 1 FROM project_meta WHERE origin!='system'").fetchone():
                    raise service.conflict("Remove all projects first.", "store_not_empty")
                busy = service.workspace_busy(db)
                if busy:
                    what = {"runs": "Finish or stop the runs", "missions": "Finish or cancel the missions",
                            "copilot": "Wait for Copilot to finish answering"}[busy]
                    raise service.conflict(f"{what} in this workspace before deleting it.", "store_busy", busy=busy)
            hostmod.forget(path)
            store.remove(path)
        return {"removed": name}

    try:
        return _creating(remove, _path(ctx, name))
    except store.Invalid as exc:
        raise ApiError(409, "store_changed", "Workspace changed. Refresh before removing it.") from exc


# --------------------------------------------------------------------------- catalog, projects, principals
@router.get("/stores/{name}/whoami")
def whoami(name: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    actor = _actor(request, h)
    return {"principal": actor, "viewer": runs.viewer(actor)}


@router.get("/stores/{name}/capabilities")
def capabilities(name: str, request: Request, kind: str | None = None, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"capabilities": h.session.read(service.capabilities, _actor(request, h), kind),
            "catalogSha256": h.session.read(service.catalog_digest)}


@router.get("/stores/{name}/types")
def core_types(name: str, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"types": h.session.read(release.known_types)}


@router.get("/stores/{name}/projects")
def projects(name: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"projects": h.session.read(service.list_projects, _actor(request, h))}


@router.post("/stores/{name}/projects", status_code=201)
def create_project(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.create_project, _actor(request, h), body.get("name"), body.get("requestId"),
                           body.get("withRoot", False))


@router.post("/stores/{name}/projects/{project}/remove")
def remove_project(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    if body.get("confirm") != project:
        raise ApiError(400, "confirm_required", "Confirm the selected project.")
    h = _host(ctx, name)
    return h.session.write(service.remove_project, _actor(request, h), project)


@router.post("/stores/{name}/projects/{project}/grants")
def set_grant(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
              ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.set_grant, _actor(request, h), project, body.get("principal"),
                           body.get("capability"), bool(body.get("granted", True)))


@router.get("/stores/{name}/packs")
def packs(name: str, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"packs": h.session.read(service.installed_packs), "available": service.available_packs()}


@router.post("/stores/{name}/packs")
def install_packs(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                  ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.install_packs, _actor(request, h), list(body.get("packs") or []))


@router.get("/stores/{name}/projects/{project}/sources")
def project_sources(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.sources, _actor(request, h), project)


@router.post("/stores/{name}/projects/{project}/sources")
def add_sources(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                ctx: AppContext = Depends(require_auth_mutating)):
    """Append revisions to the project's read-only local source collection (an operator action)."""
    h = _host(ctx, name)
    return h.session.write(service.add_sources, _actor(request, h), project, body)


@router.get("/stores/{name}/projects/{project}/observations")
def project_observations(name: str, project: str, request: Request, kind: str | None = None,
                         ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(observations.list_observations, _actor(request, h), project, kind)


@router.post("/stores/{name}/projects/{project}/observations")
def add_observations(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                     ctx: AppContext = Depends(require_auth_mutating)):
    """Append rows to the project's raw external observations (an operator action)."""
    h = _host(ctx, name)
    return h.session.write(observations.add_observations, _actor(request, h), project, body)


@router.post("/stores/{name}/projects/{project}/deliveries")
async def deliver(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                  ctx: AppContext = Depends(require_auth_mutating)):
    """The fake-provider inbox (an operator action): one external event into a run's synthetic world, optionally
    with the observation rows it reports."""
    h, actor = await _host_actor(ctx, name, request)
    result = await runs.deliver(h, actor, project, body)
    await force_runtime.run_changed(ctx, h, result["run"])
    return result


@router.get("/stores/{name}/projects/{project}/catalog")
def project_catalog(name: str, project: str, request: Request, kind: str | None = None, q: str | None = None,
                    archived: bool = False, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"definitions": h.session.read(service.catalog, _actor(request, h), project, kind, q, archived)}


@router.get("/stores/{name}/projects/{project}/palette")
def project_palette(name: str, project: str, request: Request, agents: str | None = None,
                    ctx: AppContext = Depends(require_auth)):
    """What a workflow graph of the project may use, in the shape the canvas reads a registry release. `agents`:
    comma-separated Agent revisions the open graph pins besides the latest ones (at most 200)."""
    h = _host(ctx, name)
    extra = [x for x in (agents or "").split(",") if x.strip()][:200]
    return dict(h.session.read(service.palette, _actor(request, h), project, extra), source=f"studio:{name}")


@router.post("/stores/{name}/projects/{project}/check")
def check_body(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth)):
    """Validate an unsaved component body ({kind, body, definition?}): nothing is stored."""
    h = _host(ctx, name)
    return h.session.read(service.check_body, _actor(request, h), project, body.get("kind"), body.get("body"),
                          body.get("definition"))


@router.get("/stores/{name}/projects/{project}/drafts")
def project_drafts(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"drafts": h.session.read(service.list_drafts, _actor(request, h), project)}


@router.get("/stores/{name}/projects/{project}/runs")
def project_runs(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"runs": runs.list_runs(h, _actor(request, h), project)}


@router.post("/stores/{name}/projects/{project}/agents", status_code=201)
def new_agent(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
              ctx: AppContext = Depends(require_auth_mutating)):
    """＋ New Agent: a project Agent frozen at revision 1 with the shared local Model and a generated Skill."""
    h = _host(ctx, name)
    return h.session.write(quickagent.create_agent, _actor(request, h), project, body)


@router.post("/live")
def set_live(request: Request, live: bool = Body(embed=True, strict=True), ctx: AppContext = Depends(require_auth_mutating)):
    """The signed-in owner can change the shared workflow gate until the next service restart."""
    if request.headers.get(TOKEN_HEADER):
        raise ApiError(403, "owner_required", "Only the host owner can change live model calls.")
    ctx.settings.workflows["live_models"] = live
    return {"live": live}


@router.get("/stores/{name}/live")
def live_options(name: str, ctx: AppContext = Depends(require_auth)):
    """What a project Agent may choose as a live Model on this host: whether the host allows live calls
    (`[workflows] live_models`), the agent CLIs it enables, what each CLI itself may do in a call's session
    (`behaviour`: the provider's own rules, not the workflow's), and the live provider's descriptor ref."""
    from .impls import hostcli

    _host(ctx, name)
    return {"live": hostcli.live_on(ctx), "providers": hostcli.enabled(ctx), "choices": hostcli.choices(),
            "behaviour": {p: hostcli.behaviour(p) for p in hostcli.choices()}, "provider": hostcli.REF}


@router.get("/stores/{name}/agents/{def_id}")
def agent_view(name: str, def_id: str, request: Request, revision: str | None = None,
               ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(quickagent.agent_view, _actor(request, h), def_id, revision)


def _cli_mode(ctx: AppContext, cli: str | None) -> str:
    from ..agents.opencode import OpenCodeServerAdapter

    a = (getattr(ctx.providers, "adapters", None) or {}).get(cli or "")
    return "server" if isinstance(a, OpenCodeServerAdapter) else "cli"


@router.post("/stores/{name}/projects/{project}/agents-md/preview")
def agents_md_preview(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                      ctx: AppContext = Depends(require_auth)):
    """The effective AGENTS.md files of an Agent (`revision`: a frozen one; else the `agentsMd` choice being edited)
    in order, the prompt part they make, and what the Model's agent CLI still loads by itself."""
    from . import agentsmd

    h = _host(ctx, name)
    out = h.session.read(agentsmd.preview, _actor(request, h), project, body)
    if out["chosen"]:
        out["diagnostics"] += agentsmd.warnings(out["cli"], out["isolate"], mode=_cli_mode(ctx, out["cli"]),
                                                remote=bool(body.get("machine")))
    return out


@router.get("/stores/{name}/projects/{project}/agents-md")
def agents_md_project(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    """The project-wide AGENTS.md files (scope project) an Agent that inherits them is given now, in order."""
    from . import agentsmd

    h = _host(ctx, name)
    return {"files": h.session.read(agentsmd.project_files, _actor(request, h), project)}


@router.post("/stores/{name}/agents-md/import")
def agents_md_import(name: str, path: str = Body(embed=True, max_length=4096), ctx: AppContext = Depends(require_auth)):
    """The text of a Markdown file on this host (an AGENTS.md / CLAUDE.md …), to write into an AGENTS.md component."""
    from . import agentsmd

    _host(ctx, name)
    return agentsmd.read_host_file(path)


@router.post("/stores/{name}/agents/{def_id}/apply", status_code=201)
def apply_agent(name: str, def_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                ctx: AppContext = Depends(require_auth_mutating)):
    """The inspector's Apply: the Agent's next revision from the changed fields (its generated Skill follows)."""
    h = _host(ctx, name)
    return h.session.write(quickagent.apply_agent, _actor(request, h), def_id, body)


# --------------------------------------------------------------------------- the Designer's agent discussions
@router.get("/stores/{name}/discussions")
async def discussion_options(name: str, ctx: AppContext = Depends(require_auth)):
    """The agents a discussion can choose (enabled and available now) and whether the Agents a design creates may
    bind a live Model on this host."""
    _host(ctx, name)
    return await discussion.options(ctx)


@router.get("/stores/{name}/workflows/{def_id}/discussions")
def discussion_threads(name: str, def_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(discussion.list_threads, _actor(request, h), def_id)


@router.post("/stores/{name}/discussions/threads", status_code=201)
def discussion_thread_new(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                          ctx: AppContext = Depends(require_auth_mutating)):
    """Start a discussion about a workflow ({workflow}); each message chooses its agent."""
    h = _host(ctx, name)
    return h.session.write(discussion.create_thread, _actor(request, h), body)


@router.get("/stores/{name}/discussions/threads/{thread_id}")
def discussion_thread(name: str, thread_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(discussion.thread_view, _actor(request, h), thread_id)


async def _whole(ctx: AppContext, coro) -> Any:
    """Run a discussion's write and the start of its answer to the end even when the request is cancelled meanwhile
    (the client went away): a pending answer committed is always answered."""
    t = asyncio.ensure_future(coro)
    tasks: set = ctx.extra.setdefault("studio_discussion_writes", set())
    tasks.add(t)

    def done(t: asyncio.Task) -> None:
        tasks.discard(t)
        if not t.cancelled() and t.exception() is not None and not isinstance(t.exception(), ApiError):
            log.warning("studio discussion write failed: %r", t.exception())
    t.add_done_callback(done)
    return await asyncio.shield(t)


@router.post("/stores/{name}/discussions/threads/{thread_id}/messages", status_code=202)
async def discussion_message(name: str, thread_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                             ctx: AppContext = Depends(require_auth_mutating)):
    """The author's message ({text, mode: discuss | propose, target?, workflow: the working copy, model_choice?:
    {provider, model, variant}, agent_config?: {provider, model, variant, instructions}, items?: the inputs that
    come with the text, in order — [{name, mediaType, text}] documents and [{name, mediaType, data_url}] images
    (`mixed_inputs.parse_items`), sent to the agent with this turn and its retries; a message may be inputs only);
    the agent answers in the background, as a job of the app's agent runner (the answer's `job_id` streams on
    /jobs/{id}/events until it is no longer pending)."""
    h, actor = await _host_actor(ctx, name, request)
    got = await asyncio.to_thread(h.session.read, discussion.check_turn, actor, thread_id, body)
    if "replay" in got:  # (the original's response: nothing chosen, stored or asked again)
        return got["replay"]
    choice = await discussion.choose(ctx, got["last"], body.get("model_choice"), "Studio discussion",
                                     agent=body.get("agent_config"), images=got["images"])

    attempt = uuid.uuid4().hex  # (the pending answer's attempt: its result lost marks this one only)

    async def post() -> dict[str, Any]:
        out = await asyncio.to_thread(h.session.write, discussion.add_turn, actor, thread_id, body, choice, got["items"],
                                      attempt)
        if not out.get("replayed"):
            _spawn(ctx, discussion.answer(ctx, h.session, actor, out["answer"], attempt))
        return out
    return await _whole(ctx, post())


@router.post("/stores/{name}/discussions/messages/{msg_id}/retry", status_code=202)
async def discussion_retry(name: str, msg_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                           ctx: AppContext = Depends(require_auth_mutating)):
    """Ask a failed answer again ({model_choice?: another agent, model or reasoning level; session?: "new" for a new
    session of the same choice}; none: what it was asked with, in the same session)."""
    h, actor = await _host_actor(ctx, name, request)
    got = await asyncio.to_thread(h.session.read, discussion.check_retry, actor, msg_id)
    last = got["last"] and ({**got["last"], "session": None} if body.get("session") == "new" else got["last"])
    choice = await discussion.choose(ctx, last, body.get("model_choice"), "Studio discussion",
                                     agent=body.get("agent_config"), images=got["images"])

    attempt = uuid.uuid4().hex  # (a new attempt: an earlier one's lost result does not apply to it)

    async def retry() -> dict[str, Any]:
        out = await asyncio.to_thread(h.session.write, discussion.retry_turn, actor, msg_id, choice, attempt)
        _spawn(ctx, discussion.answer(ctx, h.session, actor, out["answer"], attempt))
        return out
    return await _whole(ctx, retry())


@router.post("/stores/{name}/discussions/messages/{msg_id}/apply", status_code=201)
def discussion_apply(name: str, msg_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                     ctx: AppContext = Depends(require_auth_mutating)):
    """Freeze a proposal's Agents and return its workflow body for the working copy ({workflow, agents?})."""
    h = _host(ctx, name)
    return h.session.write(discussion.apply, _actor(request, h), msg_id, body)


@router.post("/stores/{name}/discussions/messages/{msg_id}/discard")
def discussion_discard(name: str, msg_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(discussion.discard, _actor(request, h), msg_id)


# --------------------------------------------------------------------------- New Project / Agent
@router.get("/stores/{name}/planner")
def planner_status(name: str, request: Request, ctx: AppContext = Depends(require_auth)):
    """Whether the Project Agent can answer on this host, and the author's conversations (newest first)."""
    h = _host(ctx, name)
    return {**planner.availability(ctx), **h.session.read(planner.list_threads, _actor(request, h))}


@router.post("/stores/{name}/planner/threads", status_code=201)
def planner_thread_new(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                       ctx: AppContext = Depends(require_auth_mutating)):
    """Start a conversation about a new project with the agent CLI the author chose ({provider, model}, or `agent`:
    a choice over the Studio agent preferences, instructions included)."""
    h = _host(ctx, name)
    agent = planner.agent_choice(ctx, body)
    got = h.session.write(planner.create_thread, _actor(request, h), body, agent)
    if agent is not None and not got.get("replayed"):
        planner.keep_instructions(ctx, got["thread"], agent["instructions"])
    return got


@router.get("/stores/{name}/planner/threads/{thread_id}")
def planner_thread(name: str, thread_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(planner.thread_view, _actor(request, h), thread_id)


@router.post("/stores/{name}/planner/threads/{thread_id}/messages", status_code=202)
async def planner_message(name: str, thread_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                          ctx: AppContext = Depends(require_auth_mutating)):
    """The author's requirements, words or answers ({text, mode: discuss | propose, answers?}); the agent answers in
    the background (read the thread until the answer is no longer pending)."""
    h, actor = await _host_actor(ctx, name, request)
    got = await asyncio.to_thread(h.session.write, planner.add_turn, actor, thread_id, body)
    if not got.get("replayed"):
        _spawn(ctx, planner.answer(ctx, h.session, actor, got["answer"]))
    return got


@router.post("/stores/{name}/planner/messages/{msg_id}/create", status_code=201)
def planner_create(name: str, msg_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    """Create the project of a plan: its Agents frozen and its workflows saved as drafts ({name?, agents?})."""
    h = _host(ctx, name)
    return h.session.write(planner.create, _actor(request, h), msg_id, body)


@router.post("/stores/{name}/planner/messages/{msg_id}/discard")
def planner_discard(name: str, msg_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(planner.discard, _actor(request, h), msg_id)


# --------------------------------------------------------------------------- drafts and revisions
@router.post("/stores/{name}/drafts", status_code=201)
def create_draft(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.create_draft, _actor(request, h), body)


@router.get("/stores/{name}/drafts/{draft}")
def get_draft(name: str, draft: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.get_draft, _actor(request, h), draft)


@router.put("/stores/{name}/drafts/{draft}")
def save_draft(name: str, draft: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.update_draft, _actor(request, h), draft, body)


@router.delete("/stores/{name}/drafts/{draft}")
def discard_draft(name: str, draft: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.discard_draft, _actor(request, h), draft)


@router.post("/stores/{name}/drafts/{draft}/validate")
def validate_draft(name: str, draft: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.read(service.validate_draft, _actor(request, h), draft)


@router.post("/stores/{name}/drafts/{draft}/freeze", status_code=201)
def freeze_draft(name: str, draft: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.freeze, _actor(request, h), draft, body)


@router.get("/stores/{name}/drafts/{draft}/files")
def draft_file(name: str, draft: str, request: Request, path: str = Query(...), ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.skill_file, _actor(request, h), draft, path, True)


@router.get("/stores/{name}/revisions/{rev}")
def get_revision(name: str, rev: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.get_revision, _actor(request, h), rev)


@router.get("/stores/{name}/revisions/{rev}/files")
def revision_file(name: str, rev: str, request: Request, path: str = Query(...), ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.skill_file, _actor(request, h), rev, path, False)


@router.get("/stores/{name}/revisions/{rev}/dependents")
def dependents(name: str, rev: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.reverse_dependencies, _actor(request, h), rev)


@router.get("/stores/{name}/definitions/{def_id}")
def definition_view(name: str, def_id: str, request: Request, revision: int | None = Query(None, ge=1),
                    ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.definition_view, _actor(request, h), def_id, revision)


@router.get("/stores/{name}/definitions/{def_id}/machine")
def get_machine(name: str, def_id: str, request: Request, ctx: AppContext = Depends(require_auth)):
    """The machine the workflow is assigned to (its runs run there over SSH), or none."""
    h = _host(ctx, name)
    return h.session.read(machine.get_assignment, _actor(request, h), def_id)


@router.put("/stores/{name}/definitions/{def_id}/machine")
def put_machine(name: str, def_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                ctx: AppContext = Depends(require_auth_mutating)):
    """Assign the workflow to a machine of the Machines view ({machine, envScript?, workDir?, timeoutSeconds?})."""
    h = _host(ctx, name)
    body = dict(body, machine=machine.check_name(ctx, body.get("machine")))
    return h.session.write(machine.set_assignment, _actor(request, h), def_id, body)


@router.delete("/stores/{name}/definitions/{def_id}/machine")
def delete_machine(name: str, def_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    """Run the workflow on this server again (later launches; a run keeps the machine it was launched with)."""
    h = _host(ctx, name)
    return h.session.write(machine.clear_assignment, _actor(request, h), def_id)


@router.post("/stores/{name}/definitions/{def_id}/archive")
def archive(name: str, def_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
            ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.archive, _actor(request, h), def_id, bool(body.get("archived", True)))


@router.put("/stores/{name}/definitions/{def_id}/category")
def put_category(name: str, def_id: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    """File the definition under a category of its project ({category}; an explicit null or blank clears it, a body
    without `category` is refused rather than read as a clear)."""
    if "category" not in body:
        raise ApiError(400, "invalid_category", "Name the category, or send null to clear it.", location="category")
    h = _host(ctx, name)
    return h.session.write(categories.set_category, _actor(request, h), def_id, body["category"])


@router.post("/stores/{name}/inputs", status_code=201)
def freeze_input(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(service.freeze_input, _actor(request, h), body)


@router.get("/stores/{name}/inputs/{ver}")
def input_version(name: str, ver: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(service.input_version, _actor(request, h), ver)


@router.post("/stores/{name}/plans", status_code=201)
def create_plan(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return runs.create_plan(h, _actor(request, h), body)


# --------------------------------------------------------------------------- runs
def _after(ctx: AppContext, name: str, h: hostmod.Host, rid: str, driver=None) -> asyncio.Task:
    """Drive a run in the background on the workflow engine's task set (`driver`: the coroutine that drives it);
    announce on the WAW event bus."""
    async def go() -> None:
        status = await (driver if driver is not None else runs.drive(h, rid))
        await force_runtime.run_changed(ctx, h, rid)
        if ctx.events is not None:
            ctx.events.publish("global", {"type": "studio.run", "store": name, "run": rid, "status": status})
    return _spawn(ctx, go())


REPLY_REST_SECONDS = 5.0  # a reply answers once its run rests or after this long, the run still driven in the background


@router.post("/stores/{name}/runs", status_code=201)
async def launch(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict), wait: bool = False,
                 ctx: AppContext = Depends(require_auth_mutating)):
    """Launch a frozen workflow revision on frozen input versions (`requestId` makes it idempotent). `wait=true`
    drives it to rest before answering (it waits, is held at a gate or ends)."""
    h, actor = await _host_actor(ctx, name, request)
    on = await asyncio.to_thread(h.session.read, machine.for_launch, ctx, body.get("revision"), body)
    res = await asyncio.to_thread(runs.launch, h, actor, body, on)
    if wait:
        await runs.drive(h, res["run"])
    else:
        _after(ctx, name, h, res["run"])
    return dict(res, status=await asyncio.to_thread(runs.status_of, h, res["run"]))


@router.get("/stores/{name}/runs/{rid}")
def get_run(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return runs.get_run(h, _actor(request, h), rid)


@router.get("/stores/{name}/runs/{rid}/machine")
def run_machine(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    """The machine a run runs on and every command (and agent turn) it ran there, in order."""
    h = _host(ctx, name)
    meta = runs.meta_row(h, _actor(request, h), rid)
    return {"run": rid, "machine": runs.run_machine(meta),
            "calls": machine.calls(h, rid)}


@router.get("/stores/{name}/runs/{rid}/events")
def run_events(name: str, rid: str, request: Request, after: int = 0, limit: int = Query(500, ge=1, le=1000),
               ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    page = runs.events(h, _actor(request, h), rid, after=after, limit=limit)
    return {"events": page, "cursor": page[-1]["cursor"] if page else after, "status": runs.status_of(h, rid)}


@router.get("/stores/{name}/runs/{rid}/stream")
async def run_stream(name: str, rid: str, request: Request, after: int = 0, ctx: AppContext = Depends(require_auth)):
    """Server-sent events of a run's durable event log from a cursor (`after`, or `Last-Event-ID` on reconnect):
    `transition` per event, `status` when the run's status or the gates holding it change (a debugger hold or its
    release moves no status), `end` once it has ended and been read to the end."""
    h, actor = await _host_actor(ctx, name, request)
    await asyncio.to_thread(runs.meta_row, h, actor, rid)
    last = request.headers.get("last-event-id")
    cur = int(last) if last and last.isdigit() else after

    def poll(after: int) -> tuple[list[dict[str, Any]], str, list[str]]:
        return runs.events(h, actor, rid, after=after, limit=200), runs.status_of(h, rid), debug.held_ids(h, rid)

    async def gen():
        nonlocal cur
        seen = None
        yield ": connected\n\n"
        while not await request.is_disconnected():
            page, status, held = await asyncio.to_thread(poll, cur)  # the store is read in a worker thread, not the loop
            for e in page:
                cur = e["cursor"]
                yield f"id: {cur}\nevent: transition\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
            if (status, held) != seen:
                seen = (status, held)
                yield f"event: status\ndata: {json.dumps({'run': rid, 'status': status, 'held': held})}\n\n"
            if status in runs.TERMINAL and not page:
                yield f"event: end\ndata: {json.dumps({'run': rid, 'status': status})}\n\n"
                return
            if not page:
                await asyncio.sleep(STREAM_POLL_SECONDS)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/stores/{name}/runs/{rid}/data")
def run_data(name: str, rid: str, request: Request, invocation: str | None = None,
             ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return runs.data(h, _actor(request, h), rid, invocation)


@router.get("/stores/{name}/runs/{rid}/invocations")
def run_invocations(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return runs.invocation_tree(h, _actor(request, h), rid)


@router.get("/stores/{name}/runs/{rid}/rounds")
def run_round(name: str, rid: str, request: Request, round: int | None = None, loop: str | None = None,
              invocation: str | None = None, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return runs.round_view(h, _actor(request, h), rid, round, loop, invocation)


@router.get("/stores/{name}/runs/{rid}/waits")
def run_waits(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    actor = _actor(request, h)
    runs.meta_row(h, actor, rid)
    return {"waits": runs.waits(h, actor, rid)}


@router.post("/stores/{name}/runs/{rid}/replies")
async def reply(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                wait: bool = False, ctx: AppContext = Depends(require_auth_mutating)):
    """Reply to a wait (`requestId` makes it idempotent: a retried request answers with the recorded admission and
    runs nothing again). The run is driven in the background: the reply answers when the run rests or after
    REPLY_REST_SECONDS with the run still `running` (a machine job of minutes or hours), its status, events and
    machine trace readable meanwhile; `wait=true` drives it to rest before answering."""
    h, actor = await _host_actor(ctx, name, request)
    if wait:
        result = await runs.reply(h, actor, rid, body)
        await force_runtime.run_changed(ctx, h, rid)
        return result
    driver: list[asyncio.Task] = []
    res = await runs.reply(h, actor, rid, body, lambda co: driver.append(_after(ctx, name, h, rid, co)))
    if driver:
        await asyncio.wait(driver, timeout=REPLY_REST_SECONDS)  # never cancels the driver
        res["status"] = await asyncio.to_thread(runs.status_of, h, rid)
    return res


@router.post("/stores/{name}/runs/{rid}/commands")
async def command(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                  ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = await _host_actor(ctx, name, request)
    return await runs.command(h, actor, rid, body)


@router.post("/stores/{name}/runs/{rid}/cancel")
async def cancel(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = await _host_actor(ctx, name, request)
    result = await asyncio.to_thread(runs.cancel, h, actor, rid)
    await force_runtime.run_changed(ctx, h, rid)
    return result


@router.get("/stores/{name}/runs/{rid}/verdicts")
def verdicts(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    actor = _actor(request, h)
    return {"verdicts": runs.verdicts(h, actor, rid), "summary": runs.check_summary(h, actor, rid)}


@router.get("/stores/{name}/runs/{rid}/usage")
def usage(name: str, rid: str, request: Request, cut: int | None = None, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return runs.usage(h, _actor(request, h), rid, cut)


@router.get("/stores/{name}/runs/{rid}/boundaries")
def boundaries(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"boundaries": runs.boundaries(h, _actor(request, h), rid)}


@router.get("/stores/{name}/runs/{rid}/fork/lineage")
def fork_lineage(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return forks.lineage(h, _actor(request, h), rid)


@router.get("/stores/{name}/runs/{rid}/fork/entries")
def fork_entries(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return forks.entries(h, _actor(request, h), rid)


@router.get("/stores/{name}/runs/{rid}/fork/diff")
def fork_diff(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return forks.diff(h, _actor(request, h), rid)


@router.post("/stores/{name}/runs/{rid}/fork/preview")
def fork_preview(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return runs.fork_preview(h, _actor(request, h), rid, body)


@router.post("/stores/{name}/runs/{rid}/fork", status_code=201)
async def fork_launch(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                      wait: bool = False, ctx: AppContext = Depends(require_auth_mutating)):
    h, actor = await _host_actor(ctx, name, request)
    res = await asyncio.to_thread(runs.fork_launch, h, actor, rid, body)
    if wait:
        await runs.drive(h, res["run"])
    else:
        _after(ctx, name, h, res["run"])
    return dict(res, status=await asyncio.to_thread(runs.status_of, h, res["run"]))


# --------------------------------------------------------------------------- access (`access.py`)
@router.get("/stores/{name}/projects/{project}/host-grants")
def host_grants(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)

    def get(db):
        service.require_cap(db, _actor(request, h), project, "read")
        return {"principal": access.HOST, "hostGrants": sorted(access.host_grants(db, project))}
    return h.session.read(get)


@router.post("/stores/{name}/projects/{project}/visibility")
def set_visibility(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(access.set_visibility, _actor(request, h), project, body.get("principal"),
                           body.get("definition"), bool(body.get("visible", False)))


@router.get("/stores/{name}/revisions/{rev}/skill")
def bound_skill(name: str, rev: str, request: Request, path: str = Query(...), digest: str | None = Query(None),
                ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(access.bound_skill, _actor(request, h), rev, path, digest)


@router.get("/stores/{name}/runs/{rid}/tools")
def run_tools(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"calls": access.tool_log(h, _actor(request, h), rid)}


@router.get("/stores/{name}/runs/{rid}/export")
def export_run(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return access.export_run(h, _actor(request, h), rid)


# --------------------------------------------------------------------------- app lifecycle
async def start(ctx: AppContext) -> None:
    """At app start: for every recognized store, complete interrupted launches and resume runs from their
    checkpoints; then time out waits periodically (each opened store's engine `tick`)."""
    from .impls import hostcli
    hostcli.attach(ctx, asyncio.get_running_loop())  # the live provider calls the host's agent CLIs through it
    try:
        if n := await asyncio.to_thread(discussion.clean_inputs, ctx):
            log.info("studio discussions: image files of %d interrupted turn(s) removed", n)
    except OSError as exc:  # pragma: no cover
        log.warning("studio discussions: interrupted turns' image files not removed: %s", exc)
    folder = Path(ctx.settings.state_dir) / "agent-studio"
    for path in sorted(folder.glob("*.sqlite3")) if folder.exists() else []:
        def open_store(path: Path = path) -> tuple[hostmod.Host, set[str]]:
            store.validated(path)
            h = hostmod.host_for(path)
            runs.recover(h)
            return h, force_runtime.enforce_stops(h)
        try:
            h, stopped = await asyncio.to_thread(open_store)
            out = await h.engine.recover(exclude_roots=stopped | h.deferred_roots)
            await force_runtime.reconcile(ctx, h)
            if out.get("resumed") or out.get("matched"):
                log.info("studio store %s: runs recovered: %s", path.name, out)
        except Exception as exc:  # pragma: no cover  an unusable store stays closed; its routes say why
            log.warning("studio store %s not recovered: %s", path.name, exc)

    async def ticker() -> None:
        while True:
            await asyncio.sleep(TICK_SECONDS)
            for h in list(hostmod.open_hosts()):
                try:
                    stopped = await asyncio.to_thread(force_runtime.enforce_stops, h)
                    await runs.resume_deferred(ctx, h, stopped)
                    stopped |= h.deferred_roots
                    await interaction.tick(h, exclude_roots=stopped)  # resolve admitted answers before expiry
                    await runs.tick(h, exclude_roots=stopped)
                    await force_runtime.reconcile(ctx, h)
                except Exception as exc:  # pragma: no cover
                    log.warning("studio tick failed: %s", exc)
    ctx.extra["studio_ticker"] = asyncio.ensure_future(ticker())


async def stop(ctx: AppContext) -> None:
    from .impls import hostcli
    hostcli.detach(ctx)
    t = ctx.extra.pop("studio_ticker", None)
    if t is not None:
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)


from .compose_routes import router as _compose_router  # noqa: E402  (it reads _host and _actor above)
router.include_router(_compose_router)
from .routes_debug import router as debug_router  # noqa: E402  (it reuses _host and _actor above)
router.include_router(debug_router)
from . import interaction  # noqa: E402  the Interaction Panel routes (they reuse this module's helpers)
from .interaction_routes import router as _interaction  # noqa: E402
router.include_router(_interaction)
from . import editors  # noqa: E402  (its routes use this module's store and principal helpers)

router.include_router(editors.router)
from . import data as _data  # noqa: E402  (its routes use this module's store and principal helpers)

router.include_router(_data.router)
from . import catalogview as _catalogview  # noqa: E402  (its routes use this module's store and principal helpers)

router.include_router(_catalogview.router)
from . import force_routes, force_runtime  # noqa: E402

router.include_router(force_routes.router)
