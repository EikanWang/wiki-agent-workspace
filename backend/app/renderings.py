"""An answer in the other form: the per-answer MD | HTML toggle.

Each agent answer is shown as Markdown or as an HTML page, whichever it was written in (html_answers.form_of). The
toggle shows it in the other form: the first time, a one-shot agent run rewrites it (an HTML page for a Markdown
answer, Markdown for an answer with a page) in a session of its own (origin "render", hidden from the session
pickers), read-only, in the discussion's root folder, without adding to the discussion or to its agent's
conversation. The rewrite is kept (message_renderings), so flipping back and forth asks nothing more; which form is
shown is kept with it. The message stays as written, and later turns get the message, not a rendering."""

from __future__ import annotations

import json
import logging
from datetime import timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import html_answers
from .db import iso, utcnow
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, conflict, not_found
from .models import AgentSession, Job, JobEvent, Message, MessageRendering, Thread

router = APIRouter()
log = logging.getLogger("waw.renderings")

ACTIVE = ("queued", "running", "waiting_provider_permission", "waiting_for_session")
QUESTION_CHARS = 4000
ANSWER_CHARS = 60_000
PAGE_CHARS = 20_000  # of a page's text given to a rewrite as Markdown
STARTING_SECONDS = 120  # a rewrite without its job yet is being started (a session is created first)

LEAD = "Rewrite an earlier answer in another form."
TO_HTML = ("Instructions: the user asked to see this answer as an HTML page, so write the page even when the answer is "
           "short or has no particular shape.")
TO_MARKDOWN = ("Instructions: the form of the rewritten answer is Markdown as usual (headings, lists, tables where they help), "
               "with no ```waw-html page and no HTML. Say in text what the page showed (a diagram as a list of its steps "
               "or parts, a comparison as a table).")


def rewrite_prompt(question: str, answer: str, fmt: str) -> str:
    """The prompt of a rewrite of `answer` (the message as written) into `fmt`."""
    from_page = html_answers.form_of(answer) == "html"
    text = html_answers.without_pages(answer, PAGE_CHARS) if from_page else answer
    if len(text) > ANSWER_CHARS:
        text = text[:ANSWER_CHARS].rstrip() + " …"
    parts = [
        LEAD,
        "The user asked (for context; do not answer it again):",
        "<<<QUESTION\n" + (question[:QUESTION_CHARS] or "(not recorded)") + "\nQUESTION>>>",
        "The answer to rewrite" + (" (its HTML page given as the text the page showed)" if from_page else "") + ":",
        "<<<ANSWER\n" + text + "\nANSWER>>>",
        ("Instructions: rewrite this answer; do not answer anew. Keep everything it says, its conclusions, its links "
         "(file paths with their #anchors, URLs) and its citations, and add no facts it does not state. Do not modify "
         "any file and run nothing that changes anything; read a file only if the new form needs a detail the answer "
         "refers to. Reply with the rewritten answer only, without a preface about the rewrite."),
    ]
    if fmt == "html":
        parts += [TO_HTML, html_answers.instructions()]
    else:
        parts.append(TO_MARKDOWN)
    return "\n\n".join(parts)


def _view(s: Session, r: MessageRendering) -> dict[str, Any]:
    """A rendering for the API. A rewrite whose job ended without telling it (the server stopped) is read from the job."""
    status, content, code, message = r.status, r.content or "", None, None
    job = s.get(Job, r.job_id) if r.job_id else None
    if status in ACTIVE:
        if job is None and r.job_id is None and _recent(r):
            pass  # (its run is being started)
        elif job is None:
            status = "interrupted"
        elif job.status == "completed":
            status, content = "completed", _final_text(s, job.id)
        elif job.status not in ACTIVE:
            status = job.status
    if status in ("failed", "cancelled", "interrupted") and job is not None:
        code, message = job.error_code, job.error_message
    return {"format": r.format, "status": status, "content": content if status == "completed" else "", "job_id": r.job_id,
            "shown": bool(r.shown), "error_code": code, "error_message": message, "updated_at": iso(r.updated_at)}


def _recent(r: MessageRendering) -> bool:
    at = r.updated_at
    if at is None:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return utcnow() - at < timedelta(seconds=STARTING_SECONDS)


def _final_text(s: Session, job_id: str) -> str:
    ev = s.query(JobEvent).filter_by(job_id=job_id, type="completed").order_by(JobEvent.seq.desc()).first()
    try:
        return (json.loads(ev.payload_json).get("text") or "") if ev else ""
    except ValueError:
        return ""


def _state(m: Message, rows: list[dict[str, Any]]) -> dict[str, Any]:
    form = html_answers.form_of(m.content)
    shown = next((r["format"] for r in rows if r["shown"] and r["format"] != form), form)
    return {"form": form, "shown": shown, "renderings": [r for r in rows if r["format"] != form]}


def forms_of(s: Session, messages: list[Message]) -> dict[str, dict[str, Any]]:
    """{agent message id: {form, shown, renderings}} of a discussion's completed answers."""
    ids = [m.id for m in messages if m.role == "agent" and m.status == "completed"]
    rows: dict[str, list[dict[str, Any]]] = {}
    if ids:
        for r in s.query(MessageRendering).filter(MessageRendering.message_id.in_(ids)).all():
            rows.setdefault(r.message_id, []).append(_view(s, r))
    return {m.id: _state(m, rows.get(m.id, [])) for m in messages if m.id in ids}


def _answer(s: Session, thread_id: str, message_id: str) -> Message:
    m = s.get(Message, message_id)
    if m is None or m.thread_id != thread_id or m.role != "agent":
        raise not_found("agent message not found", "MESSAGE_NOT_FOUND")
    return m


def form_state(ctx: AppContext, thread_id: str, message_id: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        m = _answer(s, thread_id, message_id)
        return {"message_id": m.id, **forms_of(s, [m]).get(m.id, {"form": html_answers.form_of(m.content), "shown": None, "renderings": []})}


async def show(ctx: AppContext, thread_id: str, message_id: str, fmt: str) -> dict[str, Any]:
    """Show the answer in `fmt`: as written, a rewrite made before, or a new rewrite (also when the last one failed)."""
    with ctx.db.write() as s:
        m = _answer(s, thread_id, message_id)
        if m.status != "completed":
            raise conflict("MESSAGE_NOT_COMPLETED", f"the answer is {m.status}")
        original = html_answers.form_of(m.content)
        rows = {r.format: r for r in s.query(MessageRendering).filter_by(message_id=message_id).all()}
        for r in rows.values():
            r.shown = r.format == fmt != original
        row = rows.get(fmt)
        again = fmt != original and (row is None or _view(s, row)["status"] not in ("completed", *ACTIVE))
        question = ""
        if again:
            asked = s.query(Message).filter(Message.thread_id == thread_id, Message.role == "user",
                                            Message.created_at <= m.created_at).order_by(Message.created_at.desc()).first()
            question = asked.content if asked else ""
            if row is None:
                row = MessageRendering(message_id=message_id, format=fmt, shown=True)
                s.add(row)
            row.status, row.content, row.job_id, row.updated_at = "queued", "", None, utcnow()
        answer, source_session = m.content, m.session_id
    if again:
        try:
            job_id = await _start(ctx, thread_id, message_id, fmt, rewrite_prompt(question, answer, fmt), source_session)
        except ApiError as exc:
            with ctx.db.write() as s:
                r = s.get(MessageRendering, (message_id, fmt))
                if r is not None:
                    r.status = "failed"
            raise exc
        with ctx.db.write() as s:
            r = s.get(MessageRendering, (message_id, fmt))
            if r is not None and r.job_id is None:
                r.job_id = job_id
    return form_state(ctx, thread_id, message_id)


async def _start(ctx: AppContext, thread_id: str, message_id: str, fmt: str, prompt: str, source_session: str | None) -> str:
    """The rewrite's run: a fresh session of the provider (and model) that gave the answer, else the default agent."""
    from .sessions import SessionService

    if ctx.jobs is None or ctx.providers is None:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "agents are not available")
    with ctx.db.read() as s:
        source = s.get(AgentSession, source_session) if source_session else None
    provider = source.provider if source is not None and source.provider in ctx.providers.adapters else None
    if provider is not None and not (await ctx.providers.capabilities(provider)).available:
        provider = None  # (e.g. a chat run by a machine's own CLI)
    provider = provider or ctx.providers.default_provider()
    if not provider:
        raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
    sess = await SessionService(ctx).create_for_provider(provider, f"Answer as {'HTML' if fmt == 'html' else 'Markdown'}", inherit_from=source)
    with ctx.db.write() as s:
        row = s.get(AgentSession, sess.id)
        if row is not None:
            row.origin = "render"
    root = ctx.workspace_root or ctx.settings.workspace_root

    async def on_complete(job_id: str) -> None:
        with ctx.db.write() as s:
            r = s.get(MessageRendering, (message_id, fmt))
            if r is None or r.job_id not in (None, job_id):
                return  # (a newer rewrite took its place)
            job = s.get(Job, job_id)
            r.status = job.status if job is not None else "failed"
            r.content = _final_text(s, job_id) if r.status == "completed" else ""
            r.job_id = job_id

    context = {"_cwd": str(root), "_read_only": True, "answer_format": fmt, "rendering_of": message_id}
    return ctx.jobs.enqueue_turn(session_id=sess.id, thread_id=thread_id, prompt=prompt, context=context,
                                 agent_message_id=None, kind="render", on_complete=on_complete)


class FormIn(BaseModel):
    format: Literal["markdown", "html"]


@router.get("/threads/{thread_id}/messages/{message_id}/form")
def get_form(thread_id: str, message_id: str, ctx: AppContext = Depends(require_auth)) -> dict[str, Any]:
    """The form an answer was written in, the form shown, and its rewrites (each with its status)."""
    return form_state(ctx, thread_id, message_id)


@router.post("/threads/{thread_id}/messages/{message_id}/form")
async def post_form(thread_id: str, message_id: str, body: FormIn, ctx: AppContext = Depends(require_auth_mutating)) -> dict[str, Any]:
    """Show an answer in this form; rewrites it when there is no rewrite in that form yet (or the last one failed)."""
    with ctx.db.read() as s:
        if s.get(Thread, thread_id) is None:
            raise not_found("thread not found", "THREAD_NOT_FOUND")
    return await show(ctx, thread_id, message_id, body.format)
