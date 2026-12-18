"""The Interaction Panel API under /api/v1/studio (included by `routes.py`): send one message to the selected Run
Time target, list a run's open clarification questions, answer one (202 with its receipt) and read the transcript at
an event cut. Every route delegates to `interaction`; authentication, CSRF and principals are `routes`' own."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from ..deps import AppContext, require_auth, require_auth_mutating
from . import force_runtime, interaction, machine, runs
from .routes import _after, _host_actor

router = APIRouter()  # included under /studio by routes.router


@router.post("/stores/{name}/messages", status_code=201)
async def send(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict), wait: bool = False,
               ctx: AppContext = Depends(require_auth_mutating)):
    """Freeze one message ({target, project, revision, port?, message, requestId, correctionOf?}) and launch its run.
    `wait=true` drives it to rest before answering."""
    h, actor = await _host_actor(ctx, name, request)
    on = await asyncio.to_thread(h.session.read, machine.for_launch, ctx, body.get("revision"),
                                 {k: body[k] for k in ("machine",) if k in body})
    res = await asyncio.to_thread(interaction.send, h, actor, body, on)
    if wait:
        await runs.drive(h, res["run"])
        await interaction.tick(h)
    else:
        _after(ctx, name, h, res["run"])
    return dict(res, status=await asyncio.to_thread(runs.status_of, h, res["run"]))


@router.get("/stores/{name}/runs/{rid}/questions")
async def questions(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h, actor = await _host_actor(ctx, name, request)
    await interaction.tick(h)
    return {"questions": await asyncio.to_thread(interaction.questions, h, actor, rid)}


@router.post("/stores/{name}/runs/{rid}/waits/{wid}/answers")
async def answer(name: str, rid: str, wid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    """{requestId, questionId, expectedWaitRevision, subjectDigest, answer: {text, attachmentRefs}} → 202 receipt."""
    h, actor = await _host_actor(ctx, name, request)
    await interaction.tick(h)
    res = await interaction.answer(h, actor, rid, wid, body)
    await force_runtime.run_changed(ctx, h, rid)
    return JSONResponse(res, status_code=202)


@router.get("/stores/{name}/runs/{rid}/transcript")
async def transcript(name: str, rid: str, request: Request, cut: int | None = None,
                     ctx: AppContext = Depends(require_auth)):
    h, actor = await _host_actor(ctx, name, request)
    if cut is None:
        await interaction.tick(h)
    return await asyncio.to_thread(interaction.transcript, h, actor, rid, cut)


@router.get("/stores/{name}/inputs/{ver}/items/{index}")
async def input_item(name: str, ver: str, index: int, request: Request, ctx: AppContext = Depends(require_auth)):
    """The content of item `index` of a frozen MixedMessage version (read access to its project): a picture as its
    image type, a document as plain UTF-8 text (never rendered as its own type on this origin). A version of any
    other type has no items here (404)."""
    from fastapi.responses import Response

    from . import message_items, service

    h, actor = await _host_actor(ctx, name, request)

    def get(db):
        service.input_version(db, actor, ver)  # (404, or 403 without read on its project)
        return message_items.item_of(db, ver, index)
    item, raw = await asyncio.to_thread(h.session.read, get)
    safe = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, max-age=31536000, immutable"}
    if "sha256" in item:
        if raw is None:
            raise service.missing("the picture is no longer stored")
        return Response(raw, media_type=item["mediaType"], headers=safe)
    return Response(str(item.get("text") or ""), media_type="text/plain; charset=utf-8", headers=safe)
