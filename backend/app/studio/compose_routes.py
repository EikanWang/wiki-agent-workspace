"""The Agent Studio composition API under /api/v1/studio (`compose.py`): convert an Agent leaf, extract a part of a
graph, preview, commit and roll back the binding of one site, the site's history, the library with compatibility, a
body's effective authority, and export (a project or one revision), import preview and import. Included by `routes.py`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request

from ..deps import AppContext, require_auth, require_auth_mutating
from . import compose
from .routes import _actor, _host

router = APIRouter()


@router.post("/stores/{name}/drafts/{draft}/convert", status_code=201)
def convert(name: str, draft: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
            ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(compose.convert, _actor(request, h), {**body, "draft": draft})


@router.post("/stores/{name}/drafts/{draft}/extract")
def extract(name: str, draft: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
            ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    call = h.session.read if body.get("preview") else h.session.write
    return call(compose.extract, _actor(request, h), {**body, "draft": draft})


@router.post("/stores/{name}/revisions/{rev}/binding/preview")
def preview_binding(name: str, rev: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                    ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.read(compose.preview_binding, _actor(request, h), {**body, "revision": rev})


@router.post("/stores/{name}/revisions/{rev}/binding", status_code=201)
def commit_binding(name: str, rev: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(compose.commit_binding, _actor(request, h), {**body, "revision": rev})


@router.post("/stores/{name}/revisions/{rev}/binding/rollback", status_code=201)
def rollback(name: str, rev: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
             ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(compose.rollback, _actor(request, h), {**body, "revision": rev})


@router.get("/stores/{name}/revisions/{rev}/binding/history")
def site_history(name: str, rev: str, request: Request, site: str = Query(...),
                 ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return {"history": h.session.read(compose.site_history, _actor(request, h), rev, site)}


@router.get("/stores/{name}/projects/{project}/library")
def library(name: str, project: str, request: Request, q: str | None = None, kind: str | None = None,
            revision: str | None = None, site: str | None = None, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(compose.library, _actor(request, h), project, q, kind, revision, site)


@router.post("/stores/{name}/projects/{project}/authority")
def authority(name: str, project: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
              ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return {"authority": h.session.read(compose.authority, _actor(request, h), project, body.get("body") or {})}


@router.get("/stores/{name}/projects/{project}/export")
def export_project(name: str, project: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(compose.export_project, _actor(request, h), project)


@router.get("/stores/{name}/revisions/{rev}/export")
def export_revision(name: str, rev: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    return h.session.read(compose.export_revision, _actor(request, h), rev)


@router.post("/stores/{name}/imports/preview")
def preview_import(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(compose.preview_import, _actor(request, h), body)


@router.post("/stores/{name}/imports", status_code=201)
def import_project(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                   ctx: AppContext = Depends(require_auth_mutating)):
    h = _host(ctx, name)
    return h.session.write(compose.import_project, _actor(request, h), body)
