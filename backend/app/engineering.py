"""/engineering/* — Engineering: repositories, their GitHub backlog and own tasks worked through by Agent Force teams,
with pull requests, feedback, revisions and merges. The server's owner signed in with GitHub only. The work itself is
in engineering_queue.py (docs/ENGINEERING_QUEUE.md)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, Request

from . import engineering_queue as q
from .deps import AppContext
from .errors import ApiError
from .github_hub import require_owner, require_owner_mutating as owner_write
from .studio.store import STORE_NAME


def require_owner_mutating(auth=Depends(owner_write)):
    q.require_recovery(q.state(auth[0]).get('recovery_failed', False))
    return auth

router = APIRouter(prefix="/engineering")

ACTIONS = q.ACTIONS


def _body(body: Any) -> dict[str, Any]:
    if body is None:
        return {}
    if not isinstance(body, dict):
        raise ApiError(400, "VALIDATION_ERROR", "a JSON object")
    return body


def _stores(ctx: AppContext) -> list[dict[str, Any]]:
    """The Agent Studio workspaces (stores) a repository's team can come from."""
    from .studio.routes import list_stores
    return [{"name": s["name"], "ready": bool(s.get("ready"))} for s in list_stores(ctx)["stores"]]


@router.get("")
async def engineering(request: Request, auth: tuple[AppContext, str] = Depends(require_owner)):
    ctx = auth[0]
    out = q.overview(ctx)
    teams, errors = await q.teams(request.app)
    out["teams"] = teams
    out["default_store"] = ctx.settings.studio_store
    try:
        out["stores"] = await asyncio.to_thread(_stores, ctx)
    except Exception as exc:  # noqa: BLE001 - reported to the owner, the rest of the page still works
        out["stores"] = []
        errors = [*errors, f"Agent Studio workspaces: {q._err(exc)}"]
    if errors:
        out["errors"] = errors
    return out


def _store(v: Any) -> str | None:
    if not isinstance(v, str) or (v and not STORE_NAME.fullmatch(v)):
        raise ApiError(400, "VALIDATION_ERROR", "store: an Agent Studio workspace name", location="store")
    return v or None


@router.get("/projects")
async def projects(request: Request, store: str = "", auth: tuple[AppContext, str] = Depends(require_owner)):
    """The projects of the Studio workspace `store` (by default the configured one) a team can be added to."""
    return await q.adapter("force").projects(request.app, _store(store))


@router.post("/teams")
async def provision(request: Request, body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    b = _body(body)
    for key in ("project_id", "name", "provider", "model", "variant"):
        if not isinstance(b.get(key, ""), str):
            raise ApiError(400, "VALIDATION_ERROR", f"{key}: a string", location=key)
    if not b.get("project_id", "").strip():
        raise ApiError(400, "VALIDATION_ERROR", "choose a project", location="project_id")
    limit = b.get("timeoutSeconds")  # each live call's time limit, as a live Model allows (none: the team's 3500 s)
    if limit is not None and (type(limit) is not int or not 10 <= limit <= 3500):
        raise ApiError(400, "VALIDATION_ERROR", "timeoutSeconds: a whole number from 10 to 3500", location="timeoutSeconds")
    store = _store(b.get("store", ""))
    live = {"provider": b["provider"], "model": b.get("model", "")} if b.get("provider") else None
    if live and b.get("variant", "").strip():  # the model's reasoning level (none: its default)
        live["variant"] = b["variant"].strip()
    if live and limit is not None:
        live["timeoutSeconds"] = limit
    team = await q.adapter("force").provision(request.app, b["project_id"], live, b.get("name", "").strip() or "Engineering issues",
                                              store=store)
    q.notify(auth[0])
    return team


@router.post("/repos/{rid}/triage")
async def triage(rid: str, request: Request, body: Any = Body(None),
                 auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ids = _body(body).get("ids")
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise ApiError(400, "VALIDATION_ERROR", "ids: a list of item ids", location="ids")
    with auth[0].db.read() as s:
        repo = q.repo_dict(q._repo(s, rid))
        rows = {i.id: i for i in q._repo_items(s, rid)}
        if not set(ids) <= rows.keys():
            raise ApiError(400, "VALIDATION_ERROR", "ids: items of this repository", location="ids")
        items = [q.item_dict(rows[i]) for i in ids]
    return {"suggestions": await q.adapter("triage").triage(request.app, repo, items)}


@router.get("/repos/{rid}/usage")
async def usage(rid: str, request: Request, auth: tuple[AppContext, str] = Depends(require_owner)):
    return await q.repo_usage(request.app, rid)


@router.post("/repos")
def add_repo(body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    b = _body(body)
    return q.create_repo(auth[0], b.get("slug"), b.get("path"), b.get("base"))


@router.post("/repos/{rid}")
def repo_settings(rid: str, body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return q.update_repo(auth[0], rid, _body(body))


@router.delete("/repos/{rid}")
def remove_repo(rid: str, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return q.delete_repo(auth[0], rid)


@router.post('/repos/{rid}/replace-checkout')
async def replace_checkout(rid: str, body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return await q.replace_checkout(auth[0], rid, _body(body).get('path'))


@router.post("/repos/{rid}/sync")
async def sync(rid: str, request: Request, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return await q.sync_repo(request.app, rid)


@router.post("/repos/{rid}/tasks")
def add_task(rid: str, body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    b = _body(body)
    queue = b.get("queue", True)
    if not isinstance(queue, bool):
        raise ApiError(400, "VALIDATION_ERROR", "queue: true or false", location="queue")
    return q.create_task(auth[0], rid, b.get("title"), b.get("body"), queue)


@router.post("/repos/{rid}/dispatch")
async def dispatch(rid: str, request: Request, body: Any = Body(None), auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Bulk dispatch: queue the listed items (`ids`), or every backlog item of the repository."""
    ctx = auth[0]
    b = _body(body)
    ids = b.get("ids")
    observations = b.get('observation', {})
    if not isinstance(observations, dict) or not all(isinstance(v, str) for v in observations.values()):
        raise ApiError(400, 'VALIDATION_ERROR', 'observation: a map of item ids to tokens', location='observation')
    if ids is not None and (not isinstance(ids, list) or len(ids) > 5000 or not all(isinstance(x, str) for x in ids)):
        raise ApiError(400, "VALIDATION_ERROR", "ids: a list of item ids", location="ids")
    with ctx.db.read() as s:
        q._repo(s, rid)
        rows = q._repo_items(s, rid)
        pick = {i.id: i.status for i in rows if (i.id in ids if ids is not None else i.status == 'backlog')}
    if ids is not None and len(pick) != len(set(ids)):
        raise ApiError(400, "VALIDATION_ERROR", "ids: items of this repository", location="ids")
    results = {'queued': [], 'merged': [], 'released': [], 'skipped': [], 'statuses': {}}
    for iid, prior in pick.items():
        try:
            row = await q.queue_item(request.app, iid, observations.get(iid, ''))
            status = results['statuses'][iid] = row['status']
            if status == prior or status == 'held':
                results['skipped'].append(dict(id=iid, code=row['reason_code'], message=row['detail']))
            else:
                results[status if status in ('queued', 'merged') else 'released'].append(iid)
        except ApiError as exc:
            with ctx.db.read() as s:
                current = s.get(q.Item, iid)
                results['statuses'][iid] = current.status if current else None
            results['skipped'].append({"id": iid, "code": exc.code, "message": exc.message})
    return results


@router.post("/items/{iid}/{action}")
async def item_action(iid: str, action: str, request: Request, body: Any = Body(None),
                      auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx, app = auth[0], request.app
    b = _body(body)
    if action not in ACTIONS:
        raise ApiError(404, "NOT_FOUND", f"unknown action {action}")
    if action == "queue":
        return await q.queue_item(app, iid, b.get('observation', ''))
    if action == "hold":
        return q.hold_item(ctx, iid)
    if action == "retry":
        return q.retry_item(ctx, iid)
    if action == "revise":
        return q.revise_item(ctx, iid, b.get("feedback"))
    if action == "edit":
        return q.edit_item(ctx, iid, b)
    if action == "publish":
        return await q.publish_item(app, iid)
    if action == "merge":
        return await q.merge_item(app, iid)
    if action == "ready":
        return await q.ready_item(app, iid)
    if action == 'release-launch':
        return await q.release_launch(app, iid)
    try:
        return (await q.refresh_item(app, iid, abandon=action == 'abandon', number=b.get('pr_number'),
                                     observation=b.get('observation', ''))) or {'ok': True}
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ApiError(502, "REFRESH_FAILED", q._err(exc)) from exc
