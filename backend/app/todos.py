"""/todos/* — the to-do list: new things of Repo Insights and AI Radar (or your own) to follow up. Each to-do has a
status, notes, a due date and a GitHub assignee; it links back to the summary, report or digest it came from, has its
discussions with the agent, and can become a GitHub issue assigned to its assignee."""

from __future__ import annotations

import asyncio
import datetime as dt
import re
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError
from .github_hub import _check_names, _hooks, _rest, require_owner, require_owner_mutating
from .models import Todo

router = APIRouter()

DISC = "@todos"  # the "repository" the to-dos' discussions are kept under (Repo Insights' discussion documents)
RADAR = "AI Radar"
STATUSES = ("open", "doing", "done")
PRIORITIES = ("high", "normal", "low")
SOURCES = ("insights", "radar", "manual")
CLAIM_STALE = dt.timedelta(minutes=10)  # an issue being made for so long: its server stopped half-way, it may be made again
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
INSIGHTS_KEY = re.compile(r"^(r:[A-Za-z0-9-]{1,64}|f:[A-Za-z0-9_.-]{1,200})$")
RADAR_KEY = re.compile(r"^(r:[A-Za-z0-9-]{1,64}|[dw]:\d{4}-\d{2}-\d{2})$")  # a report, a daily or (earlier) weekly digest


def _login(v: str | None) -> str | None:
    v = (v or "").strip().lstrip("@")
    if not v:
        return None
    if not LOGIN.match(v):
        raise ApiError(400, "INVALID_LOGIN", f"{v[:60]!r} is not a GitHub login")
    return v


def _due(v: str | None) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        if DAY.match(v):
            return dt.date.fromisoformat(v).isoformat()
    except ValueError:
        pass
    raise ApiError(400, "INVALID_DATE", "the due date is YYYY-MM-DD")


def _iso(v: dt.datetime | None) -> str | None:
    if v is None:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)).isoformat()


def _source_path(ctx: AppContext, source: str, repo: str | None, key: str | None) -> str | None:
    """A Repo Insights summary's file (what its page opens)."""
    if source != "insights" or not repo or not (key or "").startswith("f:"):
        return None
    from .insights import store

    name = (key or "")[2:]
    return next((r["path"] for r in store.index(ctx, repo) if r["name"] == name), None)


def _source_exists(ctx: AppContext, source: str, repo: str | None, key: str | None, path: str | None) -> bool | None:
    """Whether the summary, report or digest a to-do came from is still there (None: a to-do of your own). Only looks
    at the files, without reading them."""
    kind, _, ref = (key or "").partition(":")
    try:
        if source == "insights" and repo:
            if kind == "f":
                return path is not None
            if kind == "r":
                from .insights import settings as ist

                return (ist.data_dir(ctx) / "reports" / repo / f"{ref}.json").is_file()
        if source == "radar":
            from .radar import settings as rst

            if kind in ("d", "w"):
                return (rst.data_dir(ctx) / "digests" / ("daily" if kind == "d" else "weekly") / f"{ref}.md").is_file()
            if kind == "r":
                return (rst.data_dir(ctx) / "reports" / f"{ref}.json").is_file()
    except OSError:
        return False
    return None if source == "manual" else False


def _public(ctx: AppContext, t: Todo, paths: bool = True) -> dict[str, Any]:
    out = {"id": t.id, "title": t.title, "notes": t.notes, "status": t.status, "priority": t.priority or "normal", "source": t.source,
           "repo": t.repo, "source_key": t.source_key, "source_label": t.source_label, "name_key": t.name_key, "context": t.context,
           "assignee": t.assignee, "due": t.due, "issue_url": t.issue_url, "issue_pending": bool(t.issue_claim) and not t.issue_url,
           "created_at": _iso(t.created_at), "updated_at": _iso(t.updated_at), "done_at": _iso(t.done_at)}
    if paths:
        path = _source_path(ctx, t.source, t.repo, t.source_key)
        out.update(source_path=path, source_exists=_source_exists(ctx, t.source, t.repo, t.source_key, path))
    return out


def _get(ctx: AppContext, tid: str) -> dict[str, Any]:
    with ctx.db.read() as s:
        t = s.get(Todo, tid)
        if t is None:
            raise ApiError(404, "TODO_NOT_FOUND", "no such to-do")
        return _public(ctx, t)


@router.get("/todos")
def list_todos(ctx: AppContext = Depends(require_auth)):
    """Every to-do, newest first, with how many there are of each status and who they are assigned to."""
    with ctx.db.read() as s:
        rows = s.query(Todo).order_by(Todo.created_at.desc()).all()
        out = [_public(ctx, t) for t in rows]
    counts = {k: sum(1 for t in out if t["status"] == k) for k in STATUSES}
    assignees = sorted({t["assignee"] for t in out if t["assignee"]}, key=str.lower)
    return {"todos": out, "counts": counts, "assignees": assignees}


@router.get("/todos/summary")
def todos_summary(today: str | None = Query(None, max_length=10), ctx: AppContext = Depends(require_auth)):
    """How many to-dos are not done, and how many of them are overdue (due before `today`, the browser's day): the
    activity bar's badge, without loading every to-do."""
    day = _due(today) or dt.date.today().isoformat()
    with ctx.db.read() as s:
        rows = s.query(Todo.status, Todo.due).filter(Todo.status != "done").all()
    return {"active": len(rows), "overdue": sum(1 for _, d in rows if d and d < day)}


@router.get("/todos/names")
def todo_names(repo: str = Query(..., max_length=200), ctx: AppContext = Depends(require_auth)):
    """The new things of a repository (or AI Radar) already in the list: {name key: {id, status}}, for their badges."""
    with ctx.db.read() as s:
        rows = s.query(Todo.id, Todo.name_key, Todo.status).filter(Todo.repo == repo.strip(), Todo.name_key.isnot(None)).all()
    return {"names": {k: {"id": i, "status": st} for i, k, st in rows}}


class NewItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    source: Literal["insights", "radar", "manual"] = "manual"
    repo: str | None = Field(None, max_length=200)
    source_key: str | None = Field(None, max_length=210)
    source_label: str | None = Field(None, max_length=200)
    context: str = Field("", max_length=4000)
    notes: str = Field("", max_length=20_000)


class NewTodosIn(BaseModel):
    items: list[NewItem] = Field(..., min_length=1, max_length=500)
    assignee: str | None = Field(None, max_length=100)
    due: str | None = Field(None, max_length=10)
    priority: Literal["high", "normal", "low"] = "normal"


def _check_item(it: NewItem) -> tuple[str | None, str | None]:
    """(repo, name key) of a new to-do; checks where it says it comes from."""
    from .insights import settings as ist
    from .insights.store import new_key

    if it.source == "manual":
        return None, None
    repo = (it.repo or "").strip()
    key = (it.source_key or "").strip()
    if it.source == "insights":
        if not ist.REPO.match(repo):
            raise ApiError(400, "INVALID_REPO", "use owner/name")
        if not INSIGHTS_KEY.match(key):
            raise ApiError(400, "INVALID_KEY", "r:<report id> or f:<summary file name>")
    else:
        repo = RADAR
        if not RADAR_KEY.match(key):
            raise ApiError(400, "INVALID_KEY", "d:<day> or r:<report id>")
    return repo, new_key(it.title)


@router.post("/todos", status_code=201)
def add_todos(body: NewTodosIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Adds to-dos (one, or every new thing of a summary at once). A new thing already in the list (the same name of the
    same repository, or of AI Radar) is not added twice: it is returned under `existing`."""
    assignee, due = _login(body.assignee), _due(body.due)
    checked = [(it, *_check_item(it)) for it in body.items]
    added: list[dict[str, Any]] = []
    existing: list[dict[str, Any]] = []
    with ctx.db.write() as s:
        seen: dict[tuple[str, str], Todo] = {}
        for it, repo, nk in checked:
            if repo and nk:
                hit = seen.get((repo, nk)) or s.query(Todo).filter_by(repo=repo, name_key=nk).first()
                if hit is not None:
                    existing.append(_public(ctx, hit))
                    continue
            t = Todo(id=str(uuid.uuid4()), title=" ".join(it.title.split())[:300], notes=it.notes, status="open", source=it.source, repo=repo,
                     source_key=(it.source_key or "").strip() or None if repo else None,
                     source_label=(it.source_label or "").strip()[:200] or None, name_key=nk, context=it.context.strip(),
                     assignee=assignee, due=due, priority=body.priority)
            s.add(t)
            s.flush()
            if repo and nk:
                seen[(repo, nk)] = t
            added.append(_public(ctx, t))
    return {"added": added, "existing": existing}


class PatchIn(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=300)
    notes: str | None = Field(None, max_length=20_000)
    status: Literal["open", "doing", "done"] | None = None
    priority: Literal["high", "normal", "low"] | None = None
    assignee: str | None = Field(None, max_length=100)  # "" unassigns
    due: str | None = Field(None, max_length=10)  # "" clears it
    issue_url: str | None = Field(None, max_length=500)  # "" unlinks the issue


@router.patch("/todos/{tid}")
def update_todo(tid: str, body: PatchIn, ctx: AppContext = Depends(require_auth_mutating)):
    patch = body.model_dump(exclude_unset=True)
    with ctx.db.write() as s:
        t = s.get(Todo, tid)
        if t is None:
            raise ApiError(404, "TODO_NOT_FOUND", "no such to-do")
        if patch.get("title") is not None:
            t.title = " ".join(patch["title"].split())[:300]
        if patch.get("notes") is not None:
            t.notes = patch["notes"]
        if patch.get("priority") is not None:
            t.priority = patch["priority"]
        if "assignee" in patch:
            t.assignee = _login(patch["assignee"])
        if "due" in patch:
            t.due = _due(patch["due"])
        if "issue_url" in patch:
            url = (patch["issue_url"] or "").strip()
            if url and not re.match(r"^https://github\.com/[\w.-]+/[\w.-]+/(issues|pull)/\d+$", url):
                raise ApiError(400, "INVALID_ISSUE", "a GitHub issue's address: https://github.com/<owner>/<repo>/issues/<n>")
            t.issue_url = url or None
        if patch.get("status") is not None and patch["status"] != t.status:
            t.status = patch["status"]
            t.done_at = dt.datetime.now(dt.timezone.utc) if t.status == "done" else None
        t.updated_at = dt.datetime.now(dt.timezone.utc)
    return _get(ctx, tid)


@router.delete("/todos/{tid}")
def delete_todo(tid: str, ctx: AppContext = Depends(require_auth_mutating)):
    with ctx.db.write() as s:
        t = s.get(Todo, tid)
        if t is None:
            raise ApiError(404, "TODO_NOT_FOUND", "no such to-do")
        s.delete(t)
    return {"deleted": tid}


# ---------------------------------------------------------------------- GitHub: assignees and issues

USER_QUERY = """
query TodoUsers($q: String!) {
  search(query: $q, type: USER, first: 10) { nodes { ... on User { login name } } }
}"""


@router.get("/todos/assignee-candidates")
async def assignee_candidates(q: str = Query("", max_length=40), repo: str = Query("", max_length=200),
                              auth: tuple[AppContext, str] = Depends(require_owner)):
    """GitHub users matching `q`: the people who can be assigned in `repo` when it is given (for an issue), any GitHub
    user otherwise; you first."""
    from .github_hub import ASSIGNEE_QUERY

    ctx, me = auth
    q = q.strip().lstrip("@")
    if not re.fullmatch(r"[\w.-]*", q):
        return {"candidates": []}
    graphql = _hooks(ctx)[0]
    if repo.strip():
        owner, _, name = repo.strip().partition("/")
        _check_names(owner, name)
        d = await asyncio.to_thread(graphql, ASSIGNEE_QUERY, {"owner": owner, "name": name, "q": q})
        nodes = ((d.get("repository") or {}).get("assignableUsers") or {}).get("nodes") or []
    elif q:
        d = await asyncio.to_thread(graphql, USER_QUERY, {"q": f"{q} in:login"})
        nodes = (d.get("search") or {}).get("nodes") or []
    else:
        nodes = []
    out = [{"login": u["login"], "name": u.get("name"), "me": u["login"].lower() == me.lower()} for u in nodes if u and u.get("login")]
    if me and not any(c["me"] for c in out) and (not q or q.lower() in me.lower()):
        out.insert(0, {"login": me, "name": None, "me": True})
    out.sort(key=lambda c: not c["me"])
    return {"candidates": out[:12]}


def issue_body(t: dict[str, Any]) -> str:
    """The text of the GitHub issue made from a to-do: what it is, where it was seen, the notes."""
    where = {"insights": f"Repo Insights · {t['repo']}", "radar": "AI Radar"}.get(t["source"])
    lines = []
    if t["context"]:
        lines += ["> " + x for x in t["context"].splitlines() if x.strip()] + [""]
    if t["notes"].strip():
        lines += [t["notes"].strip(), ""]
    if where:
        lines.append(f"_Seen in {where}{' · ' + t['source_label'] if t['source_label'] else ''}._")
    if t.get("priority") and t["priority"] != "normal":
        lines.append(f"_Priority: {t['priority']}._")
    if t["due"]:
        lines.append(f"_Due {t['due']}._")
    return "\n".join(lines).strip() or t["title"]


@router.get("/todos/{tid}/issue-preview")
def issue_preview(tid: str, ctx: AppContext = Depends(require_auth)):
    """What "Create issue" publishes on GitHub unless it is edited first: the title, the text and the assignee (the
    to-do's own assignee, which GitHub is only told about by the issue)."""
    t = _get(ctx, tid)
    return {"title": t["title"][:256], "body": issue_body(t), "assignee": t["assignee"]}


class IssueIn(BaseModel):
    repo: str = Field(..., max_length=200)
    title: str | None = Field(None, max_length=300)
    body: str | None = Field(None, max_length=60_000)
    assign: bool = True  # (without `assignee`) assign the issue to the to-do's assignee
    assignee: str | None = Field(None, max_length=100)  # the issue's GitHub assignee ("" nobody); the to-do's stays as it is


def _aware(v: dt.datetime | None) -> dt.datetime | None:
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def _claim(ctx: AppContext, tid: str) -> str:
    """Marks the to-do as having its issue made now (once: a second "Create issue" meanwhile, from another tab or a
    double click, gets ISSUE_PENDING instead of making a second issue)."""
    token = str(uuid.uuid4())
    now = dt.datetime.now(dt.timezone.utc)
    with ctx.db.write() as s:
        t = s.get(Todo, tid)
        if t is None:
            raise ApiError(404, "TODO_NOT_FOUND", "no such to-do")
        if t.issue_url:
            raise ApiError(409, "ISSUE_EXISTS", f"this to-do already has an issue: {t.issue_url}")
        at = _aware(t.issue_claim_at)
        if t.issue_claim and at and now - at < CLAIM_STALE:
            raise ApiError(409, "ISSUE_PENDING", "its GitHub issue is being made already")
        cond = Todo.issue_claim.is_(None) if t.issue_claim is None else Todo.issue_claim == t.issue_claim
        n = (s.query(Todo).filter(Todo.id == tid, Todo.issue_url.is_(None), cond)
             .update({Todo.issue_claim: token, Todo.issue_claim_at: now}, synchronize_session=False))
        if n != 1:
            raise ApiError(409, "ISSUE_PENDING", "its GitHub issue is being made already")
    return token


def _release(ctx: AppContext, tid: str, token: str, url: str | None = None) -> None:
    with ctx.db.write() as s:
        t = s.get(Todo, tid)
        if t is None or t.issue_claim != token:
            return
        t.issue_claim, t.issue_claim_at = None, None
        if url:
            t.issue_url = url
            t.updated_at = dt.datetime.now(dt.timezone.utc)


@router.post("/todos/{tid}/issue", status_code=201)
async def create_issue(tid: str, body: IssueIn, auth: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """Opens a GitHub issue for the to-do in `repo` (as the server's gh account), assigned to `assignee` (by default the
    to-do's assignee), and links it to the to-do. Only one is made at a time for a to-do. GitHub leaves out an assignee
    who cannot be assigned there: the issue is made, and `warning` says so."""
    ctx, _ = auth
    owner, _, name = body.repo.strip().partition("/")
    _check_names(owner, name)
    t = _get(ctx, tid)
    who = _login(body.assignee) if body.assignee is not None else (t["assignee"] if body.assign else None)
    payload: dict[str, Any] = {"title": (body.title or t["title"]).strip()[:256] or t["title"],
                               "body": body.body if body.body is not None else issue_body(t)}
    if who:
        payload["assignees"] = [who]
    token = _claim(ctx, tid)
    url = None
    try:
        r = await asyncio.to_thread(_rest(ctx), "POST", f"repos/{owner}/{name}/issues", payload)
        url = (r or {}).get("html_url") if isinstance(r, dict) else None
        if not url:
            raise ApiError(502, "GH_ERROR", "GitHub did not return the new issue")
    finally:
        _release(ctx, tid, token, url)
    got = {(a.get("login") or "").lower() for a in (r.get("assignees") or []) if isinstance(a, dict)}
    warning = None
    if who and who.lower() not in got:
        warning = (f"The issue is made, but GitHub did not assign {who}: only people with access to {owner}/{name} can be "
                   "assigned, and assigning others needs triage or write access.")
    return {"todo": _get(ctx, tid), "issue": {"url": url, "number": r.get("number")}, "warning": warning}


# ---------------------------------------------------------------------- discussions with the agent

def source_text(ctx: AppContext, t: dict[str, Any]) -> str | None:
    """The summary, report or digest the to-do came from (its whole text), or None when it is gone."""
    key = t["source_key"] or ""
    try:
        if t["source"] == "insights" and t["repo"]:
            from .insights import pipeline as ipl
            from .insights import store

            if key.startswith("f:"):
                p = _source_path(ctx, t["source"], t["repo"], key)
                return store.body(p) if p else None
            if key.startswith("r:"):
                return ipl.report(ctx, t["repo"], key[2:]).get("text")
        if t["source"] == "radar":
            from .radar import reports as rrp
            from .radar import store as rstore

            if key[:2] in ("d:", "w:"):
                d = rstore.digest(ctx, "daily" if key[0] == "d" else "weekly", key[2:])
                return d["text"] if d else None
            if key.startswith("r:"):
                r = rrp.report(ctx, key[2:])
                return (r or {}).get("text") or None
    except (ApiError, OSError, ValueError):
        return None
    return None


def material(ctx: AppContext, t: dict[str, Any]) -> tuple[str, str, str]:
    """(title, the material for the agent, the default question) of a to-do's discussion."""
    where = {"insights": f"Repo Insights · {t['repo']}", "radar": "AI Radar"}.get(t["source"], "added by hand")
    lines = [f"To-do: {t['title']}", f"Status: {t['status']}", f"Priority: {t.get('priority') or 'normal'}", f"From: {where}{' · ' + t['source_label'] if t['source_label'] else ''}",
             f"Assigned to: {('GitHub user ' + t['assignee']) if t['assignee'] else 'nobody yet'}"]
    if t["due"]:
        lines.append(f"Due: {t['due']}")
    if t["issue_url"]:
        lines.append(f"GitHub issue: {t['issue_url']}")
    if t["context"]:
        lines.append(f"Where it appeared:\n{t['context']}")
    if t["notes"].strip():
        lines.append(f"The user's notes:\n{t['notes'].strip()}")
    brief = "Material: a to-do of the user's follow-up list:\n" + "\n".join(lines)
    src = source_text(ctx, t)
    if src is None and t["source"] != "manual":
        brief += "\n\n(The summary, report or digest it came from is no longer there.)"
    if src:
        brief += f"\n\nThe {'digest or report' if t['source'] == 'radar' else 'summary or report'} it came from:\n<<<SOURCE\n{src[:200_000]}\nSOURCE>>>"
    q = (f"Help me follow up on “{t['title']}”: what it is, where it stands now (look up the issues, pull requests or pages it "
         "links, and the issue of the to-do if there is one), what should be done next and who could do it, as a short checklist.")
    return f"To-do · {t['title'][:120]}", brief, q


@router.get("/todos/discussion")
def discussion(key: str = Query(..., max_length=100), ctx: AppContext = Depends(require_auth)):
    from .insights.chat import discussion_doc

    return {"discussion": discussion_doc(ctx, DISC, key.strip())}


class DiscussIn(BaseModel):
    discussion: str = Field(..., max_length=100)  # todo:<id>
    workspace_id: str | None = Field(None, max_length=36)
    quote: str = Field("", max_length=20_000)
    question: str = Field("", max_length=8_000)
    dirs: list[str] = Field(default_factory=list, max_length=30)
    answer_format: Literal["markdown", "html"] | None = None


@router.post("/todos/discuss", status_code=201)
async def discuss(body: DiscussIn, ctx: AppContext = Depends(require_auth_mutating)):
    """One more discussion with the agent about a to-do, in the document its discussions share (shown next to it)."""
    from dataclasses import replace

    from .annotations import ThreadCreateIn, ThreadService
    from .chats import new_chat
    from .github_hub import clean_dirs
    from .insights.chat import discussion_doc, mark_discussion
    from .kv import kv_get, kv_put

    key = body.discussion.strip()
    if not key.startswith("todo:"):
        raise ApiError(400, "INVALID_KEY", "todo:<id>")
    t = _get(ctx, key[5:])
    title, brief, q = material(ctx, t)
    if ctx.workspaces is None:
        raise ApiError(409, "NO_WIKI", "no wiki folder is open")
    shared = discussion_doc(ctx, DISC, key)
    rt = ctx.workspaces.runtimes.get(shared["workspace_id"] if shared else body.workspace_id) if (shared or body.workspace_id) else ctx.workspaces.primary
    if rt is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "that wiki folder is not open")
    if shared:
        chat = shared
    else:
        chat = new_chat(rt.docs, title[:160])
        mark_discussion(ctx, DISC, key, rt.id, chat["path"])
    dirs = clean_dirs(body.dirs)
    if dirs:
        had = kv_get(ctx, f"context:chat:{rt.id}:{chat['path']}", []) or []
        kv_put(ctx, f"context:chat:{rt.id}:{chat['path']}", list(dict.fromkeys([*had, *dirs])))
    quote, asked = body.quote.strip(), body.question.strip()
    if quote:
        quoted = "\n".join("> " + line for line in quote.splitlines())
        q = f"About this part of it:\n\n{quoted}\n\n" + (asked or "Explain it and say what I should do about it.")
    elif asked:
        q = asked
    sctx = replace(ctx, documents=rt.docs, locks=rt.locks, watcher=rt.watcher, workspace_id=rt.id, workspace_root=rt.root)
    opened = rt.docs.open_document(chat["path"])
    th = await ThreadService(sctx).create_thread(chat["document_id"], ThreadCreateIn(version_sha256=opened["sha256"], question=q,
                                                                                    whole_document=True, chat_brief=brief,
                                                                                    answer_format=body.answer_format))
    return {"path": chat["path"], "document_id": chat["document_id"], "workspace_id": rt.id, "thread_id": th["thread_id"], "job_id": th["job_id"]}
