"""HTML answers: a second answer format next to Markdown.

In HTML mode the agent is asked to give an answer that has a shape (options to compare, a flow, data, a report on
its work) as one self-contained page in a closing ```waw-html block. The app shows the page in the conversation in a
sandboxed frame: the page is served from here with a Content-Security-Policy that gives it an origin of its own (no
cookies, no API), no network and only inline scripts. Short answers stay Markdown in either mode.

The form is chosen per conversation (threads.answer_format, the composer's MD | HTML switch); a new conversation starts
with the account's default (kv answer_format_default:<identity>, the account menu). An answer already given can be
seen in the other form too (renderings.py)."""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from html import unescape
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import forbidden, not_found
from .kv import kv_get, kv_put
from .models import Message, MessageRendering, Thread

router = APIRouter()
log = logging.getLogger("waw.html_answers")

FORMATS = ("markdown", "html")

# ```waw-html … </html> ``` — the page ends at its </html>, so ``` inside the page (a code sample) does not end it;
# a missing closing fence at the very end of the answer is accepted
_BLOCK_RE = re.compile(r"^```waw-html[ \t]*\r?\n([\s\S]*?</html>)\s*(?:```[ \t]*(?=\r?\n|\Z)|\Z)", re.M | re.I)
_OPEN_RE = re.compile(r"^```waw-html[ \t]*$", re.M | re.I)
_TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.I)
_DROP_RE = re.compile(r"<(script|style|title|svg)\b[\s\S]*?</\1\s*>|<!--[\s\S]*?-->|<!doctype[^>]*>", re.I)
PAGE_TEXT_CHARS = 4000  # of a page's text kept as context for later turns

# The instructions live in the skill agent_skills/html-answers/SKILL.md (with the page's base.css and base.js next to it),
# so they can be read, edited and used outside the app as one skill. The app sends its body up to "## Outside Wiki Agent
# Workspace" with every turn in HTML mode, between a lead and a trailer of its own. Read when used: an edit counts at once.
SKILL_DIR = Path(__file__).parent / "agent_skills" / "html-answers"
_OUTSIDE = "## Outside Wiki Agent Workspace"
LEAD = ("Instructions: the form of this answer is an HTML page. The user chose HTML answers: the app shows a page you write inside the "
        "conversation, and they read that instead of a long text.")
TRAILER = ("All other instructions above still apply (when to change files, how to refer to files). "
           "After the block write only a closing section that those instructions require.")
FALLBACK = ("Write a summary of at most four sentences, then one ```waw-html block with a complete self-contained HTML page "
            "(<!doctype html> … </html>, inline styles and scripts only, nothing from the network).")


@lru_cache(maxsize=16)
def _read_cached(name: str, mtime_ns: int) -> str:
    return (SKILL_DIR / name).read_text(encoding="utf-8")


def skill_file(name: str) -> str:
    """A file of the skill ("" when it is missing: logged, and the app goes on without it)."""
    try:
        return _read_cached(name, (SKILL_DIR / name).stat().st_mtime_ns)
    except OSError as e:
        log.warning("html answers: skill file %s unreadable: %s", name, e)
        return ""


def skill_body() -> str:
    """What the app sends of the skill: without its frontmatter and title, up to the section for use outside the app."""
    text = re.sub(r"^---\s*\n.*?\n---\s*\n", "", skill_file("SKILL.md"), count=1, flags=re.S)
    text = text.split(_OUTSIDE, 1)[0]
    return re.sub(r"^\s*# [^\n]*\n", "", text, count=1).strip()


def instructions() -> str:
    return f"{LEAD}\n\n{skill_body() or FALLBACK}\n\n{TRAILER}"


MARKDOWN_NOTE = "Instructions: the form of this answer is Markdown as usual, with no ```waw-html page (the user switched back from HTML answers)."


DEFAULT_KEY = "answer_format_default:"


def account_default(ctx: AppContext) -> str:
    """The form new conversations of the signed-in account start with (an old session without identity: the token's)."""
    v = kv_get(ctx, DEFAULT_KEY + (ctx.identity or "token"), "markdown")
    return v if v in FORMATS else "markdown"


def requested(ctx: AppContext, asked: str | None, stored: str | None) -> tuple[str, str | None]:
    """The form a turn asks for, and the form its conversation keeps from now on (None: what it has). A form named by
    the request (body, else the older X-Answer-Format header) is the conversation's from then on; otherwise the
    conversation's own form, else the account's default."""
    explicit = asked or ctx.answer_format
    if explicit in FORMATS:
        return explicit, explicit
    return (stored if stored in FORMATS else account_default(ctx)), None


def form_of(text: str) -> str:
    """The form an answer was written in: html when it has a page (also one that never ended)."""
    return "html" if _OPEN_RE.search(text or "") else "markdown"


def effective(requested: str | None, *, structured: bool = False) -> str:
    """The format of a turn's answer. A turn whose answer the app reads itself (a review's comments, a handoff, a
    chat turned into wiki pages) stays Markdown."""
    return "html" if requested == "html" and not structured else "markdown"


def with_format(prompt: str, fmt: str, prior: list[dict[str, str]] | None = None) -> str:
    """The prompt with the answer format at its end. Markdown is the default and adds nothing, except right after
    an HTML answer in the same discussion (the agent would go on writing pages)."""
    if fmt == "html":
        return prompt + "\n\n" + instructions()
    last = next((m["content"] for m in reversed(prior or []) if m.get("role") == "agent"), "")
    if _OPEN_RE.search(last or ""):
        return prompt + "\n\n" + MARKDOWN_NOTE
    return prompt


def pages(text: str) -> list[str]:
    """The complete pages of an answer, in order."""
    return [m.group(1) for m in _BLOCK_RE.finditer(text or "")]


def title(html: str) -> str:
    m = _TITLE_RE.search(html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", m.group(1))).strip()[:120] if m else ""


def page_text(html: str, limit: int = PAGE_TEXT_CHARS) -> str:
    """What a page says, without its markup, styles and scripts."""
    body = _DROP_RE.sub(" ", html)
    body = re.sub(r"<(?:br|/p|/div|/li|/tr|/h[1-6]|/section|/summary|/details)\b[^>]*>", "\n", body, flags=re.I)
    body = unescape(re.sub(r"<[^>]*>", " ", body))
    lines = [re.sub(r"[ \t\r\f\v]+", " ", x).strip() for x in body.split("\n")]
    out = "\n".join(x for x in lines if x)
    return out if len(out) <= limit else out[:limit].rstrip() + " …"


def without_pages(text: str, limit: int = PAGE_TEXT_CHARS) -> str:
    """An answer as context for a later turn: each page replaced by what it says (the summary before it stays)."""
    def note(m: re.Match[str]) -> str:
        said = page_text(m.group(1), limit)
        return "[an HTML page was shown to the user here; its text:]\n" + said + "\n[end of the page]" if said else "[an HTML page was shown to the user here]"

    return _BLOCK_RE.sub(note, text or "")


def trim_prior(prior: list[dict[str, str]] | None) -> list[dict[str, str]] | None:
    if not prior:
        return prior
    return [{**m, "content": without_pages(m["content"])} if m.get("role") == "agent" else m for m in prior]


# What a page may do: run its own inline scripts and styles and show data: / blob: pictures. `sandbox` without
# allow-same-origin gives it an origin of its own (no cookies, no storage, no API of the app); nothing is loaded or
# sent over the network, forms are not submitted (allow-forms only lets their submit handlers run). No allow-popups,
# allow-downloads or allow-top-navigation: each is a request to a URL the page chooses, so a way to send out what the
# page holds (a page is written by an agent that may have read hostile text); a web link goes to the app, which shows
# its URL for the user to open. The frame showing the page has the same sandbox (frontend HtmlAnswer.tsx).
SANDBOX = "allow-scripts allow-forms"
CONTENT_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
               "media-src data: blob:; font-src data:; form-action 'none'; base-uri 'none'")
CSP = f"sandbox {SANDBOX}; {CONTENT_CSP}; frame-ancestors 'self'"

# The base stylesheet and helpers every page gets (base.css, base.js of the skill): the colours of the app for light and
# dark, cards, tables, badges, tabs, the step player; waw.prompt(text) hands a text to the app (the user's reply box; a
# page opened as a file copies it); links are handed to the app (a file is opened there, a web link is shown for the
# user to open); the page's height, so the app can size the frame; what the user selects (for "Ask about this").


_HEAD_RE = re.compile(r"<head[^>]*>", re.I)
_HTML_RE = re.compile(r"<html[^>]*>", re.I)
_DOCTYPE_RE = re.compile(r"\s*<!doctype[^>]*>", re.I)


def compose(html: str, *, standalone: bool = False) -> str:
    """The page as served: the app's base stylesheet and helpers go first in its <head>, so the page's own styles win.
    A downloaded page (`standalone`) carries the network rules itself."""
    head = ('<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            + (f'<meta http-equiv="Content-Security-Policy" content="{CONTENT_CSP}">' if standalone else "")
            + f"<style>{skill_file('base.css')}</style><script>{skill_file('base.js')}</script>")
    m = _HEAD_RE.search(html)
    if m:
        return html[:m.end()] + head + html[m.end():]
    m = _HTML_RE.search(html) or _DOCTYPE_RE.match(html)
    at = m.end() if m else 0
    return html[:at] + f"<head>{head}</head>" + html[at:]


def _filename(html: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", title(html)).strip("-.")[:80]
    return (name or "page") + ".html"


class DefaultIn(BaseModel):
    default: Literal["markdown", "html"]


class ThreadFormatIn(BaseModel):
    format: Literal["markdown", "html"]


@router.get("/answer-format")
def get_default(ctx: AppContext = Depends(require_auth)) -> dict[str, str]:
    return {"default": account_default(ctx)}


@router.put("/answer-format")
def put_default(body: DefaultIn, ctx: AppContext = Depends(require_auth_mutating)) -> dict[str, str]:
    """The form new conversations start with, for the signed-in account (conversations that exist keep theirs)."""
    kv_put(ctx, DEFAULT_KEY + (ctx.identity or "token"), body.default)
    return {"default": body.default}


@router.put("/threads/{thread_id}/answer-format")
def put_thread_format(thread_id: str, body: ThreadFormatIn, ctx: AppContext = Depends(require_auth_mutating)) -> dict[str, str]:
    """The form of a conversation's next answers (its composer's MD | HTML switch); answers given keep theirs."""
    with ctx.db.write() as s:
        if s.get(Thread, thread_id) is None:
            raise not_found("thread not found", "THREAD_NOT_FOUND")
        # (not a change of the conversation: its updated_at, the order of lists, stays)
        s.query(Thread).filter_by(id=thread_id).update({"answer_format": body.format, "updated_at": Thread.updated_at}, synchronize_session=False)
    return {"thread_id": thread_id, "answer_format": body.format}


@router.get("/threads/{thread_id}/messages/{message_id}/pages/{index}")
def get_page(thread_id: str, message_id: str, index: int, request: Request, download: bool = False,
             format: Literal["markdown", "html"] | None = None, ctx: AppContext = Depends(require_auth)) -> Any:
    """A page of an agent's answer (its `index`-th ```waw-html block), for the sandboxed frame that shows it; with
    `format`, a page of the answer's rewrite in that form (renderings.py)."""
    # shown in a frame of the app only: as a tab of its own the page could navigate itself anywhere (the app's
    # frame-src stops that in the frame). Browsers say what a request is for; a download is a file, not shown.
    dest = request.headers.get("sec-fetch-dest")
    if not download and dest and dest != "iframe":
        raise forbidden("a page of an answer is shown in the conversation only", "PAGE_NOT_FRAMED")
    with ctx.db.read() as s:
        m = s.get(Message, message_id)
        content = m.content if m is not None and m.thread_id == thread_id and m.role == "agent" else None
        if content is not None and format is not None and format != form_of(content):
            r = s.get(MessageRendering, (message_id, format))
            content = r.content if r is not None and r.status == "completed" else None
    found = pages(content or "")
    if content is None or not 0 <= index < len(found):
        raise not_found("page not found", "PAGE_NOT_FOUND")
    html = found[index]
    headers = {"Content-Security-Policy": CSP, "X-Frame-Options": "SAMEORIGIN", "X-Content-Type-Options": "nosniff",
               "Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer",
               "Content-Disposition": f'attachment; filename="{_filename(html)}"' if download else "inline"}
    return Response(content=compose(html, standalone=download), media_type="text/html; charset=utf-8", headers=headers)
