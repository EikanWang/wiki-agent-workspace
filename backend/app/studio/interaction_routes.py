"""The Interaction Panel API under /api/v1/studio (included by `routes.py`): send one message to the selected Run
Time target, list a run's open clarification questions, answer one (202 with its receipt) and read the transcript at
an event cut. Every route delegates to `interaction`; authentication, CSRF and principals are `routes`' own."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from ..deps import AppContext, require_auth, require_auth_mutating
from . import interaction, runs
from .routes import _actor, _after, _host

router = APIRouter()  # included under /studio by routes.router


@router.post("/stores/{name}/messages", status_code=201)
async def send(name: str, request: Request, body: dict[str, Any] = Body(default_factory=dict), wait: bool = False,
               ctx: AppContext = Depends(require_auth_mutating)):
    """Freeze one message ({target, project, revision, port?, message, requestId, correctionOf?}) and launch its run.
    `wait=true` drives it to rest before answering."""
    h = _host(ctx, name)
    res = await asyncio.to_thread(interaction.send, h, _actor(request, h), body)
    if wait:
        await runs.drive(h, res["run"])
        await interaction.tick(h)
    else:
        _after(ctx, name, h, res["run"])
    return dict(res, status=runs.status_of(h, res["run"]))


@router.get("/stores/{name}/runs/{rid}/questions")
async def questions(name: str, rid: str, request: Request, ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    await interaction.tick(h)
    return {"questions": interaction.questions(h, _actor(request, h), rid)}


@router.post("/stores/{name}/runs/{rid}/waits/{wid}/answers")
async def answer(name: str, rid: str, wid: str, request: Request, body: dict[str, Any] = Body(default_factory=dict),
                 ctx: AppContext = Depends(require_auth_mutating)):
    """{requestId, questionId, expectedWaitRevision, subjectDigest, answer: {text, attachmentRefs}} → 202 receipt."""
    h = _host(ctx, name)
    await interaction.tick(h)
    res = await interaction.answer(h, _actor(request, h), rid, wid, body)
    return JSONResponse(res, status_code=202)


@router.get("/stores/{name}/runs/{rid}/transcript")
async def transcript(name: str, rid: str, request: Request, cut: int | None = None,
                     ctx: AppContext = Depends(require_auth)):
    h = _host(ctx, name)
    if cut is None:
        await interaction.tick(h)
    return interaction.transcript(h, _actor(request, h), rid, cut)
