"""Studio project task forces. Only the signed-in local owner may authorize workflow workspaces."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request

from ..deps import AppContext, require_auth, require_auth_mutating
from . import force_catalog, force_insights, force_runtime as runtime, force_starter, service
from .routes import _actor, _host, _host_actor

router = APIRouter(prefix='/stores/{name}/projects/{project}/task-forces')


def _access(db, fn, actor, project, cap, body=None):
    runtime.require(db, actor, project, cap)
    if body is None:
        return fn(db, actor, project)
    if body.get('requestId') is None:
        raise service.bad('A requestId is required.', location='requestId')
    return fn(db, actor, project, body)


@router.get('')
def catalog(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(_access, force_catalog.catalog, _actor(request, h), project, 'read')


@router.post('')
def save(name: str, project: str, request: Request, body: dict[str, Any],
         ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(_access, force_catalog.save, _actor(request, h), project, 'edit', body)


@router.post('/starter')
def starter(name: str, project: str, request: Request, body: dict[str, Any],
            ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(_access, force_starter.create, _actor(request, h), project, 'edit', body)


@router.get('/insights')
def insights(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(_access, force_insights.insights, _actor(request, h), project, 'read')


@router.post('/insights')
def lesson(name: str, project: str, request: Request, body: dict[str, Any],
           ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(_access, force_insights.update, _actor(request, h), project, 'edit', body)


@router.get('/missions')
def history(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(runtime.history, _actor(request, h), project)


@router.get('/missions/{mid}')
def mission(name: str, project: str, mid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(runtime.read, _actor(request, h), project, mid)


async def _change(ctx, name, request, project, mid, body):
    h, actor = await _host_actor(ctx, name, request)
    if body.get('requestId') is None:
        raise service.bad('A requestId is required.', location='requestId')
    m = await asyncio.to_thread(h.session.write, runtime.change, actor, project, mid, body)
    runtime.wake(ctx, h, project, m['id'])
    return m


@router.post('/missions', status_code=201)
async def launch(name: str, project: str, request: Request, body: dict[str, Any],
                 ctx: AppContext = Depends(require_auth_mutating)):
    return await _change(ctx, name, request, project, None, body)


@router.post('/missions/{mid}')
async def act(name: str, project: str, mid: str, request: Request, body: dict[str, Any],
              ctx: AppContext = Depends(require_auth_mutating)):
    return await _change(ctx, name, request, project, mid, body)
