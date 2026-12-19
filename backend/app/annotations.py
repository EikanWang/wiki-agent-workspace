"""Discussions anchored to document passages: threads, messages, reanchoring (DESIGN §5.2, §10, §13)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import agent_actions, agent_dispatch, agent_prefs, agent_systems
from .agent_prefs import AgentConfig
from .discussion_evidence import saved_links
from .studio import discussions as studio_discussions
from . import anchors as anchoring
from . import html_answers, message_inputs
from .renderings import forms_of
from .db import iso, new_id, utcnow
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request, conflict, not_found, DOCUMENT_VERSION_CONFLICT, INVALID_ANCHOR
from .models import AgentSession, AnchorHistory, Document, Job, JobEvent, Message, Thread
from .sessions import ModelChoiceIn, SessionService, clean_model
from .chats import action_message, build_chat_prompt, build_side_prompt, check_action, folder_name, is_chat_path
from .development import is_dev_path
from .documents import is_issue_path, is_pr_path
from .radar.reader import is_radar_path
from .textmodel import NO_TEXT_FORMATS, TextModel, build_text_model_from_html

router = APIRouter()


# ---------------------------------------------------------------------- prompt building

PR_INLINE_CHARS = 60_000
# the job context of a turn's agent configuration (agent_prefs; the shared dispatch records context["agent_config"])
AGENT_KEYS = ("_agent_feature", "_agent_action", "_agent_new", "_agent_effective")


def build_pr_prompt(*, question: str, quote: str, copy_text: str, copy_path: str, wiki_root: str, target: dict[str, Any] | None,
                    prior: list[dict[str, str]] | None, extra: str | None = None, review: bool = False, learning: str | None = None,
                    evidence: str | None = None, default_style: str | None = None) -> str:
    """Prompt for a discussion about a GitHub pull request (review hub)."""
    head = copy_text.split("\n", 1)[0].lstrip("# ").strip()
    parts = [
        f"You are helping the user review the GitHub pull request {head}.",
        f"Your working directory is the user's wiki ({wiki_root}): use it for background knowledge about the code and the "
        "hardware/software concepts involved, and cite wiki pages you rely on.",
        f"The pull request (metadata, description and full diff) is in this file: {copy_path}",
    ]
    if extra:
        parts.append(extra)
    copy_text, _, discussion = copy_text.partition("\n\x00DISCUSSION\x00")
    if review:
        from .github_hub import numbered_diffs

        copy_text = numbered_diffs(copy_text)
    if len(copy_text) <= PR_INLINE_CHARS:
        parts.append("<<<PULL_REQUEST\n" + copy_text + "\nPULL_REQUEST>>>")
    else:
        parts.append("<<<PULL_REQUEST (first part; read the file for the rest)\n" + copy_text[:PR_INLINE_CHARS] + "\nPULL_REQUEST>>>")
    if discussion.strip():
        parts.append("What reviewers have said so far (conversation and review threads; consider it, don't repeat resolved points):")
        parts.append("<<<REVIEW_DISCUSSION\n" + discussion[:40_000] + "\nREVIEW_DISCUSSION>>>")
    if target and target.get("kind") == "text" and quote:
        where = target.get("label") or "the diff"
        parts.append(f"The user selected these lines of {where} in the pull request (verbatim):")
        parts.append("<<<SELECTED_PASSAGE\n" + quote + "\nSELECTED_PASSAGE>>>")
    if prior:
        parts.append("Earlier messages in this discussion thread (for context):")
        parts.extend(f"[{m['role']}] {m['content'][:2000]}" for m in prior[-8:])
    if review:
        from .github_hub import review_instructions

        if learning:  # review learning: lessons, examples and track record from the user's earlier reviews
            parts.append("<<<REVIEW_LEARNING\n" + learning + "\nREVIEW_LEARNING>>>")
        parts.append(review_instructions(default_style))
        if evidence:  # structured findings with evidence (evidence.review_context)
            parts.append(evidence)
    parts += ["User message:", question,
              "Instructions: answer as a careful code reviewer (correctness, performance, tests, API and design). Do not modify any "
              "files and never comment on, approve, push to or otherwise change the pull request on GitHub — only answer."]
    return "\n\n".join(parts)


def build_issue_prompt(*, question: str, quote: str, copy_text: str, copy_path: str, wiki_root: str, target: dict[str, Any] | None,
                       prior: list[dict[str, str]] | None, extra: str | None = None) -> str:
    """Prompt for a discussion about a GitHub issue or RFC (Reviews → Issues): e.g. the agent's root-cause analysis."""
    head = copy_text.split("\n", 1)[0].lstrip("# ").strip()
    parts = [
        f"You are helping the user look into the GitHub issue {head}.",
        f"Your working directory is the user's wiki ({wiki_root}): use it for background knowledge about the code and the "
        "hardware/software concepts involved, and cite wiki pages you rely on.",
        f"The issue (metadata, description and comments) is in this file: {copy_path}",
    ]
    if extra:
        parts.append(extra)
    if len(copy_text) <= PR_INLINE_CHARS:
        parts.append("<<<ISSUE\n" + copy_text + "\nISSUE>>>")
    else:
        parts.append("<<<ISSUE (first part; read the file for the rest)\n" + copy_text[:PR_INLINE_CHARS] + "\nISSUE>>>")
    if target and target.get("kind") == "text" and quote:
        parts.append("The user selected this passage of the issue (verbatim):")
        parts.append("<<<SELECTED_PASSAGE\n" + quote + "\nSELECTED_PASSAGE>>>")
    if prior:
        parts.append("Earlier messages in this discussion thread (for context):")
        parts.extend(f"[{m['role']}] {m['content'][:2000]}" for m in prior[-8:])
    parts += ["User message:", question,
              "Instructions: investigate like an experienced engineer on this code base. For a bug, work out the root cause "
              "from the report, the comments and the code (cite files, functions and lines), say how confident you are and what "
              "would confirm it (a minimal reproducer, a check to run), and outline a fix and a test. For a proposal (RFC), "
              "explain what it means for the code involved. Separate what you verified from what you suspect. Do not modify "
              "any files and never comment on, label, assign, close or otherwise change the issue on GitHub — only answer."]
    return "\n\n".join(parts)


def _pr_copy(docs, doc_path: str) -> tuple[str, str]:
    from .documents import pr_snapshot_path

    p = pr_snapshot_path(docs.snapshots_dir, doc_path)
    text = p.read_text(encoding="utf-8") if p and p.is_file() else ""
    disc = p.with_name(p.stem + ".discussion.md") if p else None
    if disc and disc.is_file():  # what reviewers said (written when the PR's comments load); kept apart from the diff
        text += "\n\x00DISCUSSION\x00" + disc.read_text(encoding="utf-8")
    return text, str(p) if p else ""


def describe_target(target: dict[str, Any] | None, document_path: str) -> str | None:
    """What part of a laid-out document the user points at (PDF page, slide, area, embedded image)."""
    if not target:
        return None
    unit = "slide" if target.get("unit") == "slide" else "page"
    n = target.get("page")
    where = f"{unit} {n}" if n else "the document"
    layout = Path(document_path).suffix.lower() != ".pdf"
    note = f" (pages are those of the document rendered to PDF by LibreOffice{'; slide numbers match' if unit == 'slide' else ''})" if layout and n else ""
    kind = target.get("kind")
    if kind == "page":
        return f"The user is asking about {where} of this document as a whole{note}. An image of that {unit} is attached."
    if kind == "area":
        return f"The user selected an area of {where}{note} (e.g. a figure or diagram). An image of exactly that area is attached."
    if kind == "image":
        return f"The user is asking about an image embedded in this document{' on ' + where if n else ''}. The image is attached."
    if kind == "text":
        return f"The user selected text on {where}{note}."
    return None


def build_prompt(*, question: str, quote: str, document_path: str, sha256: str, heading: str | None,
                 prior: list[dict[str, str]] | None, versions: list[dict[str, Any]] | None, whole_document: bool = False,
                 target: dict[str, Any] | None = None, extra: str | None = None, root: str | None = None,
                 links: str | None = None) -> str:
    parts = [
        "You are assisting with a Markdown wiki document in this workspace via the Wiki Agent Workspace reader.",
        # absolute when the folder is known: the agent finds it whatever folder it runs in
        f"Document path: {Path(root) / document_path} (in the folder {root})" if root else f"Document path: {document_path}",
        f"Document content SHA-256: {sha256}",
    ]
    if extra:
        parts.append(extra)
    if heading:
        parts.append(f"Nearest heading: {heading}")
    if versions:
        refs = ", ".join(f"{v['sha256'][:12]} ({v.get('git_commit') or 'uncommitted'}{', ' + v['git_branch'] if v.get('git_branch') else ''})" for v in versions[:5])
        parts.append(f"Known earlier recorded versions of this file (content hashes, Git commit if any): {refs}. "
                     "Only Git history and these recorded snapshots are available as history; do not claim to know earlier reasoning that is not in them.")
    tdesc = describe_target(target, document_path)
    if tdesc:
        parts.append(tdesc)
        if quote:
            parts.append("Selected text (verbatim):")
            parts.append("<<<SELECTED_PASSAGE\n" + quote + "\nSELECTED_PASSAGE>>>")
    elif whole_document or quote == document_path:
        from .textmodel import IMAGE_SUFFIXES

        if Path(document_path).suffix.lower() in IMAGE_SUFFIXES:
            parts.append("The user is asking about this image as a whole. It is attached to this message; the file is at the path above.")
        else:
            parts.append("The user is asking about this document as a whole (no specific passage selected). Read the file at the path above.")
    else:
        parts.append("The user selected this exact passage in the rendered document (verbatim):")
        parts.append("<<<SELECTED_PASSAGE\n" + quote + "\nSELECTED_PASSAGE>>>")
    if prior:
        parts.append("Earlier messages in this discussion thread (for context):")
        parts.extend(f"[{m['role']}] {m['content'][:2000]}" for m in prior[-8:])
    parts.append("User message:")
    parts.append(question)
    parts.append(
        f"Instructions: answer about {'what the user points at and the document' if tdesc else 'the document' if whole_document or quote == document_path else 'the selected passage and the document'}. Only modify files if this user message "
        "explicitly asks for a change; in that case edit the document file at the path above in place and summarize what changed. "
        "Do not ask for additional confirmation beyond your own configured permission rules."
    )
    if links:
        parts.append(links)
    return "\n\n".join(parts)


def followup_prompt(question: str, doc_path: str) -> str:
    """A follow-up in the same agent conversation: the document, the passage, the earlier messages and the rules
    (links, when to edit) are already in it, so only the new message is sent."""
    return ("Follow-up in this same discussion: what it is about (" + doc_path + " and any selected passage), the earlier "
            "messages and the instructions — including how to link what you refer to and to change files only when asked — "
            "still apply.\n\nUser message:\n\n" + question)


def image_attachments(docs, doc_path: str) -> list[str]:
    """The image being discussed, attached to the agent's turn (OpenCode --file, Codex --image) so it really sees it."""
    from .textmodel import document_format

    if document_format(Path(doc_path).name) != "image":
        return []
    try:
        _, p = docs.resolve(doc_path)
    except Exception:
        return []
    return [str(p.resolve())] if p.is_file() else []


MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024


def decode_image(data_url: str) -> tuple[bytes, str]:
    """A data: URL from the browser (page render, area crop, embedded picture) → (bytes, extension). PNG/JPEG/GIF/WebP only."""
    import base64

    m = re.match(r"^data:image/(png|jpeg|jpg|gif|webp);base64,(.+)$", data_url or "", re.S)
    if not m:
        raise bad_request("image must be a data:image/(png|jpeg|gif|webp);base64 URL", "INVALID_IMAGE")
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError:
        raise bad_request("image is not valid base64", "INVALID_IMAGE")
    if len(raw) > MAX_ATTACHMENT_BYTES:
        raise bad_request(f"image is larger than {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MiB", "IMAGE_TOO_LARGE")
    magic = {"png": b"\x89PNG", "jpeg": b"\xff\xd8", "jpg": b"\xff\xd8", "gif": b"GIF8", "webp": b"RIFF"}[m.group(1)]
    if not raw.startswith(magic):
        raise bad_request("image content does not match its type", "INVALID_IMAGE")
    return raw, ("jpg" if m.group(1) == "jpeg" else m.group(1))


def attachments_dir(snapshots_dir: Path, thread_id: str) -> Path:
    return snapshots_dir / "attachments" / thread_id


def thread_attachments(snapshots_dir: Path, t: Thread) -> list[str]:
    """Paths of the images stored with a discussion (sent with every turn of it)."""
    if not t.target_json:
        return []
    names = json.loads(t.target_json).get("attachments") or []
    d = attachments_dir(snapshots_dir, t.id)
    return [str(d / n) for n in names if (d / n).is_file()]


MAX_PASTED_IMAGES = 6
_PASTED = re.compile(r"m-([0-9a-f-]{36})-(\d)\.(png|jpg|gif|webp)")


def decode_pasted(urls: list[str]) -> list[tuple[bytes, str]]:
    """Pictures pasted into a composer (data: URLs), checked before anything is written."""
    if len(urls) > MAX_PASTED_IMAGES:
        raise bad_request(f"at most {MAX_PASTED_IMAGES} pictures per message", "TOO_MANY_IMAGES")
    return [decode_image(u) for u in urls]


def save_pasted(snapshots_dir: Path, thread_id: str, message_id: str, pictures: list[tuple[bytes, str]]) -> list[str]:
    """Store a message's pasted pictures with its discussion; their paths go with that turn of the agent."""
    if not pictures:
        return []
    d = attachments_dir(snapshots_dir, thread_id)
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for n, (raw, ext) in enumerate(pictures):
        f = d / f"m-{message_id}-{n}.{ext}"
        f.write_bytes(raw)
        out.append(str(f))
    return out


def stage_inputs(snapshots_dir: Path, thread_id: str, message_id: str, items: list[dict[str, Any]],
                 pasted: list[tuple[bytes, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    """ThreadService._stage (also for Diff questions)."""
    recs = message_inputs.save(snapshots_dir, thread_id, message_id, items)
    try:
        pictures = save_pasted(snapshots_dir, thread_id, message_id, pasted)
    except OSError as exc:
        message_inputs.discard(snapshots_dir, thread_id, message_id)
        raise ApiError(507, "INPUT_NOT_STORED", f"the pictures of this message could not be stored: {exc.strerror or exc}") from exc
    return recs, pictures


def message_images(snapshots_dir: Path | None, thread_id: str) -> dict[str, list[str]]:
    """{message id: names of its pasted pictures} of a discussion."""
    if snapshots_dir is None:
        return {}
    d = attachments_dir(snapshots_dir, thread_id)
    out: dict[str, list[str]] = {}
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return {}
    for n in names:
        m = _PASTED.fullmatch(n)
        if m:
            out.setdefault(m.group(1), []).append(n)
    return out


def pasted_of(snapshots_dir: Path | None, thread_id: str, message_id: str, expect: dict[str, Any] | None = None) -> list[tuple[bytes, str]]:
    """The pictures pasted with a message, as decode_pasted gives them (a retry sends them again). `expect`: what was
    recorded when it was sent (message_inputs.expected): each of those, unchanged, or the retry is refused
    (INPUT_MISSING); without one (a message from before), the pictures its folder holds."""
    import hashlib

    if expect is not None and expect.get("damaged"):
        raise conflict("INPUT_MISSING", "the pictures of this message are no longer stored as sent: send the message again", input=None)
    want = (expect or {}).get("pasted") or []
    if snapshots_dir is None:
        if want:
            raise conflict("INPUT_MISSING", "the pictures of this message are no longer stored as sent: send the message again", input=None)
        return []
    d = attachments_dir(snapshots_dir, thread_id)
    names = sorted(message_images(snapshots_dir, thread_id).get(message_id, []), key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0]))
    if expect is not None:
        if names != [w["file"] for w in want]:
            raise conflict("INPUT_MISSING", "the pictures of this message are no longer stored as sent: send the message again", input=None)
        out = []
        for n, w in enumerate(want, 1):
            try:
                raw = (d / w["file"]).read_bytes()
            except OSError:
                raw = None
            if raw is None or hashlib.sha256(raw).hexdigest() != w["digest"]:
                raise conflict("INPUT_MISSING", f"picture {n} of this message is no longer stored as sent: send the message again", input=n)
            out.append((raw, w["file"].rsplit(".", 1)[1]))
        return out
    return [((d / n).read_bytes(), n.rsplit(".", 1)[1]) for n in names if (d / n).is_file()]


# ---------------------------------------------------------------------- service


def turn_models(s: Session, messages: list[Message]) -> dict[str, dict[str, Any]]:
    """Per-job attribution, including historical turns recorded before the UI displayed it."""
    ids = [m.job_id for m in messages if m.role == "agent" and m.job_id]
    result: dict[str, dict[str, Any]] = {}
    if not ids:
        return result
    events = s.query(JobEvent).filter(JobEvent.job_id.in_(ids), JobEvent.type.in_(("running", "notice", "turn_model")))
    for event in events.order_by(JobEvent.job_id, JobEvent.seq):
        p = json.loads(event.payload_json)
        if event.type == "running" and "model" in p:
            result[event.job_id] = {"model": p["model"], "variant": p.get("variant"), "reported": False}
        elif event.type == "turn_model":
            result[event.job_id] = p
        elif event.type == "notice" and event.job_id in result:
            # These notices are also present on older turns that retried or failed to switch models.
            note = p.get("message", "")
            if note.startswith("this model has no '") and note.endswith("answering with its default level instead"):
                result[event.job_id]["variant"] = None
            elif note.startswith("could not switch model to "):
                result.pop(event.job_id)
    return result


def answer_systems(s: Session, messages: list[Message]) -> dict[str, dict[str, Any]]:
    """Job id → {system_id, name, run_id} of the answers given by an agent system's run."""
    ids = [m.job_id for m in messages if m.role == "agent" and m.job_id]
    if not ids:
        return {}
    rows = s.query(JobEvent).filter(JobEvent.job_id.in_(ids), JobEvent.type == "agent_system").all()
    return {r.job_id: json.loads(r.payload_json) for r in rows}


def thread_dict(s: Session, t: Thread, messages: list[Message], jobs_by_message: dict[str, Job], snapshots_dir: Path | None = None) -> dict[str, Any]:
    """A discussion for the API."""
    images = message_images(snapshots_dir, t.id)
    inputs = message_inputs.records(snapshots_dir, t.id)
    forms = forms_of(s, messages)
    models = turn_models(s, messages)
    systems_ = answer_systems(s, messages)
    return {
        "id": t.id,
        "document_id": t.document_id,
        "original_anchor": anchoring.Anchor(t.orig_version_sha256, t.orig_quote, t.orig_prefix, t.orig_suffix, t.orig_start, t.orig_end, t.orig_heading).as_dict(),
        "anchor": anchoring.Anchor(t.cur_version_sha256, t.cur_quote, t.cur_prefix, t.cur_suffix, t.cur_start, t.cur_end, t.cur_heading).as_dict(),
        "anchor_state": t.anchor_state,
        "diff": json.loads(t.diff_json) if t.diff_json else None,
        "target": json.loads(t.target_json) if t.target_json else None,
        "last_session_id": t.last_session_id,
        "answer_format": t.answer_format,
        "created_at": iso(t.created_at),
        "updated_at": iso(t.updated_at),
        "messages": [
            {
                "id": m.id, "thread_id": t.id, "role": m.role, "content": saved_links(m.content, systems_.get(m.job_id)), "status": m.status, "session_id": m.session_id,
                "job_id": m.job_id, "created_at": iso(m.created_at),
                "error_code": (jobs_by_message[m.id].error_code if m.id in jobs_by_message else None),
                "error_message": (jobs_by_message[m.id].error_message if m.id in jobs_by_message else None),
                "images": images.get(m.id, []),
                # the message's inputs in order (message_inputs.view): [{name, mediaType, kind, size, attachment}]
                "items": message_inputs.view(inputs.get(m.id) or []),
                "turn_model": models.get(m.job_id) if m.role == "agent" else None,
                "agent_system": systems_.get(m.job_id) if m.role == "agent" and m.job_id else None,
                # the agent configuration the answer actually ran with (agent_prefs), for its receipt
                "agent_config": agent_actions.job_config(jobs_by_message.get(m.id)) if m.role == "agent" else None,
                **forms.get(m.id, {}),
            }
            for m in messages
        ],
    }


class ThreadService:
    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        assert ctx.documents and ctx.jobs
        self.docs = ctx.documents
        self.jobs = ctx.jobs
        self.sessions = SessionService(ctx)

    def _model(self, doc: Document) -> tuple[TextModel, str]:
        """Full text model (with headings) of the current content, any supported format."""
        _, data, sha = self.docs.current_content(doc)
        fmt, html = self.docs.render(doc.path, data)
        if fmt in NO_TEXT_FORMATS:
            return TextModel(text="", headings=[]), sha
        return build_text_model_from_html(html), sha

    # ------------------------------------------------------------------ listing
    def list_threads(self, doc_id: str) -> dict[str, Any]:
        doc = self.docs.get_document(doc_id)
        try:
            model, sha = self.docs.model_for_doc(doc)
        except ApiError as exc:
            if exc.code != "DOCUMENT_MISSING":
                raise
            model, sha = None, None
        with self.ctx.db.read() as s:
            threads = s.query(Thread).filter_by(document_id=doc_id).order_by(Thread.created_at).all()
            out = []
            for t in threads:
                msgs = s.query(Message).filter_by(thread_id=t.id).order_by(Message.created_at).all()
                jobs = {}
                for m in msgs:
                    if m.job_id:
                        j = s.get(Job, m.job_id)
                        if j:
                            jobs[m.id] = j
                d = thread_dict(s, t, msgs, jobs, self.docs.snapshots_dir)
                if t.anchor_state in ("document", "page"):
                    d["anchor_state"] = t.anchor_state
                    d["current_start"] = None
                    d["current_end"] = None
                elif model is not None and sha is not None:
                    res = anchoring.resolve(anchoring.Anchor(t.cur_version_sha256, t.cur_quote, t.cur_prefix, t.cur_suffix, t.cur_start, t.cur_end, t.cur_heading), model, sha)
                    d["anchor_state"] = res.state
                    d["current_start"] = res.start
                    d["current_end"] = res.end
                    d["candidates"] = res.candidates
                else:
                    d["anchor_state"] = "orphaned"
                    d["current_start"] = None
                    d["current_end"] = None
                out.append(d)
        return {"document_id": doc_id, "sha256": sha, "missing": sha is None, "threads": out}

    # ------------------------------------------------------------------ sessions
    async def _session_for_new_thread(self, doc: Document, requested: str | None) -> AgentSession:
        if requested == "new":
            return await self._new_default_session(doc)
        if requested:
            sess = self.sessions.get(requested)
            return sess
        if doc.default_session_id:
            with self.ctx.db.read() as s:
                sess = s.get(AgentSession, doc.default_session_id)
            if sess is not None:
                return sess
        return await self._new_default_session(doc)

    async def _new_default_session(self, doc: Document) -> AgentSession:
        assert self.ctx.providers is not None
        provider = self.ctx.providers.default_provider()
        if not provider:
            raise ApiError(503, "PROVIDER_UNAVAILABLE",
                           "No default agent provider is configured or detected (opencode/codex). Configure agents.default_provider; "
                           "the reader and terminal remain usable.")
        sess = await self.sessions.create_for_provider(provider, self._session_title(doc), inherit_from=self._session_or_none(doc.default_session_id))
        with self.ctx.db.write() as s:
            d = s.get(Document, doc.id)
            if d and d.default_session_id is None:
                d.default_session_id = sess.id
        return sess

    # ------------------------------------------------------------------ create
    async def create_thread(self, doc_id: str, body: "ThreadCreateIn", *, feature: str | None = None) -> dict[str, Any]:
        """A new discussion and its first turn. `feature`: the agent_prefs feature whose preferences apply (default:
        that of the document, _agent_feature)."""
        doc = self.docs.get_document(doc_id)
        model, sha = self._model(doc)
        if sha != body.version_sha256:
            raise conflict(DOCUMENT_VERSION_CONFLICT, "the document changed since you selected the passage; reload and reselect",
                           current_sha256=sha, submitted_sha256=body.version_sha256)
        if body.quote == doc.path and body.start == body.end == 0:
            body.whole_document = True  # older clients: "Ask about this PDF" sent the path as the quote
        target: dict[str, Any] | None = None
        chat_form: str | None = None  # (a side question's chat's answer form)
        image: tuple[bytes, str] | None = decode_image(body.image) if body.image else None
        pasted = decode_pasted(body.images)
        items = message_inputs.parse(body.items, body.images)
        message_inputs.need_text(body.question, items, "question")
        if body.target is not None:
            # a page / slide / area / picture of a laid-out document (or a picture in the text view): no text anchor
            target = {"kind": body.target.kind, "page": body.target.page, "unit": body.target.unit,
                      "rect": body.target.rect, "label": (body.target.label or None)}
            if body.target.kind in ("page", "area", "image") and image is None:
                raise bad_request(f"a question about a {body.target.kind} needs its image", "IMAGE_REQUIRED")
            body.whole_document = True
            body.quote = body.quote[:20000] if body.target.kind == "text" else ""
            body.prefix, body.suffix, body.start, body.end, body.heading = "", "", 0, 0, None
        elif body.side_of:
            # a side question about a part of a chat's answer: its own discussion (and session) next to the chat
            if not is_chat_path(doc.path):
                raise bad_request("side questions are for folder chats", "INVALID_SIDE_QUESTION")
            if not body.quote.strip():
                raise bad_request("select the part of the answer to ask about", "QUOTE_REQUIRED")
            with self.ctx.db.read() as s:
                main = s.get(Thread, body.side_of)
                if main is None or main.document_id != doc_id:
                    raise not_found("chat not found", "THREAD_NOT_FOUND")
                chat_form = main.answer_format
            target = {"kind": "side", "of": body.side_of, "message_id": body.side_message_id, "label": "side question"}
            body.whole_document = True
            body.prefix, body.suffix, body.start, body.end, body.heading = "", "", 0, 0, None
            if not body.session_id and body.model_choice is None:
                body.session_id = "new"  # keeps the chat's own session free (and its context clean)
        elif body.whole_document:
            # a question about the document as a whole: no passage, nothing to validate or re-anchor later
            body.quote, body.prefix, body.suffix, body.start, body.end, body.heading = "", "", "", 0, 0, None
        err = None if body.whole_document else anchoring.validate_offsets(model.text, body.start, body.end, body.quote)
        if err:
            # Offsets did not match the server model (stale selection after a re-render, or a renderer edge case).
            # Re-locate the quote with its stored context exactly like re-anchoring does; accept a unique hit.
            res = anchoring.resolve(
                anchoring.Anchor(body.version_sha256 + "-stale", body.quote, body.prefix, body.suffix, body.start, body.end, body.heading),
                model.text, sha,
            )
            if res.start is None or res.end is None:
                raise bad_request(f"invalid anchor: {err}", INVALID_ANCHOR, occurrences=model.text.count(body.quote), state=res.state)
            body.start, body.end = res.start, res.end
            body.prefix = res.prefix if res.prefix is not None else body.prefix
            body.suffix = res.suffix if res.suffix is not None else body.suffix
        # the agent: an explicit model / team / session choice, else this message's action (agent_config), else the
        # side question's chat's team, else the preferences (agent_prefs) — an existing session keeps its own model
        feature = feature or self._agent_feature(doc, pr_review=body.pr_review)
        base = self._base_session(doc, body.session_id)
        action, eff = self._agent_resolve(feature, body.agent_config, base)
        self._one_choice(body.model_choice, action)
        sys_id = body.model_choice.agent_system if body.model_choice is not None else None
        soft = False  # a team of the preferences: skipped where it cannot answer
        if body.model_choice is None and action.get("system_id"):
            sys_id = action["system_id"]
        elif body.model_choice is None and "system_id" not in action:
            # (an inherited team stays unless the action clears it: the action's agent / model are then the team's
            # overrides, agent_prefs team_provider / team_model / team_variant). A session chosen for it is no choice of
            # a single agent: the team resolved with it (its own session preference included) still answers.
            if target is not None and target["kind"] == "side" and body.side_of and not self._picks_model(action):
                main_sys = agent_systems.thread_system(self.ctx, body.side_of)  # a side question of a chat a system answers
                sys_id = main_sys["system_id"] if main_sys else None
            if not sys_id and eff.get("system_id") and (feature == "review" or self._system_fits(doc, body.pr_review)):
                sys_id, soft = eff["system_id"], True
        # a PR review's team runs as the review job itself (JobManager's shared team dispatch, agent_dispatch): the
        # job, its registration and its completion (the suggestions) are those of a single agent's review
        shared_team = bool(sys_id) and feature == "review"
        if shared_team:
            self._check_shared_team(str(sys_id))
            workflow = None
        else:
            try:
                workflow = await self._answerer(doc, sys_id, body.pr_review, bool(image or pasted or items))
            except ApiError:
                if not soft:
                    raise
                sys_id, workflow = None, None
        if sys_id:
            sess = await self._session_for_new_thread(doc, None if body.session_id == "new" else body.session_id)
        elif body.model_choice is None and self._wants_model(feature, action, base):
            sess = await self._agent_session(doc, eff, base, temporary=self._picks_model(action))
        elif body.model_choice is not None:
            # a model chosen for this discussion: the session it starts from, if it already runs that model, else a new one
            base = None
            if body.session_id and body.session_id != "new":
                base = self.sessions.get(body.session_id)
            elif body.session_id != "new" and doc.default_session_id:
                base = self._session_or_none(doc.default_session_id)
            sess = await self.sessions.session_for_model(base, body.model_choice, self._session_title(doc))
            with self.ctx.db.write() as s:
                d = s.get(Document, doc.id)
                if d and d.default_session_id is None:
                    d.default_session_id = sess.id
        else:
            sess = await self._session_for_new_thread(doc, body.session_id)
        sess = await self._session_where(doc, sess, explicit=body.session_id not in (None, "new"))
        self._check_chat_session(doc, sess)
        heading = None if body.whole_document else (body.heading or model.heading_for(body.start))
        # (a side question not naming its form keeps its chat's, not the account's default)
        asked, _ = html_answers.requested(self.ctx, body.answer_format, chat_form)
        user_msg_id = new_id()
        agent_msg_id = new_id()
        thread_id = new_id()
        await message_inputs.refuse_pictures(self.ctx, None if workflow or sys_id else sess.provider,
                                             bool(image or pasted or any("data" in it for it in items)))
        # the message's files are written before it is kept (none of it is kept when they cannot be)
        recs, pictures = self._stage(thread_id, user_msg_id, items, pasted)
        attach = image_attachments(self.docs, doc.path)
        if target is not None and image is not None:
            d = attachments_dir(self.docs.snapshots_dir, thread_id)
            name = f"{target['kind']}.{image[1]}"
            try:
                d.mkdir(parents=True, exist_ok=True)
                (d / name).write_bytes(image[0])
            except OSError as exc:
                shutil.rmtree(d, ignore_errors=True)
                raise ApiError(507, "INPUT_NOT_STORED", f"the picture of this question could not be stored: {exc.strerror or exc}") from exc
            target["attachments"] = [name]
            attach = attach + [str(d / name)]
        try:
            with self.ctx.db.write() as s:
                t = Thread(
                    id=thread_id, document_id=doc_id,
                    orig_version_sha256=sha, orig_quote=body.quote, orig_prefix=body.prefix, orig_suffix=body.suffix,
                    orig_start=body.start, orig_end=body.end, orig_heading=heading,
                    cur_version_sha256=sha, cur_quote=body.quote, cur_prefix=body.prefix, cur_suffix=body.suffix,
                    cur_start=body.start, cur_end=body.end, cur_heading=heading,
                    anchor_state="page" if target and target["kind"] != "side" else ("document" if body.whole_document else "attached"),
                    last_session_id=sess.id, answer_format=asked,
                )
                s.add(t)
                s.flush()
                s.add(Message(id=user_msg_id, thread_id=thread_id, session_id=sess.id, role="user", content=body.question, status="completed"))
                s.add(Message(id=agent_msg_id, thread_id=thread_id, session_id=sess.id, role="agent", content="", status="queued"))
                message_inputs.keep(s, thread_id, user_msg_id, recs, pictures)
        except BaseException:
            shutil.rmtree(attachments_dir(self.docs.snapshots_dir, thread_id), ignore_errors=True)  # (a new discussion's)
            raise
        body.question = body.question or message_inputs.NO_TEXT  # (the prompt's: the message shows its own text)
        if target is not None:
            with self.ctx.db.write() as s:
                tt = s.get(Thread, thread_id)
                if tt:
                    tt.target_json = json.dumps(target, ensure_ascii=False)
        dev_extra: dict[str, Any] = {}
        lessons_used: list[dict[str, str]] = []
        review_head: str | None = None
        trend = self._trend(doc) or ("AI Radar" if self._radar(doc) else None)  # (an AI Radar chat works the same way)
        local = self._local(doc)
        if is_dev_path(doc.path):
            prompt, dev_extra = await self._dev_prompt(doc, body.question, body.dev_kind, body.dev_context, None)
        elif trend == "AI Radar":
            from .radar.chat import build_prompt as build_radar_prompt

            side_of = target is not None and target["kind"] == "side"
            prompt = build_radar_prompt(self.ctx, question=body.question, prior=None, brief=body.chat_brief,
                                        quote=body.quote if side_of else None, main=self._messages(target["of"]) if side_of and target else None)
            dev_extra = self._radar_ctx()
        elif trend:
            from .insights.chat import build_trend_prompt

            side_of = target is not None and target["kind"] == "side"
            prompt = build_trend_prompt(self.ctx, repo=trend, question=body.question, prior=None, brief=body.chat_brief,
                                        quote=body.quote if side_of else None, main=self._messages(target["of"]) if side_of and target else None)
            dev_extra = self._trend_ctx()
        elif local:
            from .local_chat import build_local_prompt, turn_context

            side_of = target is not None and target["kind"] == "side"
            wiki, dev_extra = await turn_context(self.ctx, local, self._refs(doc.path))
            prompt = build_local_prompt(about=local, question=body.question, prior=None, extra=self._extra(doc.path), brief=body.chat_brief,
                                        links=self._links(None), quote=body.quote if side_of else None,
                                        main=self._messages(target["of"]) if side_of and target else None, wiki=wiki,
                                        drive=dev_extra.get("drive"))
        elif is_chat_path(doc.path) and target is not None and target["kind"] == "side":
            prompt = build_side_prompt(question=body.question, quote=body.quote, wiki_root=str(self.docs.root), main=self._messages(target["of"]), prior=None,
                                       extra=self._extra(doc.path), locked=self._locked(), links=self._links(None), control_context=await self._control_context(doc))
        elif is_chat_path(doc.path):
            prompt = build_chat_prompt(question=body.question, wiki_root=str(self.docs.root), prior=None, extra=self._extra(doc.path), about=self._chat_about(doc),
                                       locked=self._locked(), brief=body.chat_brief, links=self._links(None), control_context=await self._control_context(doc))
        elif is_issue_path(doc.path):
            body.pr_review = False  # (an issue has no diff to review)
            text, cpath = _pr_copy(self.docs, doc.path)
            prompt = build_issue_prompt(question=body.question, quote=body.quote, copy_text=text, copy_path=cpath,
                                        wiki_root=str(self.docs.root), target=target, prior=None, extra=self._extra(doc.path))
        elif is_pr_path(doc.path):
            text, cpath = _pr_copy(self.docs, doc.path)
            learning = None
            evidence_ctx = None
            default_style = None
            if body.pr_review:
                from . import evidence
                from .review_learning import pr_paths, review_context

                parts = doc.path.split("/")
                learning, lessons_used = review_context(self.ctx, f"{parts[1]}/{parts[2]}", pr_paths(text))
                default_style = evidence.default_style(self.ctx)
                pr_ref = await asyncio.to_thread(evidence.head_for_doc, self.ctx, doc.path)
                if pr_ref:
                    review_head = pr_ref[3]
                    evidence_ctx = evidence.review_context(self.ctx, *pr_ref)
            prompt = build_pr_prompt(question=body.question, quote=body.quote, copy_text=text, copy_path=cpath,
                                     wiki_root=str(self.docs.root), target=target, prior=None,
                                     extra=self._extra(doc.path), review=body.pr_review, learning=learning, evidence=evidence_ctx,
                                     default_style=default_style)
        elif is_radar_path(doc.path):
            prompt = build_prompt(question=body.question, quote=body.quote, document_path=self._radar_file(doc.path), sha256=sha, heading=heading,
                                  prior=None, versions=None, whole_document=body.whole_document, target=target,
                                  extra=self._radar_extra(doc.path), root=None, links=self._links(None))
        else:
            prompt = build_prompt(question=body.question, quote=body.quote, document_path=doc.path, sha256=sha, heading=heading,
                                  prior=None, versions=self.docs.list_versions(doc_id), whole_document=body.whole_document, target=target,
                                  extra=self._extra(doc.path), root=str(self.docs.root), links=self._links(doc.path))
        section, item_files = message_inputs.prompt_section(self.docs.snapshots_dir, thread_id, recs, items) if recs else ("", [])
        prompt = message_inputs.with_section(prompt, section)
        fmt = html_answers.effective(asked, structured=body.pr_review or bool(dev_extra.get("_handoff")))
        prompt = html_answers.with_format(prompt, fmt)
        context = {"document_id": doc_id, "document_path": doc.path, "sha256": sha, "quote": body.quote,
                   "attachments": attach, "answer_format": fmt, **self._skill_ctx(doc), **dev_extra, "_ref_folders": self._refs(doc.path), **self._web_search(doc.path)}
        context["attachments"] = [*context.get("attachments", []), *pictures, *item_files]
        context |= self._instructions_ctx(doc, context)
        context |= self._skills_choice_ctx(doc, context)
        context |= self._agent_ctx(feature, action, eff, sess, sys_id, fresh=base is None or base.id != sess.id)
        if workflow:
            job_id = self._workflow_answer(workflow, body.question, context, sess, thread_id, agent_msg_id, model.text, [])
        elif sys_id and not shared_team:
            job_id = self._system_answer(sys_id, prompt, context, title=body.question, sess=sess, thread_id=thread_id, agent_msg_id=agent_msg_id,
                                         workdir=self._chat_workdir(doc, dev_extra), side=target is not None and target["kind"] == "side")
        else:
            job_id = self.jobs.enqueue_turn(session_id=sess.id, thread_id=thread_id, prompt=prompt, context=context, agent_message_id=agent_msg_id,
                                            on_complete=self._handoff_hook(dev_extra, agent_msg_id))
        with self.ctx.db.write() as s:
            m = s.get(Message, agent_msg_id)
            if m:
                m.job_id = job_id
        if body.pr_review and is_pr_path(doc.path) and not is_issue_path(doc.path):  # its comments become suggestions in the diff when it finishes
            from .github_hub import register_agent_review

            register_agent_review(self.ctx, doc.path, job_id, thread_id, agent_msg_id, lessons_used, target_commit=review_head)
        return {"thread_id": thread_id, "job_id": job_id, "session_id": sess.id, "message_id": user_msg_id, "agent_message_id": agent_msg_id}

    # ------------------------------------------------------------------ reply
    async def add_message(self, thread_id: str, body: "MessageIn", *, feature: str | None = None,
                          same_session: str | None = None, again_of: str | None = None) -> dict[str, Any]:
        """A reply. `same_session` (a retry): the session the failed answer ran in, in place of the discussion's last
        (not an explicit choice: the discussion's team still goes on). `again_of` (a retry): the user message whose
        items and pasted pictures go with this one again (in place of the body's)."""
        with self.ctx.db.read() as s:
            t = s.get(Thread, thread_id)
            if t is None:
                raise not_found("thread not found", "THREAD_NOT_FOUND")
            doc = s.get(Document, t.document_id)
            said = [{"role": m.role, "content": m.content, "id": m.id} for m in s.query(Message).filter_by(thread_id=thread_id).order_by(Message.created_at).all() if m.status == "completed"]
        assert doc is not None
        recs = message_inputs.records(self.docs.snapshots_dir, thread_id)
        said = [{"role": m["role"], "content": (m["content"] or (message_inputs.NO_TEXT if recs.get(m["id"]) else "")) + message_inputs.history_note(recs.get(m["id"]) or [])
                 if m["role"] == "user" else m["content"]} for m in said]
        prior = html_answers.trim_prior(said)  # (an HTML answer's page is for the user: the agent gets its summary)
        if again_of is not None:
            expect = message_inputs.expected(self.ctx, thread_id, again_of)
            items = message_inputs.load(self.docs.snapshots_dir, thread_id, again_of, expect)
            pasted = pasted_of(self.docs.snapshots_dir, thread_id, again_of, expect)
        else:
            pasted = decode_pasted(body.images)
            items = message_inputs.parse(body.items, body.images)
        message_inputs.need_text(body.text, items, "text")
        # a discussion the shared team dispatch answered (a PR review's, a diff question's team) goes on as that task
        shared_prev = self._shared_team_of(thread_id)
        feature = feature or (shared_prev[1] if shared_prev else None) or self._agent_feature(doc, thread=t)
        if body.session_id == "new":
            # a new session of this discussion: the feature's / project's agent and model when they name one (as a new
            # discussion's), else the model of the discussion's current session
            action, eff = self._agent_resolve(feature, body.agent_config, None)
            if body.model_choice is None and self._wants_model(feature, action, None):
                sess = await self._agent_session(doc, eff, None, temporary=True)
            else:
                sess = await self._new_default_session_for_thread(doc, t.last_session_id)
        elif body.session_id:
            sess = self.sessions.get(body.session_id)
        elif same_session or t.last_session_id:
            sess = self.sessions.get(same_session or t.last_session_id)
        else:
            sess = await self._session_for_new_thread(doc, None)
        base = sess
        action, eff = self._agent_resolve(feature, body.agent_config, sess)
        self._one_choice(body.model_choice, action)
        # the team: chosen now (model picker or this message's action; an empty action team clears it), else the one
        # that answered this discussion (not when a session is chosen for this message), else the preferences'
        # (feature, project or this session's, the chosen one's included) — not when a single agent (the model
        # picker, the action clearing the team) or a distill / update is chosen for this message
        shared = feature in ("review", "diff")  # tasks whose team runs as the job itself (agent_dispatch.TEAM_FEATURES)
        mapped = None if shared else agent_systems.thread_system(self.ctx, thread_id)
        sys_id = body.model_choice.agent_system if body.model_choice is not None else None
        soft = False
        inherit = body.model_choice is None and body.chat_action is None and "system_id" not in action
        same_conv = inherit and not body.session_id
        if not sys_id and body.model_choice is None and body.chat_action is None and action.get("system_id"):
            sys_id = action["system_id"]  # a team chosen for this message
        elif same_conv and mapped:  # (the action's agent / model: overrides for the team's agents)
            sys_id = mapped["system_id"]
        elif same_conv and shared and shared_prev:
            sys_id = shared_prev[0]
        elif inherit and eff.get("system_id") and (shared or self._system_fits(doc, False)):
            sys_id, soft = eff["system_id"], not shared
        resume = mapped["run_id"] if mapped and sys_id == mapped["system_id"] else None
        shared_team = bool(sys_id) and shared
        if shared_team:
            self._check_shared_team(str(sys_id))
            workflow = None
        else:
            try:
                workflow = await self._answerer(doc, sys_id, False, bool(pasted or items or body.chat_action))
            except ApiError:
                if not soft:
                    raise
                sys_id, workflow = None, None
        evidence = self._model(doc)[0].text if workflow and not is_chat_path(doc.path) else ""
        if not sys_id and body.model_choice is not None:
            sess = await self.sessions.session_for_model(sess, body.model_choice, self._session_title(doc))
        elif not sys_id and self._wants_model(feature, action, sess):
            sess = await self._agent_session(doc, eff, sess, temporary=self._picks_model(action))
        sess = await self._session_where(doc, sess, explicit=bool(body.session_id))
        self._check_chat_session(doc, sess)
        try:
            _, _, sha = self.docs.current_content(doc)
        except ApiError:
            sha = t.cur_version_sha256
        target = None
        dest = None  # the runtime of another open wiki folder a distill goes into
        shown = body.text
        anchor = json.loads(t.target_json) if t.target_json else None
        side = anchor if isinstance(anchor, dict) and anchor.get("kind") == "side" else None
        trend = self._trend(doc) or ("AI Radar" if self._radar(doc) else None)  # (an AI Radar chat works the same way)
        local = self._local(doc)
        if body.chat_action is not None:
            if not is_chat_path(doc.path) or side is not None or trend or local:
                raise ApiError(400, "INVALID_ACTION", "distill / update are for folder chats")
            from .chats import chat_scope

            if chat_scope(self.ctx, self.docs.workspace_id, doc.path) != "wiki":
                raise ApiError(400, "INVALID_ACTION", "Control Center chats are read-only; use a Wiki chat to edit pages")
            target, dest = check_action(self.ctx, body.chat_action, body.target_path, body.target_workspace)
            shown = action_message(body.chat_action, target, body.text if body.text.strip() != "-" else "",
                                   folder_name(self.ctx, dest) if dest is not None else None)
        chat_sess = sess
        if dest is not None:
            # a distill into another open wiki folder: the agent works there, in a session of its own in that folder
            # (same agent and model; the whole conversation is in the prompt) — the chat goes on in its own session
            if sys_id:
                raise bad_request("an agent system distills into this chat's own folder only; choose a single agent", "AGENT_SYSTEM_NOT_HERE")
            dest_ctx = replace(self.ctx, documents=dest.docs, locks=dest.locks, watcher=dest.watcher, workspace_id=dest.id, workspace_root=dest.root)
            sess = await SessionService(dest_ctx).create_for_provider(chat_sess.provider, f"Distill: {target}", inherit_from=chat_sess)
        asked, keep = html_answers.requested(self.ctx, body.answer_format, t.answer_format)
        user_msg_id = new_id()
        agent_msg_id = new_id()
        await message_inputs.refuse_pictures(self.ctx, None if workflow or sys_id else sess.provider,
                                             bool(pasted or any("data" in it for it in items)))
        recs, pictures = self._stage(thread_id, user_msg_id, items, pasted)  # (before the message is kept)
        try:
            with self.ctx.db.write() as s:
                s.add(Message(id=user_msg_id, thread_id=thread_id, session_id=sess.id, role="user", content=shown, status="completed"))
                s.add(Message(id=agent_msg_id, thread_id=thread_id, session_id=sess.id, role="agent", content="", status="queued"))
                message_inputs.keep(s, thread_id, user_msg_id, recs, pictures)
                tt = s.get(Thread, thread_id)
                if tt:
                    tt.last_session_id = chat_sess.id
                    tt.updated_at = utcnow()
                    if keep:
                        tt.answer_format = keep
        except BaseException:
            message_inputs.discard(self.docs.snapshots_dir, thread_id, user_msg_id)
            raise
        if items:  # (the prompt's text: the message shows its own)
            body.text, shown = body.text or message_inputs.NO_TEXT, shown or message_inputs.NO_TEXT
        dev_extra: dict[str, Any] = {}
        if is_dev_path(doc.path):
            dctx = dict(body.dev_context or {})
            anchor = json.loads(t.target_json) if t.target_json else None
            if isinstance(anchor, dict) and anchor.get("kind") == "code" and not dctx.get("selection"):
                # a discussion about lines of code: every turn of it is about that passage
                if anchor.get("folder"):
                    dctx["folder"] = anchor.get("file")
                else:
                    dctx.update(file=anchor.get("file"), language=anchor.get("language"))
                if anchor.get("folder"):
                    pass
                elif anchor.get("start_line"):
                    dctx["selection"] = {"start_line": anchor.get("start_line"), "end_line": anchor.get("end_line"), "text": anchor.get("quote")}
                else:
                    dctx["whole_file"] = True
            prompt, dev_extra = await self._dev_prompt(doc, body.text, body.dev_kind, dctx, prior)
        elif trend == "AI Radar":
            from .radar.chat import build_prompt as build_radar_prompt

            prompt = build_radar_prompt(self.ctx, question=shown, prior=prior, quote=t.cur_quote if side is not None else None,
                                        main=self._messages(str(side.get("of") or "")) if side is not None else None)
            dev_extra = self._radar_ctx()
        elif trend:
            from .insights.chat import build_trend_prompt

            prompt = build_trend_prompt(self.ctx, repo=trend, question=shown, prior=prior, quote=t.cur_quote if side is not None else None,
                                        main=self._messages(str(side.get("of") or "")) if side is not None else None)
            dev_extra = self._trend_ctx()
        elif local:
            from .local_chat import build_local_prompt, turn_context

            wiki, dev_extra = await turn_context(self.ctx, local, self._refs(doc.path))
            prompt = build_local_prompt(about=local, question=shown, prior=prior, extra=self._extra(doc.path), links=self._links(None),
                                        quote=t.cur_quote if side is not None else None,
                                        main=self._messages(str(side.get("of") or "")) if side is not None else None, wiki=wiki,
                                        drive=dev_extra.get("drive"))
        elif is_chat_path(doc.path) and side is not None:
            prompt = build_side_prompt(question=shown, quote=t.cur_quote, wiki_root=str(self.docs.root), main=self._messages(str(side.get("of") or "")), prior=prior,
                                       extra=self._extra(doc.path), locked=self._locked(), links=self._links(None), control_context=await self._control_context(doc))
        elif is_chat_path(doc.path):
            prompt = build_chat_prompt(question=shown, wiki_root=str(self.docs.root), prior=prior, extra=self._extra(doc.path), about=self._chat_about(doc),
                                       locked=self._locked(dest.locks if dest is not None else None), action=body.chat_action, target=target,
                                       links=self._links(None), side=self._side_questions(doc.id, thread_id) if body.chat_action else None,
                                       control_context=await self._control_context(doc), dest_root=str(dest.root) if dest is not None else None)
        elif is_issue_path(doc.path):
            text, cpath = _pr_copy(self.docs, doc.path)
            prompt = build_issue_prompt(question=body.text, quote=t.cur_quote, copy_text=text, copy_path=cpath, wiki_root=str(self.docs.root),
                                        target=json.loads(t.target_json) if t.target_json else None, prior=prior, extra=self._extra(doc.path))
        elif is_pr_path(doc.path):
            text, cpath = _pr_copy(self.docs, doc.path)
            prompt = build_pr_prompt(question=body.text, quote=t.cur_quote, copy_text=text, copy_path=cpath, wiki_root=str(self.docs.root),
                                     target=json.loads(t.target_json) if t.target_json else None, prior=prior, extra=self._extra(doc.path))
        elif is_radar_path(doc.path):
            prompt = build_prompt(question=body.text, quote=t.cur_quote, document_path=self._radar_file(doc.path), sha256=sha, heading=t.cur_heading,
                                  prior=prior, versions=None, whole_document=t.anchor_state in ("document", "page"),
                                  target=json.loads(t.target_json) if t.target_json else None, extra=self._radar_extra(doc.path),
                                  root=None, links=self._links(None))
        else:
            prompt = build_prompt(question=body.text, quote=t.cur_quote, document_path=doc.path, sha256=sha, heading=t.cur_heading,
                                  prior=prior, versions=self.docs.list_versions(doc.id), whole_document=t.anchor_state in ("document", "page"),
                                  target=json.loads(t.target_json) if t.target_json else None, extra=self._extra(doc.path),
                                  root=str(self.docs.root), links=self._links(doc.path))
        context = {"document_id": doc.id, "document_path": doc.path, "sha256": sha, "quote": t.cur_quote,
                   "attachments": image_attachments(self.docs, doc.path) + thread_attachments(self.docs.snapshots_dir, t),
                   **self._skill_ctx(doc), **dev_extra, "_ref_folders": self._refs(doc.path), **self._web_search(doc.path)}
        context["attachments"] = [*context.get("attachments", []), *pictures]
        if dest is None:  # (in another wiki folder the agent gets that folder's own AGENTS.md and skills)
            context |= self._instructions_ctx(doc, context)
            context |= self._skills_choice_ctx(doc, context)
        if body.chat_action is not None:  # (a retry asks for the same action again: retry())
            context["_chat_action"] = {"action": body.chat_action, "target": target, "workspace": dest.id if dest is not None else None, "note": body.text}
        context |= self._agent_ctx(feature, action, eff, sess, sys_id, fresh=body.session_id == "new" or sess.id != base.id)
        # (not for PR Development, whose turns carry the editor's current file / selection, nor for chats that add
        # fresh data every turn: Control Center and Repo Insights)
        fresh_data = bool(trend) or (is_chat_path(doc.path) and not local and self._chat_scope(doc) != "wiki")
        same = {"local_wiki": dev_extra.get("local_wiki")} if local else None  # (a reference wiki chosen since: the full prompt)
        if not sys_id and not is_dev_path(doc.path) and not fresh_data and body.chat_action is None and self._continues(thread_id, sess.id, sha, same):
            # the agent's own conversation already holds this discussion: send just the new message
            prompt = followup_prompt(shown if is_chat_path(doc.path) or local or trend else body.text, doc.path)
            context["followup"] = True
        section, item_files = message_inputs.prompt_section(self.docs.snapshots_dir, thread_id, recs, items) if recs else ("", [])
        prompt = message_inputs.with_section(prompt, section)
        context["attachments"] = [*context["attachments"], *item_files]
        fmt = html_answers.effective(asked, structured=body.chat_action is not None or bool(dev_extra.get("_handoff")))
        prompt = html_answers.with_format(prompt, fmt, said)
        context["answer_format"] = fmt
        if workflow:
            job_id = self._workflow_answer(workflow, shown, context, sess, thread_id, agent_msg_id, evidence, prior)
        elif sys_id and not shared_team:
            job_id = self._system_answer(sys_id, prompt, context, title=shown, sess=sess, thread_id=thread_id, agent_msg_id=agent_msg_id, resume=resume,
                                         workdir=self._chat_workdir(doc, dev_extra), side=side is not None)
        else:
            job_id = self.jobs.enqueue_turn(session_id=sess.id, thread_id=thread_id, prompt=prompt, context=context, agent_message_id=agent_msg_id,
                                            on_complete=self._handoff_hook(dev_extra, agent_msg_id))
            agent_systems.forget_thread(self.ctx, thread_id)  # another agent answers it now
        with self.ctx.db.write() as s:
            m = s.get(Message, agent_msg_id)
            if m:
                m.job_id = job_id
        return {"message_id": user_msg_id, "job_id": job_id, "session_id": sess.id, "agent_message_id": agent_msg_id}

    # ------------------------------------------------------------------ agent preferences
    MODEL_KEYS = ("provider", "model", "variant")

    def _agent_feature(self, doc: Document, thread: Thread | None = None, pr_review: bool = False) -> str:
        """The agent_prefs feature of a discussion: a diff comment, PR Development, an agent review, an issue's analysis,
        a Local / machine chat, a folder chat (with its side questions) or a document discussion."""
        if thread is not None and thread.diff_json:
            return "diff"
        if is_dev_path(doc.path):
            return "development"
        if pr_review and is_pr_path(doc.path) and not is_issue_path(doc.path):
            return "review"
        if is_issue_path(doc.path):
            return "root_cause"
        local = self._local(doc)
        if local:
            return "machine" if local.get("machine") or local.get("drive") else "local"
        return "chat" if is_chat_path(doc.path) else "discussion"

    def _agent_resolve(self, feature: str, cfg: Any, base: AgentSession | None) -> tuple[dict[str, str], dict[str, str]]:
        """(this message's own choice, the effective configuration over the preferences and `base`'s own model)."""
        action = agent_prefs.config_dict(cfg)
        eff = agent_prefs.resolve(self.ctx, feature, session_id=base.id if base is not None else None, action=action or None)
        return action, dict(eff)

    def _base_session(self, doc: Document, requested: str | None) -> AgentSession | None:
        """The existing session a new discussion would start from (None: a new one), as _session_for_new_thread."""
        if requested == "new":
            return None
        if requested:
            return self.sessions.get(requested)
        return self._session_or_none(doc.default_session_id)

    def _one_choice(self, choice: ModelChoiceIn | None, action: dict[str, str]) -> None:
        """The legacy model picker (model_choice) and the agent picker (agent_config) do not both choose the agent,
        model or team of one message: one of them would be ignored."""
        if choice is not None and (self._picks_model(action) or "system_id" in action):
            raise bad_request("choose the agent, model or team of this message in one picker: model_choice or agent_config "
                              "(agent_config's instructions may go with either)", "AGENT_CHOICE_CONFLICT")

    def _picks_model(self, action: dict[str, str]) -> bool:
        return any(k in action for k in self.MODEL_KEYS)

    def _wants_model(self, feature: str, action: dict[str, str], base: AgentSession | None) -> bool:
        """Whether the agent / model comes from this message or the preferences rather than the session in use: the
        message's own choice; for an existing session its session preference; for a new one the feature's or
        project's preference (unconfigured: the session is chosen as before)."""
        if self._picks_model(action):
            return True
        ls = agent_prefs.layers(self.ctx, feature, agent_prefs.project_id(self.ctx) or None, base.id if base is not None else None)
        names = ("session",) if base is not None else ("feature", "project")
        return any(k in ls[n] for n in names for k in self.MODEL_KEYS)

    async def _agent_session(self, doc: Document, eff: dict[str, str], base: AgentSession | None, *, temporary: bool = False) -> AgentSession:
        """A session running the effective agent / model: `base` when it already does, else a new one. The resolved
        configuration is taken as it is: a model or reasoning level it leaves out (or a layer / the action cleared) is
        the provider's own default, never filled in again with the app's default (sessions.session_for_model's
        "default" of the legacy model picker)."""
        assert self.ctx.providers is not None
        provider = eff.get("provider") or (base.provider if base else None) or self.ctx.providers.default_provider()
        if not provider:
            raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
        self.ctx.providers.get(provider)
        model, variant = clean_model(eff.get("model"), eff.get("variant"))
        if base is not None and (base.provider, base.model or None, base.variant or None) == (provider, model, variant):
            sess = base
        else:
            row = await self.sessions._create_for_provider(provider, self._session_title(doc) or (base.display_name if base else None))
            sess = self.sessions.set_model(row.id, model, variant)
        if temporary:  # this message's own agent / model: its discussion goes on with it, other discussions do not
            return sess
        with self.ctx.db.write() as s:
            d = s.get(Document, doc.id)
            if d and d.default_session_id is None:
                d.default_session_id = sess.id
        return sess

    def _shared_team_of(self, thread_id: str) -> tuple[str, str] | None:
        """(team, feature) of the discussion's last turn when the shared team dispatch ran it, else None."""
        with self.ctx.db.read() as s:
            last = s.query(Job).filter(Job.thread_id == thread_id, Job.kind == "turn").order_by(Job.created_at.desc()).first()
            job_id = last.id if last is not None else None
        ctx = self._job_context(job_id)
        cfg = agent_dispatch.config_of(ctx) or {}
        if cfg.get("dispatch") != "team" or not cfg.get("system_id"):
            return None
        feature = str(cfg.get("feature") or ctx.get("_agent_feature") or "")
        return (str(cfg["system_id"]), feature) if feature in ("review", "diff") else None

    def _team_of(self, action: dict[str, str], eff: dict[str, Any]) -> str | None:
        """The team of a task its job runs through the shared team dispatch: the action's (an empty one clears the
        inherited team), else the preferences'."""
        if "system_id" in action:
            return action["system_id"] or None
        return eff.get("system_id") or None

    def _check_shared_team(self, sys_id: str) -> None:
        """A team the shared dispatch (agent_dispatch.team_spec) can run, checked before the job is queued."""
        if sys_id.startswith("studio:"):
            raise bad_request("Studio workflows answer wiki discussions and Wiki chats only.", "WORKFLOW_NOT_HERE")
        agent_systems.prepare(self.ctx, sys_id)

    def _system_fits(self, doc: Document, pr_review: bool) -> bool:
        try:
            self._check_system_here(doc, pr_review, None)
        except ApiError:
            return False
        return True

    def _agent_ctx(self, feature: str, action: dict[str, str], eff: dict[str, str], sess: AgentSession, sys_id: str | None,
                   *, fresh: bool) -> dict[str, Any]:
        """The job context of a turn's agent configuration: the final one (which wins) is what actually runs — the
        team, or the session's agent and model — with the effective instructions."""
        final: dict[str, str] = {k: v for k, v in eff.items() if v and k == "instructions"}
        if sys_id:
            final["system_id"] = sys_id
            # the overrides for the team's agents (agent_dispatch.team_spec): those resolved with the team (preferences at
            # or above it, and this message's agent / model), else — another team, a conversation's own — the action's
            # (an explicit empty override is kept: it clears the members' own model / reasoning level)
            if eff.get("system_id") == sys_id:
                final |= {f"team_{k}": eff[f"team_{k}"] for k in self.MODEL_KEYS if f"team_{k}" in eff}
            else:
                final |= {f"team_{k}": action[k] for k in self.MODEL_KEYS if k in action}
        else:
            final |= {k: v for k, v in (("provider", sess.provider), ("model", sess.model), ("variant", sess.variant)) if v}
        out: dict[str, Any] = {"_agent_feature": feature, "_agent_action": action, "_agent_effective": final}
        if fresh:
            out["_agent_new"] = True
        return out

    def _stage(self, thread_id: str, message_id: str, items: list[dict[str, Any]],
               pasted: list[tuple[bytes, str]]) -> tuple[list[dict[str, Any]], list[str]]:
        """Write a message's items and pasted pictures before the message is kept: (the items' records, the paths of
        the pasted pictures). Nothing is left of them when one cannot be written."""
        return stage_inputs(self.docs.snapshots_dir, thread_id, message_id, items, pasted)

    async def _answerer(self, doc, sid, pr_review, non_text):
        if not sid:
            return None
        if not sid.startswith("studio:"):
            self._check_system_here(doc, pr_review, agent_systems.prepare(self.ctx, sid))
            return None
        if (non_text or self._local(doc) or is_issue_path(doc.path) or image_attachments(self.docs, doc.path)
                or (is_chat_path(doc.path) and self._chat_scope(doc) != "wiki")):
            raise bad_request("Studio workflows answer text questions in wiki discussions and Wiki chats only.",
                              "WORKFLOW_NOT_HERE")
        self._check_system_here(doc, pr_review, None)
        return await asyncio.to_thread(studio_discussions.resolve, self.ctx, sid)

    def _workflow_answer(self, workflow, question, context, sess, thread_id, message_id, text, prior):
        from .chats import chat_about
        from .discussion_evidence import collect, with_sources

        path = context["document_path"]
        source = context.get("quote") or (text if not is_chat_path(path) else "")
        about = chat_about(self.ctx, self.docs.workspace_id, path) if is_chat_path(path) else None
        return studio_discussions.answer(self.ctx, workflow, question=question,
                                         evidence=lambda: collect(self.docs.root, path, question, source, prior, about),
                                         format_answer=with_sources,
                                         session_id=sess.id, thread_id=thread_id, message_id=message_id,
                                         context={**{k: context.get(k) for k in ("document_id", "document_path", "sha256", "answer_format")},
                                                  **{k: context[k] for k in AGENT_KEYS if k in context}})

    def _check_system_here(self, doc: Document, pr_review: bool, tree: dict[str, Any] | None) -> None:
        """Agent systems answer wiki page / passage discussions, folder chats and Local / machine chats (with their side
        questions); in a Local or machine chat every agent of the system (`tree`, its snapshot) must work where the
        chat's folder is: this server, or that machine."""
        if (pr_review or is_dev_path(doc.path) or is_pr_path(doc.path) or is_radar_path(doc.path)
                or self._trend(doc) or self._radar(doc)):
            raise bad_request("an agent system can answer wiki discussions, folder chats and Local / machine chats only", "AGENT_SYSTEM_NOT_HERE")
        if is_chat_path(doc.path) and self._private(doc):  # (a team's runs are kept apart from the chat: not private)
            from .radar.people import SINGLE_AGENT

            raise bad_request(SINGLE_AGENT, "AGENT_SYSTEM_NOT_HERE")
        about = self._local(doc)
        if not about or tree is None:
            return
        want = self._chat_machine(about)
        where = "this server" if want == "local" else f"the machine {want}"
        off = [f"{a['name']} works on {'this server' if (a.get('machine') or 'local') == 'local' else a.get('machine')}"
               for _, a in agent_systems.walk(tree) if (a.get("machine") or "local") != want]
        if off:
            raise bad_request(f"this chat's folder is on {where}: every agent of \"{tree['name']}\" must work there (Agent Studio → Teams → "
                              f"the agent → Works on): " + "; ".join(off[:5]), "AGENT_SYSTEM_NOT_HERE")

    @staticmethod
    def _chat_machine(about: dict[str, Any]) -> str:
        """Where a Local / machine chat's folder is: "local" (this server) or the machine's name."""
        return str(about.get("drive") or about.get("machine") or "local")

    def _chat_workdir(self, doc: Document, dev_extra: dict[str, Any]) -> dict[str, Any] | None:
        """Where the agents of a system answering this discussion work, as its single agent does. A wiki page's
        discussion or a folder chat: the wiki's folder (`wiki`), so they get its AGENTS.md by default. A Local / machine
        chat: the chat's folder — on this server its working folder (`_cwd`); when the chat's agent runs on the machine
        (`_remote`), the folder there, which the agents reach through their helpers. None (the run's own folder) for a
        Control Center chat, which is answered from the data in its prompt."""
        about = self._local(doc)
        if not about:
            if is_chat_path(doc.path) and self._chat_scope(doc) != "wiki":
                return None
            return {"path": str(self.docs.root), "machine": "local", "remote": False, "wiki": True}
        return {"path": str(dev_extra.get("_cwd") or about.get("cwd") or ""), "machine": self._chat_machine(about),
                "remote": bool(dev_extra.get("_remote"))}

    def _system_answer(self, sys_id: str, prompt: str, context: dict[str, Any], *, title: str, sess: AgentSession, thread_id: str,
                       agent_msg_id: str, resume: str | None = None, workdir: dict[str, Any] | None = None, side: bool = False) -> str:
        """The question answered by a run of the agent system (agent_systems.answer): its job."""
        keep = ("document_id", "document_path", "sha256", "quote", "answer_format")
        final = context.get("_agent_effective") or {}
        extra: dict[str, Any] = {k: context[k] for k in AGENT_KEYS if k in context}
        if final:
            extra["agent_config"] = final  # (a team's run does not go through the turn dispatch: its receipt is set here)

        prompt = agent_dispatch.with_instructions(prompt, final)
        # the checked snapshot the run works on (with this run's overrides, if any): the job records it as its receipt
        # (team_run: the team's name and members as they ran, whatever later edits of the team change)
        spec = None if sys_id.startswith("studio:") else agent_dispatch.team_spec(self.ctx, {**final, "system_id": sys_id})
        job_ctx = agent_dispatch.with_team_spec({**{k: context.get(k) for k in keep}, **extra}, spec)
        return agent_systems.answer(self.ctx, sys_id, prompt, title=title, session_id=sess.id, thread_id=thread_id,
                                    agent_message_id=agent_msg_id, document_path=str(context.get("document_path") or ""),
                                    attachments=list(context.get("attachments") or []), context=job_ctx,
                                    resume=resume, workdir=workdir, side=side, tree=spec["tree"] if spec else None)

    def _chat_scope(self, doc: Document) -> str:
        from .chats import chat_scope

        return chat_scope(self.ctx, self.docs.workspace_id, doc.path)

    def _continues(self, thread_id: str, session_id: str, sha: str | None, same: dict[str, Any] | None = None) -> bool:
        """This turn continues the agent conversation that already has the discussion in it: the discussion's last turn
        ran (and completed) in this same session, no other turn used the session since, the file is unchanged (and
        the last turn's context had the values of `same`)."""
        with self.ctx.db.read() as s:
            last = s.query(Job).filter(Job.thread_id == thread_id, Job.kind == "turn").order_by(Job.created_at.desc()).first()
            if last is None or last.session_id != session_id or last.status != "completed":
                return False
            if s.query(Job).filter(Job.session_id == session_id, Job.created_at > last.created_at, Job.id != last.id).count():
                return False  # another discussion (or a preview…) spoke in this session since
            sess = s.get(AgentSession, session_id)
            if sess is None or not sess.native_id:
                return False
            ctx_json = last.context_json
        try:
            prev = json.loads(ctx_json or "{}")
        except ValueError:
            return False
        if (agent_dispatch.config_of(prev) or {}).get("dispatch") == "team":
            return False  # a team answered it (in its members' sessions): this session's conversation does not hold it
        return bool(sha) and prev.get("sha256") == sha and all(prev.get(k) == v for k, v in (same or {}).items())

    def _handoff_hook(self, dev_extra: dict[str, Any], agent_msg_id: str):
        """After a code-changing PR Development turn: its waw-handoff block becomes a handoff (evidence.capture_dev_handoff)."""
        dev_id = dev_extra.get("dev_id")
        if not dev_id or not dev_extra.get("_handoff"):
            return None
        ctx = self.ctx

        async def on_complete(_job_id: str) -> None:
            from . import evidence

            with ctx.db.read() as s:
                m = s.get(Message, agent_msg_id)
                status, content = (m.status, m.content or "") if m else ("failed", "")
            if status != "completed":
                return
            res = await evidence.capture_dev_handoff(ctx, dev_id, content)
            if res is None:
                return
            if res.get("problem"):
                note = f"*Handoff not recorded: {res['problem']}.*"
            elif res.get("state") == "bound":
                note = f"*Handoff recorded for commit {res['commit'][:12]} — the reviewer's agent gets it.*"
            else:
                note = "*Handoff recorded: it is attached to the next commit you make from the app.*"
            with ctx.db.write() as s:
                m = s.get(Message, agent_msg_id)
                if m is not None:
                    m.content = (m.content or "").rstrip() + "\n\n" + note

        return on_complete

    async def _dev_prompt(self, doc: Document, question: str, kind: str | None, context: dict[str, Any] | None,
                          prior: list[dict[str, str]] | None) -> tuple[str, dict[str, Any]]:
        from .development.agent import dev_turn
        from .development.service import DevService

        if context is not None and len(json.dumps(context, default=str)) > 600_000:
            raise bad_request("the editor context is too large", "CONTEXT_TOO_LARGE")
        row = DevService(self.ctx).for_document(doc)
        if row is None:
            raise not_found("development workspace not found", "DEV_WORKSPACE_NOT_FOUND")
        return await dev_turn(self.ctx, row, question=question, kind=kind or "ask", context=context, prior=prior, refs=self._refs(doc.path))

    def _trend(self, doc: Document) -> str | None:
        """The repository of a trend chat (an agent on the Repo Insights data), else None."""
        if not is_chat_path(doc.path):
            return None
        from .insights.chat import trend_of

        return trend_of(self.ctx, self.docs.workspace_id, doc.path)

    def _local(self, doc: Document) -> dict[str, str] | None:
        """What a local chat is about (a Local files folder / file: {path, kind, cwd}), else None."""
        if not is_chat_path(doc.path):
            return None
        from .local_chat import local_of

        return local_of(self.ctx, self.docs.workspace_id, doc.path)

    def _radar(self, doc: Document) -> bool:
        """Whether it is an AI Radar chat (an agent on the radar's data)."""
        if not is_chat_path(doc.path):
            return False
        from .radar.chat import radar_of

        return radar_of(self.ctx, self.docs.workspace_id, doc.path)

    def _private(self, doc: Document) -> bool:
        """Whether it is a private chat: an AI Radar discussion of a person's post (radar.people.mark_private_chat)."""
        from .radar.people import private_chat_owner

        return private_chat_owner(self.ctx, self.docs.workspace_id, doc.path) is not None

    def _radar_ctx(self) -> dict[str, Any]:
        from .radar import settings as radar_settings

        return {"_cwd": str(radar_settings.data_dir(self.ctx))}

    def _web_search(self, path: str) -> dict[str, Any]:
        """{"_web_search": True} for a chat that searches the web: an AI Radar summary of a person (their X / Facebook posts)."""
        from .kv import kv_get
        from .radar import people as radar_people

        key = kv_get(self.ctx, f"insights_disc_doc:{self.ctx.workspace_id}:{path}", None)
        return {"_web_search": True} if isinstance(key, str) and key.startswith(radar_people.SUMMARY_PREFIX) else {}

    def _trend_ctx(self) -> dict[str, Any]:
        from .insights import settings as insights_settings

        return {"_cwd": str(insights_settings.data_dir(self.ctx))}

    def _messages(self, thread_id: str) -> list[dict[str, str]]:
        with self.ctx.db.read() as s:
            return html_answers.trim_prior([{"role": m.role, "content": m.content}
                                            for m in s.query(Message).filter_by(thread_id=thread_id).order_by(Message.created_at).all()
                                            if m.status == "completed"]) or []

    def _side_questions(self, doc_id: str, main_id: str) -> list[dict[str, Any]]:
        """The side questions asked about parts of a chat (each: the selected part and its Q&A), oldest first."""
        out: list[dict[str, Any]] = []
        with self.ctx.db.read() as s:
            for t in s.query(Thread).filter_by(document_id=doc_id).order_by(Thread.created_at).all():
                a = json.loads(t.target_json) if t.target_json else None
                if isinstance(a, dict) and a.get("kind") == "side" and a.get("of") == main_id:
                    out.append({"quote": t.cur_quote, "messages": self._messages(t.id)})
        return [x for x in out if x["messages"]]

    async def _session_where(self, doc: Document, sess: AgentSession, explicit: bool) -> AgentSession:
        """A machine chat whose mode changed since `sess` last spoke: the agent now runs elsewhere (this server / the
        machine), where that agent session does not exist, so a new session continues (the conversation so far goes
        in its prompt). Not when the user chose the session."""
        local = self._local(doc) if not explicit and sess.native_id else None
        if not local or not local.get("drive"):
            return sess
        with self.ctx.db.read() as s:
            last = s.query(Job).filter(Job.session_id == sess.id, Job.kind == "turn").order_by(Job.created_at.desc()).first()
            ctx_json = last.context_json if last else None
        try:
            prev = json.loads(ctx_json or "{}")
        except ValueError:
            prev = {}
        ran = ((prev.get("_remote") or {}).get("machine") or "") if isinstance(prev.get("_remote"), dict) else ""
        if last is None or ran == (local.get("machine") or ""):
            return sess
        return await self.sessions.create_for_provider(sess.provider, self._session_title(doc), inherit_from=sess)

    def _check_chat_session(self, doc: Document, agent: AgentSession) -> None:
        from .chats import chat_scope

        control = is_chat_path(doc.path) and chat_scope(self.ctx, doc.workspace_id, doc.path) == "control_center"
        if control and agent.origin != "app":
            raise bad_request("Control Center requires its own app-created agent session", "INVALID_CHAT_SESSION")
        with self.ctx.db.read() as session:
            others = session.query(Document).join(Thread, Thread.document_id == Document.id).join(Job, Job.thread_id == Thread.id).filter(
                Job.session_id == agent.id, Document.id != doc.id).distinct().all()
        if any(control or (is_chat_path(other.path) and chat_scope(self.ctx, other.workspace_id, other.path) == "control_center") for other in others):
            raise bad_request("Control Center agent sessions cannot be shared with other conversations", "INVALID_CHAT_SESSION")

    async def _control_context(self, doc: Document) -> dict[str, Any] | None:
        from .chats import chat_scope
        from .control_center import snapshot

        if chat_scope(self.ctx, self.docs.workspace_id, doc.path) != "control_center":
            return None
        return await snapshot(self.ctx, doc.path)

    def _chat_about(self, doc: Document) -> dict[str, str] | None:
        from .chats import chat_about

        return chat_about(self.ctx, self.docs.workspace_id, doc.path)

    def _refs(self, doc_path: str) -> list[str]:
        """The reference folders of this discussion (its chat's, its repository's, its wiki folder's): their skills."""
        from .kv import reference_dirs

        return reference_dirs(self.ctx, doc_path, self.docs.workspace_id)

    def _skill_ctx(self, doc: Document) -> dict[str, Any]:
        """The project the discussion belongs to, whose skills come first: the folder of the document discussed, the
        folder / file a chat is about, a PR's connected local checkout (open and connected folders are added anyway)."""
        if is_pr_path(doc.path):
            from .documents import PR_PREFIX
            from .local_repos import get_link

            parts = doc.path[len(PR_PREFIX):].split("/")
            link = get_link(self.ctx, f"{parts[0]}/{parts[1]}") if len(parts) == 3 else None
            return {"_skill_folders": [link["path"]]} if link else {}
        if is_chat_path(doc.path):
            from .chats import chat_about

            local = self._local(doc)
            if local and (local.get("machine") or local.get("drive")):
                return {}  # (on a machine its skills there load natively and the window's are copied there; a machine chat has no project)
            if local:
                from .local_chat import wiki_root

                p = Path(local["path"])
                wiki = wiki_root(self.ctx, local)  # (its reference wiki)
                return {"_skill_folders": [str(p if local["kind"] == "folder" else p.parent), local["cwd"], *([wiki] if wiki else [])]}
            about = chat_about(self.ctx, self.docs.workspace_id, doc.path)
            if not about:
                return {}
            p = self.docs.root / about["path"]
            return {"_skill_folders": [str(p if about["kind"] == "folder" else p.parent)]}
        if is_dev_path(doc.path) or is_radar_path(doc.path):
            return {}
        return {"_skill_folders": [str((self.docs.root / doc.path).parent)]}

    def instruction_folders(self, doc: Document) -> tuple[bool, Path | None, list[str]]:
        """For choosing the AGENTS.md files of this chat (or page's discussions): (whether they can be chosen — not when
        the agent runs on a machine or in PR Development —, the working folder whose project files the CLI would load,
        the folders whose AGENTS.md files are offered unticked: the skill, reference and open folders)."""
        if is_dev_path(doc.path):
            return False, None, []
        native: Path | None = self.docs.root
        if self._trend(doc) or self._radar(doc) or is_radar_path(doc.path):
            native = None
        local = self._local(doc)
        if local:
            if local.get("machine"):
                return False, None, []
            if local.get("drive"):
                from .machine_chat import LOCAL

                if local.get("mode") == "machine" and local["drive"] != LOCAL:
                    return False, None, []
                native = Path.home() if local["drive"] == LOCAL else None
            else:
                native = Path(local["cwd"])
        assert self.jobs is not None
        folders = [str(p) for p in self.jobs.skill_folders(self.docs.root, native, {**self._skill_ctx(doc), "_ref_folders": self._refs(doc.path)})]
        return True, native, folders

    def skills_choosable(self, doc: Document) -> bool:
        """Whether the skills of this chat (or page's discussions) can be chosen: as its AGENTS.md files, not in PR
        Development nor when the agent runs on a machine (there every connected folder's skills are copied)."""
        return self.instruction_folders(doc)[0]

    def _skills_choice_ctx(self, doc: Document, context: dict[str, Any]) -> dict[str, Any]:
        """The skills of this chat: those of its own folders, or those chosen for it (`_skill_choice`)."""
        from .skills import chat_choice

        if context.get("_remote") or not self.skills_choosable(doc):
            return {}
        return {"_skill_choice": {"paths": chat_choice(self.ctx, doc.id)}}

    def _instructions_ctx(self, doc: Document, context: dict[str, Any]) -> dict[str, Any]:
        """The AGENTS.md files chosen for this chat (or page's discussions), given instead of those the CLI finds."""
        from .instructions import chat_choice

        chosen = chat_choice(self.ctx, doc.id)
        if chosen is None or context.get("_remote") or not self.instruction_folders(doc)[0]:
            return {}
        return {"_instructions": [p for p in chosen if Path(p).is_file()], "_isolate": "instructions"}

    def _locked(self, locks: Any = None) -> list[str]:
        locks = locks if locks is not None else self.ctx.locks
        return sorted({x["path"] or "(the whole folder)" for x in locks.list()}) if locks is not None else []

    def _links(self, doc_path: str | None) -> str:
        """Ask the agent to link what it refers to (the reader opens those links)."""
        from .refs import citation_rules

        return citation_rules(self.ctx, self.docs.root / doc_path if doc_path else None)

    def _radar_file(self, doc_path: str) -> str:
        """Where AI Radar's copy of a paper / post is (the agent reads that file)."""
        from .radar.reader import snapshot_path

        p = snapshot_path(self.docs.snapshots_dir, doc_path)
        return str(p) if p else doc_path

    def _radar_extra(self, doc_path: str) -> str:
        from .radar.reader import discussion_extra

        return discussion_extra(self.docs.snapshots_dir, doc_path)

    def _extra(self, doc_path: str) -> str | None:
        """Extra reference folders the user added for this wiki folder / this PR's repository."""
        from .kv import extra_context

        return extra_context(self.ctx, doc_path, self.docs.workspace_id)

    async def _new_default_session_for_thread(self, doc: Document, current_session_id: str | None = None) -> AgentSession:
        """`new` for a reply: new session for this thread only (does not change the document default).
        It starts on the model of the thread's current session (else the document's)."""
        assert self.ctx.providers is not None
        provider = self.ctx.providers.default_provider()
        if not provider:
            raise ApiError(503, "PROVIDER_UNAVAILABLE", "no default agent provider configured")
        source = self._session_or_none(current_session_id) or self._session_or_none(doc.default_session_id)
        return await self.sessions.create_for_provider(provider, self._session_title(doc), inherit_from=source)

    def _session_title(self, doc: Document) -> str:
        if is_dev_path(doc.path):
            from .development.service import DevService

            row = DevService(self.ctx).for_document(doc)
            return f"Dev: {row.name}" if row else "Dev"
        return f"Wiki: {doc.path}"

    def _session_or_none(self, session_id: str | None) -> AgentSession | None:
        if not session_id:
            return None
        with self.ctx.db.read() as s:
            return s.get(AgentSession, session_id)

    # ------------------------------------------------------------------ retry
    async def retry(self, thread_id: str, message_id: str, session_id: str | None, answer_format: str | None = None,
                    agent_config: AgentConfig | None = None) -> dict[str, Any]:
        """Explicit retry: a new job attached to the same discussion for a failed/cancelled/interrupted agent message."""
        with self.ctx.db.read() as s:
            t = s.get(Thread, thread_id)
            if t is None:
                raise not_found("thread not found", "THREAD_NOT_FOUND")
            msgs = s.query(Message).filter_by(thread_id=thread_id).order_by(Message.created_at).all()
        target = next((m for m in msgs if m.id == message_id), None)
        if target is None or target.role != "agent":
            raise not_found("agent message not found", "MESSAGE_NOT_FOUND")
        if target.status not in ("failed", "cancelled", "interrupted"):
            raise conflict("MESSAGE_NOT_RETRYABLE", f"message status is {target.status}")
        idx = msgs.index(target)
        user = next((m for m in reversed(msgs[:idx]) if m.role == "user"), None)
        if user is None:
            raise conflict("MESSAGE_NOT_RETRYABLE", "no user question found for this message")
        again = self._chat_action_of(target.job_id)
        if agent_config is None:  # the agent the failed turn was asked for (its action), over the preferences of now
            prev = self._job_context(target.job_id).get("_agent_action")
            prev = agent_prefs.config_dict(prev) if isinstance(prev, dict) else {}
            if session_id:  # a session chosen for the retry: its agent answers (the replayed action keeps its instructions)
                prev = {k: v for k, v in prev.items() if k not in (*self.MODEL_KEYS, "system_id")}
            agent_config = AgentConfig(**prev) if prev else None
        # (a distill's answer ran in a session of the folder it went into: the chat goes on in its own)
        ran = None if session_id or again else self._session_or_none(target.session_id)
        same = ran.id if ran is not None and ran.workspace_id == self.docs.workspace_id else None
        if again:  # a distill / update: the action itself (its page, its folder, its checks), not its message as a question
            return await self.add_message(thread_id, MessageIn(text=str(again.get("note") or "-"), chat_action=again.get("action"), target_path=again.get("target"),
                                                               target_workspace=again.get("workspace"), session_id=session_id, answer_format=answer_format,
                                                               agent_config=agent_config), same_session=same, again_of=user.id)
        return await self.add_message(thread_id, MessageIn(text=user.content, session_id=session_id, answer_format=answer_format, agent_config=agent_config),
                                      same_session=same, again_of=user.id)

    def _job_context(self, job_id: str | None) -> dict[str, Any]:
        if not job_id:
            return {}
        with self.ctx.db.read() as s:
            job = s.get(Job, job_id)
            ctx_json = job.context_json if job is not None else None
        try:
            found = json.loads(ctx_json or "{}")
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}

    def _chat_action_of(self, job_id: str | None) -> dict[str, Any] | None:
        """The distill / update a turn was (what add_message kept in its context)."""
        if not job_id:
            return None
        with self.ctx.db.read() as s:
            job = s.get(Job, job_id)
            ctx_json = job.context_json if job is not None else None
        try:
            found = json.loads(ctx_json or "{}").get("_chat_action")
        except ValueError:
            return None
        return found if isinstance(found, dict) and found.get("action") else None

    # ------------------------------------------------------------------ reanchor
    def reanchor(self, thread_id: str, body: "AnchorUpdateIn") -> dict[str, Any]:
        with self.ctx.db.read() as s:
            t = s.get(Thread, thread_id)
            if t is None:
                raise not_found("thread not found", "THREAD_NOT_FOUND")
            doc = s.get(Document, t.document_id)
        assert doc is not None
        model, sha = self._model(doc)
        if sha != body.version_sha256:
            raise conflict(DOCUMENT_VERSION_CONFLICT, "document changed; reload before reanchoring", current_sha256=sha)
        err = anchoring.validate_offsets(model.text, body.start, body.end, body.quote)
        if err:
            res = anchoring.resolve(anchoring.Anchor(sha + "-stale", body.quote, body.prefix, body.suffix, body.start, body.end, body.heading), model.text, sha)
            if res.start is None or res.end is None:
                raise bad_request(f"invalid anchor: {err}", INVALID_ANCHOR, state=res.state)
            body.start, body.end = res.start, res.end
        with self.ctx.db.write() as s:
            tt = s.get(Thread, thread_id)
            assert tt is not None
            tt.cur_version_sha256 = sha
            tt.cur_quote = body.quote
            tt.cur_prefix = body.prefix
            tt.cur_suffix = body.suffix
            tt.cur_start = body.start
            tt.cur_end = body.end
            tt.cur_heading = body.heading or model.heading_for(body.start)
            tt.anchor_state = "attached"
            tt.updated_at = utcnow()
            s.add(AnchorHistory(id=new_id(), thread_id=thread_id, kind="manual", version_sha256=sha, quote=body.quote,
                                prefix=body.prefix, suffix=body.suffix, start=body.start, end=body.end,
                                heading=tt.cur_heading, state="attached"))
        return {"thread_id": thread_id, "anchor_state": "attached", "version_sha256": sha}

    def anchor_history(self, thread_id: str) -> dict[str, Any]:
        with self.ctx.db.read() as s:
            t = s.get(Thread, thread_id)
            if t is None:
                raise not_found("thread not found", "THREAD_NOT_FOUND")
            rows = s.query(AnchorHistory).filter_by(thread_id=thread_id).order_by(AnchorHistory.created_at).all()
            return {
                "thread_id": thread_id,
                "original": anchoring.Anchor(t.orig_version_sha256, t.orig_quote, t.orig_prefix, t.orig_suffix, t.orig_start, t.orig_end, t.orig_heading).as_dict(),
                "history": [
                    {"kind": h.kind, "version_sha256": h.version_sha256, "quote": h.quote, "start": h.start, "end": h.end,
                     "heading": h.heading, "state": h.state, "created_at": iso(h.created_at)}
                    for h in rows
                ],
            }


# ---------------------------------------------------------------------- schemas


class TargetIn(BaseModel):
    kind: Literal["text", "page", "area", "image"]
    page: int | None = Field(None, ge=1, le=100000)
    unit: Literal["page", "slide"] = "page"
    rect: list[float] | None = Field(None, min_length=4, max_length=4)  # x, y, w, h as fractions of the page
    label: str | None = Field(None, max_length=200)


class ThreadCreateIn(BaseModel):
    model_choice: ModelChoiceIn | None = None  # another model / reasoning level for this discussion
    # this message's agent action (agent_prefs): agent, model, level, team, additional instructions over the preferences
    agent_config: AgentConfig | None = None
    version_sha256: str
    quote: str = Field("", max_length=20000)
    prefix: str = Field("", max_length=80)
    suffix: str = Field("", max_length=80)
    start: int = Field(0, ge=0)
    end: int = Field(0, ge=0)
    heading: str | None = None
    # the message (empty: a message of its items only)
    question: str = Field("", max_length=100000)
    session_id: str | None = None  # app session id, or "new"
    # A discussion about the document as a whole (no passage): used for PDFs and other formats without text anchors.
    whole_document: bool = False
    # A page / slide / area / picture of a laid-out document (PDF, Office layout view) or a picture in a text view.
    target: "TargetIn | None" = None
    # data:image/...;base64 — the page render, area crop or picture (required for page/area/image targets)
    image: str | None = Field(None, max_length=17_000_000)
    # PR tab: an agent review — its line comments are added to the diff as suggestions (Apply / Discard)
    pr_review: bool = False
    # folder chats: material for the first turn that is not part of the user's message (e.g. a repository's git log)
    chat_brief: str | None = Field(None, max_length=400_000)
    # PR Development: what kind of task (ask/explain/fix/tests/implement/review/ci/verify) and the editor's context
    dev_kind: str | None = Field(None, max_length=20)
    dev_context: dict[str, Any] | None = None
    # folder chats: a side question about a part (quote) of an answer in the chat's conversation (thread side_of)
    side_of: str | None = Field(None, max_length=64)
    side_message_id: str | None = Field(None, max_length=64)
    # pictures pasted into the composer (data:image/…;base64 URLs): they go with this message
    images: list[Annotated[str, Field(max_length=17_000_000)]] = Field(default_factory=list, max_length=MAX_PASTED_IMAGES)
    # the message's inputs in their order (message_inputs, Designer's wire shape): [{name, mediaType, text}] UTF-8
    # documents and [{name, mediaType, data_url}] pictures; checked by studio.mixed_inputs.parse_items
    items: Any = None
    # the form of the answer: "html" asks for a page shown in the conversation when the answer has a shape
    # (html_answers); it stays the conversation's form. None: the conversation's form, else the account's default
    answer_format: Literal["markdown", "html"] | None = None


class MessageIn(BaseModel):
    model_choice: ModelChoiceIn | None = None  # continue with another model / reasoning level
    agent_config: AgentConfig | None = None  # this message's agent action (see ThreadCreateIn)
    text: str = Field("", max_length=100000)  # (empty: a message of its items only)
    session_id: str | None = None
    # folder chats: turn the conversation into wiki content — distill (into target_path) or update the source pages;
    # `text` is then an optional note for the agent ("-" for none)
    chat_action: str | None = None
    target_path: str | None = Field(None, max_length=1000)
    # distill: the open wiki folder the page goes into (None: the chat's own); its locks apply, and its Diff shows it
    target_workspace: str | None = Field(None, max_length=64)
    dev_kind: str | None = Field(None, max_length=20)  # PR Development (see ThreadCreateIn)
    dev_context: dict[str, Any] | None = None
    # pictures pasted into the composer (data:image/…;base64 URLs): they go with this message
    images: list[Annotated[str, Field(max_length=17_000_000)]] = Field(default_factory=list, max_length=MAX_PASTED_IMAGES)
    # the message's inputs in their order (message_inputs, Designer's wire shape): [{name, mediaType, text}] UTF-8
    # documents and [{name, mediaType, data_url}] pictures; checked by studio.mixed_inputs.parse_items
    items: Any = None
    # the form of the answer: "html" asks for a page shown in the conversation when the answer has a shape
    # (html_answers); it stays the conversation's form. None: the conversation's form, else the account's default
    answer_format: Literal["markdown", "html"] | None = None


class AnchorUpdateIn(BaseModel):
    version_sha256: str
    quote: str = Field(min_length=1, max_length=20000)
    prefix: str = Field("", max_length=80)
    suffix: str = Field("", max_length=80)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    heading: str | None = None


class RetryIn(BaseModel):
    message_id: str
    session_id: str | None = None
    agent_config: AgentConfig | None = None  # None: the action of the turn retried
    answer_format: Literal["markdown", "html"] | None = None


class PermissionDecisionIn(BaseModel):
    request_id: str
    decision: str
    remember: bool | None = None


# ---------------------------------------------------------------------- routes


@router.get("/documents/{doc_id}/threads")
def list_threads(doc_id: str, ctx: AppContext = Depends(require_auth)):
    return ThreadService(ctx).list_threads(doc_id)


@router.get("/discussion-sources/{store}/{run}/{key}")
def discussion_source(store: str, run: str, key: str, request: Request, ctx: AppContext = Depends(require_auth)):
    from fastapi.responses import PlainTextResponse
    from .discussion_evidence import frozen_excerpt
    from .studio import runs, service
    from .studio.routes import _actor, _host

    host = _host(ctx, store)
    actor = _actor(request, host)
    inputs = json.loads(runs.meta_row(host, actor, run)["inputs"])
    version = inputs.get("evidence") or inputs.get("question")
    if version and re.fullmatch(r"[0-9a-f]{16}:\d+", key):
        item = host.session.read(service.input_version, actor, version)
        if item["origin"] == "message" and isinstance(item["value"], str):
            excerpt = frozen_excerpt(item["value"], key)
            if excerpt:
                return PlainTextResponse(excerpt, headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
    raise not_found("Source excerpt not found in this run", "SOURCE_NOT_FOUND")


@router.get("/threads/{thread_id}/attachments/{name}")
def get_attachment(thread_id: str, name: str, ctx: AppContext = Depends(require_auth)):
    """An image stored with a discussion (page render, area crop, picture): shown as a thumbnail in the panel."""
    from fastapi.responses import FileResponse

    pasted = _PASTED.fullmatch(name) is not None or message_inputs.is_file(name)
    if not pasted and not re.fullmatch(r"[a-z]+\.(png|jpg|gif|webp)", name):
        raise not_found("attachment not found", "ATTACHMENT_NOT_FOUND")
    with ctx.db.read() as s:
        t = s.get(Thread, thread_id)
    if t is None or (not pasted and name not in (json.loads(t.target_json).get("attachments", []) if t.target_json else [])):
        raise not_found("attachment not found", "ATTACHMENT_NOT_FOUND")
    p = attachments_dir(ctx.documents.snapshots_dir, thread_id) / name
    if not p.is_file():
        raise not_found("attachment not found", "ATTACHMENT_NOT_FOUND")
    if name.endswith(".txt"):  # a document sent with a message: shown as text, never run
        return FileResponse(p, media_type="text/plain; charset=utf-8", headers={
            "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox"})
    return FileResponse(p, headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


def _on_machine(svc: ThreadService, doc_id: str | None = None, thread_id: str | None = None):
    """Sessions created for a Local files chat about a folder on a machine: its turns run the machine's own CLI."""
    from .sessions import on_machine

    with svc.ctx.db.read() as s:
        if thread_id:
            t = s.get(Thread, thread_id)
            doc_id = t.document_id if t else None
        doc = s.get(Document, doc_id) if doc_id else None
    local = svc._local(doc) if doc is not None else None
    return on_machine(bool(local and local.get("machine")))


@router.post("/documents/{doc_id}/threads", status_code=201)
async def create_thread(doc_id: str, body: ThreadCreateIn, ctx: AppContext = Depends(require_auth_mutating)):
    svc = ThreadService(ctx)
    with _on_machine(svc, doc_id=doc_id):
        return await svc.create_thread(doc_id, body)


@router.post("/threads/{thread_id}/messages", status_code=201)
async def add_message(thread_id: str, body: MessageIn, ctx: AppContext = Depends(require_auth_mutating)):
    svc = ThreadService(ctx)
    with _on_machine(svc, thread_id=thread_id):
        return await svc.add_message(thread_id, body)


@router.post("/threads/{thread_id}/retry", status_code=201)
async def retry_message(thread_id: str, body: RetryIn, ctx: AppContext = Depends(require_auth_mutating)):
    svc = ThreadService(ctx)
    with _on_machine(svc, thread_id=thread_id):
        return await svc.retry(thread_id, body.message_id, body.session_id, body.answer_format, body.agent_config)


@router.put("/threads/{thread_id}/anchor")
def put_anchor(thread_id: str, body: AnchorUpdateIn, ctx: AppContext = Depends(require_auth_mutating)):
    return ThreadService(ctx).reanchor(thread_id, body)


@router.get("/threads/{thread_id}/anchor-history")
def get_anchor_history(thread_id: str, ctx: AppContext = Depends(require_auth)):
    return ThreadService(ctx).anchor_history(thread_id)


@router.get("/jobs/{job_id}")
def get_job(job_id: str, ctx: AppContext = Depends(require_auth)):
    assert ctx.jobs
    out = ctx.jobs.get(job_id)
    if "agent_config" not in out:  # the configuration the job ran with (its receipt)
        with ctx.db.read() as s:
            out = {**out, "agent_config": agent_actions.job_config(s.get(Job, job_id))}
    return out


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request, after: int = 0, ctx: AppContext = Depends(require_auth)):
    assert ctx.jobs
    ctx.jobs.get(job_id)  # 404 if unknown

    async def gen():
        async for ev in ctx.jobs.stream(job_id, after):
            if await request.is_disconnected():
                return
            if ev["type"] == "heartbeat":
                yield ": keepalive\n\n"
                continue
            yield f"id: {ev['seq']}\nevent: {ev['type']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    assert ctx.jobs
    return await ctx.jobs.cancel(job_id)


@router.post("/jobs/{job_id}/permission-decisions")
async def permission_decision(job_id: str, body: PermissionDecisionIn, ctx: AppContext = Depends(require_auth_mutating)):
    assert ctx.jobs
    decision = body.decision
    if body.remember and decision == "once":
        decision = "always"
    return await ctx.jobs.permission_decision(job_id, body.request_id, decision)
