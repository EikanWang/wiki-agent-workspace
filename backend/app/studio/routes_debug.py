"""HTTP routes of the Agent Studio debugger (`debug.py`), mounted on the studio router: stepping and gates, the
run-wide hold, commit cuts (pin, compare, history, watch, find producer), navigation, back to a draft and run
comparison."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request

from ..deps import AppContext, require_auth, require_auth_mutating
from ..errors import ApiError
from . import debug, runs
from .routes import _actor, _host, _host_actor

router = APIRouter()
RUN = "/stores/{name}/runs/{rid}"


@router.post(RUN + "/step")
async def step(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
               ctx: AppContext = Depends(require_auth_mutating)):
    """Step Into, Over or Out (`mode`) from the held gate (`gate`, `requestId`, optional `head`)."""
    h, actor = await _host_actor(ctx, name, request)
    if body.get("mode") not in debug.MODES:
        raise ApiError(400, "bad_request", "mode is into, over or out", location="mode")
    return await debug.command(h, actor, rid, dict(body, command="step"))


@router.get(RUN + "/gates")
def gates(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    actor = _actor(request, h)
    runs.meta_row(h, actor, rid)
    return {"gates": debug.held_gates(h, rid), "step": debug.step_status(h, actor, rid, checked=True)}


@router.get(RUN + "/step")
def step_status(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"step": debug.step_status(h, _actor(request, h), rid)}


@router.post(RUN + "/hold")
def hold(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
         ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return debug.hold_run(h, _actor(request, h), rid, body)


@router.get(RUN + "/cut")
def cut(name: str, rid: str, request: Request, at: str | None = None, ctx: AppContext = Depends(require_auth)):
    """The run at one commit cut (`at`: an event cursor or a pinned token; none: follow the latest commit)."""
    h = _host(ctx, name)
    return debug.cut(h, _actor(request, h), rid, int(at) if at is not None and at.isdigit() else at)


@router.post(RUN + "/pin")
def pin(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
        ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return debug.pin(h, _actor(request, h), rid, body)


@router.get(RUN + "/cuts/compare")
def compare_cuts(name: str, rid: str, request: Request, a: str = Query(...), b: str = Query(...),
                 ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return debug.compare_cuts(h, _actor(request, h), rid, *(int(x) if x.isdigit() else x for x in (a, b)))


@router.get(RUN + "/history")
def history(name: str, rid: str, request: Request, direction: str, at: str | None = None,
            ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return debug.history(h, _actor(request, h), rid, int(at) if at is not None and at.isdigit() else at, direction)


@router.post(RUN + "/watch")
def watch(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
          ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return debug.watch(h, _actor(request, h), rid, body)


@router.get(RUN + "/producer/{version}")
def producer(name: str, rid: str, version: str, request: Request, at: str | None = None,
             ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return debug.producer(h, _actor(request, h), rid, version, int(at) if at is not None and at.isdigit() else at)


@router.post(RUN + "/draft", status_code=201)
def to_draft(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
             ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return debug.to_draft(h, _actor(request, h), rid, body)


@router.post("/stores/{name}/compare")
def compare_runs(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth)):
    """Any two runs of the store (`a`, `b`: a run id or {run, callPath?, loop?, round?}) aligned by stable id."""
    h = _host(ctx, name)
    return debug.compare_runs(h, _actor(request, h), body)


@router.post(RUN + "/navigate")
def navigate(name: str, rid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
             ctx: AppContext = Depends(require_auth)):
    """Navigate a run tree (a read): open, producer, back, previousRound, nextRound, parent, view, live
    (`debug.navigate`); `selection` is the token of the current selection."""
    h = _host(ctx, name)
    return debug.navigate(h, _actor(request, h), rid, body)
