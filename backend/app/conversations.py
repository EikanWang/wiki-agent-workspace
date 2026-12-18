"""Recent agent conversations: every discussion and chat of the window, from all its parts (Wiki pages, Chats, Local
files, Machines, Reviews, PR Development, Repo Insights, AI Radar), newest activity first — to switch between them.

A conversation is a discussion thread (side questions of a chat included, marked with the chat they belong to). Only
the conversations the app holds are listed: the sessions an agent starts by itself (subagents, tasks) are not threads
and never show. Agent reviews of pull requests the user did not follow up on are left out unless asked for (`reviews`).

Each item says what it is about at a glance: its part of the app and its context (the wiki folder and page, the local
folder / file and the machine, the pull request, the development workspace, the repository), its topic (the chat's
title, else the first question) and the user's own marks (kv `conversation_labels`: {thread id: {label, pinned,
archived}}): pinned ones are listed first, archived ones only on request (`archived`).

A conversation can be renamed (a chat's own title when it is the chat's conversation, else a name kept in the
marks), archived (left out of the list, nothing else changes) or deleted (the discussion, its messages and its side
questions; a chat left without a conversation is archived from Chats).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from .db import iso
from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request, not_found
from .kv import kv_get, kv_put

router = APIRouter()

LABELS_KEY = "conversation_labels"
ACTIVE = ("queued", "running", "waiting_provider_permission")


def _aware(d: datetime | None) -> datetime | None:
    return None if d is None else (d if d.tzinfo else d.replace(tzinfo=timezone.utc))


def _first_line(text: str, n: int = 160) -> str:
    for line in (text or "").splitlines():
        s = re.sub(r"^[#>\-*\s]+", "", line).strip()
        if s:
            return s[:n]
    return ""


def _preview(text: str, n: int = 200) -> str:
    t = re.sub(r"```waw-html[\s\S]*?(```|$)", " ", text or "")
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[`*_#>|]+", "", t)
    return re.sub(r"\s+", " ", t).strip()[:n]


def labels(ctx: AppContext) -> dict[str, dict[str, Any]]:
    v = kv_get(ctx, LABELS_KEY, {})
    return {k: x for k, x in v.items() if isinstance(x, dict)} if isinstance(v, dict) else {}


def _workspaces(ctx: AppContext) -> dict[str, dict[str, Any]]:
    """id → {name, snapshots}: the folders of the window."""
    if ctx.workspaces is not None:
        names = {w["id"]: w["name"] for w in ctx.workspaces.brief()}
        return {wid: {"name": names.get(wid, wid), "snapshots": rt.docs.snapshots_dir}
                for wid, rt in ctx.workspaces.runtimes.items()}
    assert ctx.documents is not None
    return {ctx.documents.workspace_id: {"name": ctx.documents.root.name, "snapshots": ctx.documents.snapshots_dir}}


def _stub_title(snapshots: Path, workspace_id: str, norm: str) -> str | None:
    from .chats import chat_snapshot_path, chat_title

    p = chat_snapshot_path(snapshots, workspace_id, norm)
    try:
        return chat_title(p.read_text(encoding="utf-8")) if p is not None and p.is_file() else None
    except OSError:
        return None


def _disc_docs(ctx: AppContext) -> dict[tuple[str, str], tuple[str, str]]:
    """(workspace id, chat path) → (repository, material) of the Repo Insights / AI Radar discussion documents."""
    from .models import KvSetting

    out: dict[tuple[str, str], tuple[str, str]] = {}
    with ctx.db.read() as s:
        for r in s.query(KvSetting).filter(KvSetting.key.like("insights_disc:%")).all():
            repo, _, key = r.key[len("insights_disc:"):].partition(":")
            try:
                v = json.loads(r.value)
            except ValueError:
                continue
            if isinstance(v, dict) and v.get("workspace_id") and v.get("path"):
                out[(v["workspace_id"], v["path"])] = (repo, key)
    return out


def _about(ctx: AppContext, wid: str, wss: dict[str, dict[str, Any]], doc: Any, owner: bool,
           disc: dict[tuple[str, str], tuple[str, str]], devs: dict[str, Any]) -> dict[str, Any] | None:
    """What the conversations of `doc` are about: {area, title?, context}; None: not listed (not readable here)."""
    from .chats import can_read_chat, chat_about, chat_scope, is_chat_path
    from .documents import is_pr_path
    from .insights.chat import trend_of
    from .local_chat import local_of
    from .radar.chat import radar_of

    ws = wss[wid]
    path = doc.path
    base = {"workspace_id": wid, "workspace_name": ws["name"], "document_id": doc.id, "path": path}
    if is_pr_path(path):
        if not owner:
            return None
        parts = path.split("/")
        if len(parts) != 4:
            return None
        repo, number = f"{parts[1]}/{parts[2]}", int(re.sub(r"\D", "", parts[3]) or 0)
        title = None
        p = ws["snapshots"] / "github" / parts[1] / parts[2] / parts[3]
        try:
            if p.is_file():
                with p.open(encoding="utf-8") as f:
                    title = _first_line(f.readline()).split(": ", 1)[-1] or None
        except OSError:
            pass
        issue = parts[3].startswith("issue-")  # (Reviews → Issues: an issue's analysis; opened in the same tab)
        return {"area": "pr", **base, "context": {"repo": repo, "number": number, "pr_title": title, **({"issue": True} if issue else {})}}
    if path.startswith(".waw-dev/"):
        row = devs.get(doc.id)
        if row is None:
            return None
        return {"area": "dev", **base, "context": {"dev_id": row.id, "name": row.name, "branch": row.branch, "host": row.host,
                                                    "repo": row.github_repo, "number": row.pr_number, "archived": row.status == "archived"}}
    if path.startswith(".waw-radar/"):
        return {"area": "radar", **base, "context": {"item": path[len(".waw-radar/"):]}}
    if not is_chat_path(path):
        return {"area": "wiki", **base, "context": {"page": path}}
    if not can_read_chat(ctx, wid, path):
        return None
    title = _stub_title(ws["snapshots"], wid, path)
    if title is None:
        return None
    local = local_of(ctx, wid, path)
    if local is not None:
        wiki = local.get("wiki")
        if local.get("drive"):
            return {"area": "machine", **base, "title": title, "context": {"machine": local["drive"], "mode": local.get("mode")}}
        target = local["path"]
        machine = local.get("machine")
        if machine and target.startswith(f"{machine}:"):
            target = target.split(":", 1)[1]
        return {"area": "local", **base, "title": title, "context": {"target": local["path"], "path": target, "kind": local.get("kind"),
                                                                       "machine": machine, "wiki": wiki,
                                                                       "wiki_name": wss.get(wiki, {}).get("name") if wiki else None}}
    repo = trend_of(ctx, wid, path)
    if repo:
        return {"area": "insights", **base, "title": title, "context": {"repo": repo, "chat": True}}
    if radar_of(ctx, wid, path):
        return {"area": "radar", **base, "title": title, "context": {"chat": True}}
    d = disc.get((wid, path))
    if d is not None:
        if d[0] == "@radar":
            return {"area": "radar", **base, "title": title, "context": {"material": d[1]}}
        if d[0] == "@todos":
            return {"area": "todos", **base, "title": title, "context": {"todo": d[1].removeprefix("todo:")}}
        return {"area": "insights", **base, "title": title, "context": {"repo": d[0], "material": d[1]}}
    return {"area": "chat", **base, "title": title, "context": {"about": chat_about(ctx, wid, path), "scope": chat_scope(ctx, wid, path)}}


def _review_threads(ctx: AppContext) -> set[str]:
    """The threads of the agent reviews of pull requests (started by the Agent review button, a batch or automatically)."""
    from .models import KvSetting

    out: set[str] = set()
    with ctx.db.read() as s:
        for r in s.query(KvSetting).filter(KvSetting.key.like("agent_review:%")).all():
            try:
                runs = json.loads(r.value)
            except ValueError:
                continue
            out.update(x["thread_id"] for x in runs if isinstance(runs, list) and isinstance(x, dict) and x.get("thread_id"))
    return out


def recent(ctx: AppContext, *, owner: bool, limit: int = 200, reviews: bool = False,
           exclude: frozenset[str] = frozenset(), archived: bool = False) -> list[dict[str, Any]]:
    from sqlalchemy import func

    from .models import AgentSession, DevWorkspace, Document, Job, Message, Thread

    wss = _workspaces(ctx)
    marks = labels(ctx)
    review_ids = set() if reviews else _review_threads(ctx)
    disc = _disc_docs(ctx)
    with ctx.db.read() as s:
        docs = {d.id: d for d in s.query(Document).filter(Document.workspace_id.in_(list(wss)), Document.hidden.is_(False)).all()}
        devs = {r.document_id: r for r in s.query(DevWorkspace).filter(DevWorkspace.document_id.isnot(None)).all()}
        stats = {tid: (last, n) for tid, last, n in s.query(Message.thread_id, func.max(Message.created_at), func.count(Message.id))
                 .group_by(Message.thread_id).all()}
        threads = [t for t in s.query(Thread).filter(Thread.document_id.in_(list(docs))).all() if t.id in stats] if docs else []

        def last_of(t: Thread) -> datetime:
            return max(x for x in (_aware(stats[t.id][0]), _aware(t.updated_at)) if x is not None)

        threads.sort(key=lambda t: (bool(marks.get(t.id, {}).get("pinned")), last_of(t)), reverse=True)
        about_of: dict[str, dict[str, Any] | None] = {}
        page: list[tuple[Thread, dict[str, Any], dict[str, Any]]] = []
        for t in threads:
            if t.document_id not in about_of:
                about_of[t.document_id] = _about(ctx, docs[t.document_id].workspace_id, wss, docs[t.document_id], owner, disc, devs)
            about = about_of[t.document_id]
            if about is None or about.get("area") in exclude:
                continue
            if bool(marks.get(t.id, {}).get("archived")) != archived:
                continue
            if t.id in review_ids and stats[t.id][1] <= 2:  # an agent review nobody followed up on
                continue
            try:
                target = json.loads(t.target_json) if t.target_json else {}
            except ValueError:
                target = {}
            page.append((t, about, target if isinstance(target, dict) else {}))
            if len(page) >= limit:
                break
        ids = [t.id for t, _, _ in page]
        parents = {tg.get("of") for _, _, tg in page if tg.get("kind") == "side" and tg.get("of")}
        want = list(set(ids) | parents)
        msgs: dict[str, list[Any]] = {}
        if want:
            for m in (s.query(Message.thread_id, Message.role, Message.status, Message.created_at, func.substr(Message.content, 1, 1200))
                      .filter(Message.thread_id.in_(want)).order_by(Message.created_at).all()):
                msgs.setdefault(m[0], []).append(m)
        jobs: dict[str, Any] = {}
        if ids:
            for j in s.query(Job).filter(Job.thread_id.in_(ids), Job.status.in_(ACTIVE)).all():
                jobs[j.thread_id] = j
        sess_ids = {t.last_session_id for t, _, _ in page if t.last_session_id}
        sessions = {x.id: x for x in s.query(AgentSession).filter(AgentSession.id.in_(list(sess_ids))).all()} if sess_ids else {}

        def first_question(tid: str) -> str:
            return next((_first_line(m[4], 200) for m in msgs.get(tid, []) if m[1] == "user"), "")

        out: list[dict[str, Any]] = []
        for t, about, target in page:
            ms = msgs.get(t.id, [])
            last_agent = next((m for m in reversed(ms) if m[1] == "agent" and m[4]), None)
            job = jobs.get(t.id)
            sess = sessions.get(t.last_session_id) if t.last_session_id else None
            side = target.get("kind") == "side"
            mark = marks.get(t.id, {})
            out.append({
                "thread_id": t.id,
                **{k: v for k, v in about.items() if k != "title"},
                "chat_title": about.get("title"),
                "question": first_question(t.id),
                "quote": None if side else ((t.cur_quote or "")[:200] or None),
                "heading": t.cur_heading,
                "file": target.get("file") if target.get("kind") == "code" else None,
                "side": side,
                "side_of": target.get("of") if side else None,
                "side_of_question": first_question(target["of"]) if side and target.get("of") else None,
                "side_quote": ((t.cur_quote or "")[:200] or None) if side else None,
                "agent_review": t.id in review_ids or None,
                "last_activity": iso(last_of(t)),
                "created_at": iso(t.created_at),
                "messages": stats[t.id][1],
                "last_answer": _preview(last_agent[4]) if last_agent else None,
                "state": ("needs_you" if job is not None and (job.status == "waiting_provider_permission" or job.pending_permission_json)
                          else "running" if job is not None
                          else (ms[-1][2] if ms and ms[-1][2] in ("failed", "cancelled", "interrupted") else "idle")),
                "job_id": job.id if job is not None else None,
                "agent": ({"provider": sess.provider, "model": sess.model, "variant": sess.variant, "name": sess.display_name}
                          if sess is not None else None),
                "label": mark.get("label") or None,
                "pinned": bool(mark.get("pinned")),
                "archived": bool(mark.get("archived")),
            })
    return out


@router.get("/conversations")
def list_conversations(request: Request, limit: int = Query(200, ge=1, le=1000), reviews: bool = Query(False),
                       exclude: str = Query("", description="comma-separated areas to leave out (e.g. pr,dev)"),
                       archived: bool = Query(False, description="the archived conversations instead"),
                       ctx: AppContext = Depends(require_auth)):
    """The window's agent conversations (discussions, chats and their side questions), newest activity first."""
    from .deps import is_hub_owner

    skip = frozenset(a.strip() for a in exclude.split(",") if a.strip())
    return {"items": recent(ctx, owner=is_hub_owner(ctx, request), limit=limit, reviews=reviews, exclude=skip, archived=archived)}


class LabelIn(BaseModel):
    label: str | None = Field(None, max_length=120)
    pinned: bool | None = None
    archived: bool | None = None
    # rename: the chat's own title when this is the chat's conversation, else the label
    name: str | None = Field(None, max_length=200)


def _visible(ctx: AppContext, request: Request, thread_id: str) -> tuple[Any, Any, dict[str, Any]]:
    """The thread, its document and what it is about, if the user may see it in the list (else 404)."""
    from .deps import is_hub_owner
    from .models import DevWorkspace, Document, Thread

    wss = _workspaces(ctx)
    with ctx.db.read() as s:
        t = s.get(Thread, thread_id)
        doc = s.get(Document, t.document_id) if t is not None else None
        devs = {r.document_id: r for r in s.query(DevWorkspace).filter(DevWorkspace.document_id == doc.id).all()} if doc else {}
        if doc is not None:
            s.expunge(doc)
            s.expunge(t)
    about = _about(ctx, doc.workspace_id, wss, doc, is_hub_owner(ctx, request), _disc_docs(ctx), devs) \
        if doc is not None and doc.workspace_id in wss else None
    if about is None:
        raise not_found("conversation not found", "THREAD_NOT_FOUND")
    return t, doc, {**about, "snapshots": wss[doc.workspace_id]["snapshots"]}


def _is_side(t: Any) -> tuple[bool, str | None]:
    try:
        tg = json.loads(t.target_json) if t.target_json else {}
    except ValueError:
        tg = {}
    return (True, tg.get("of")) if isinstance(tg, dict) and tg.get("kind") == "side" else (False, None)


def _chat_own(ctx: AppContext, t: Any, doc: Any) -> bool:
    """Whether `t` is its chat's conversation (the one non-side thread of a chat document): its name is the chat's title."""
    from .chats import is_chat_path
    from .models import Thread

    if not is_chat_path(doc.path) or _is_side(t)[0]:
        return False
    with ctx.db.read() as s:
        others = [x for x in s.query(Thread).filter(Thread.document_id == doc.id, Thread.id != t.id).all() if not _is_side(x)[0]]
    return not others


@router.patch("/conversations/{thread_id}")
def label_conversation(thread_id: str, body: LabelIn, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    """Rename a conversation, name it (shown first in the list), pin it to the top and / or archive it (out of the list)."""
    from .chats import chat_snapshot_path

    t, doc, about = _visible(ctx, request, thread_id)
    marks = labels(ctx)
    mark = dict(marks.get(thread_id, {}))
    title = None
    if body.name is not None:
        name = " ".join(body.name.split())
        if _chat_own(ctx, t, doc):
            if not name:
                raise bad_request("a chat needs a title", "INVALID_TITLE")
            p = chat_snapshot_path(about["snapshots"], doc.workspace_id, doc.path)
            if p is None or not p.is_file():
                raise not_found("chat not found", "FILE_NOT_FOUND")
            rest = p.read_text(encoding="utf-8").split("\n", 1)
            p.write_text(f"# {name}\n" + (rest[1] if len(rest) > 1 else ""), encoding="utf-8")
            title = name
            mark["label"] = ""
        else:
            mark["label"] = name[:120]
    if body.label is not None:
        mark["label"] = body.label.strip()
    if body.pinned is not None:
        mark["pinned"] = body.pinned
    if body.archived is not None:
        mark["archived"] = body.archived
        if body.archived:
            mark["pinned"] = False
    mark = {k: v for k, v in mark.items() if v}
    if mark:
        marks[thread_id] = mark
    else:
        marks.pop(thread_id, None)
    kv_put(ctx, LABELS_KEY, marks)
    return {"thread_id": thread_id, "label": mark.get("label") or None, "pinned": bool(mark.get("pinned")),
            "archived": bool(mark.get("archived")), "chat_title": title}


@router.delete("/conversations/{thread_id}")
def delete_conversation(thread_id: str, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    """Delete a conversation for good: the discussion, its messages and its side questions. The agent's own session
    (CLI history) and the work it did are not touched; a chat left without a conversation leaves Chats (archived)."""
    from .chats import is_chat_path
    from .models import AnchorHistory, Document, Job, Message, MessageRendering, ReviewComment, Thread

    t, doc, about = _visible(ctx, request, thread_id)
    with ctx.db.write() as s:
        threads = s.query(Thread).filter(Thread.document_id == doc.id).all()
        sides = [x.id for x in threads if _is_side(x) == (True, thread_id)]
        ids = [thread_id, *sides]
        if s.query(Job).filter(Job.thread_id.in_(ids), Job.status.in_(ACTIVE)).count():
            raise ApiError(409, "CONVERSATION_BUSY", "The agent is still working in this conversation: stop it first")
        msg_ids = [m for (m,) in s.query(Message.id).filter(Message.thread_id.in_(ids)).all()]
        if msg_ids:
            s.query(MessageRendering).filter(MessageRendering.message_id.in_(msg_ids)).delete(synchronize_session=False)
        s.query(Message).filter(Message.thread_id.in_(ids)).delete(synchronize_session=False)
        s.query(AnchorHistory).filter(AnchorHistory.thread_id.in_(ids)).delete(synchronize_session=False)
        s.query(Job).filter(Job.thread_id.in_(ids)).update({Job.thread_id: None}, synchronize_session=False)
        s.query(ReviewComment).filter(ReviewComment.thread_id.in_(ids)).update({ReviewComment.thread_id: None}, synchronize_session=False)
        s.query(Thread).filter(Thread.id.in_(ids)).delete(synchronize_session=False)
        from .message_inputs import forget

        forget(s, ids)  # (what their messages were sent with)
        left = len(threads) - len(ids)
        chat_archived = is_chat_path(doc.path) and left == 0
        if chat_archived:
            d = s.get(Document, doc.id)
            if d is not None:
                d.hidden = True
    import shutil

    from .annotations import attachments_dir

    for x in ids:  # their messages' inputs and pasted pictures, the images they were about (once they are gone)
        shutil.rmtree(attachments_dir(Path(about["snapshots"]), x), ignore_errors=True)
    marks = labels(ctx)
    if any(marks.pop(x, None) is not None for x in ids):
        kv_put(ctx, LABELS_KEY, marks)
    return {"deleted": ids, "chat_archived": chat_archived}
