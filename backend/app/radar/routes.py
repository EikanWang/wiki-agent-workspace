"""/radar/* — AI Radar."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ..agent_prefs import AgentConfig, config_dict
from ..deps import AppContext, is_hub_owner, require_auth, require_auth_mutating
from ..errors import ApiError
from ..github_hub import require_owner, require_owner_mutating
from ..insights import agents
from ..insights import pipeline as pl
from ..insights import settings as insights_st
from . import digest as dg
from . import people as pp
from . import reports as rp
from . import settings as st
from . import store

router = APIRouter()
DISC = "@radar"  # the "repository" the radar's discussions are kept under (Repo Insights' discussion documents)


def _day(v: str | None) -> str:
    if not v or not store.DAY.match(v):
        raise ApiError(400, "INVALID_DATE", "a day as YYYY-MM-DD")
    try:
        dt.date.fromisoformat(v)
    except ValueError:
        raise ApiError(400, "INVALID_DATE", "a day as YYYY-MM-DD")
    return v


def _public(j: dict[str, Any]) -> dict[str, Any]:
    return {**{k: v for k, v in j.items() if k != "on_done"}, "agent_configs": agents.receipts(j)}


@router.get("/radar/settings")
def get_settings(ctx: AppContext = Depends(require_auth)):
    return {**st.load(ctx), "endpoint": insights_st.llm_public(ctx)}


class SettingsIn(BaseModel):
    data_dir: str | None = Field(None, max_length=4096)
    interests: str | None = Field(None, max_length=4000)
    sources: list[dict[str, Any]] | None = Field(None, max_length=200)
    schedule: dict[str, Any] | None = None
    timezone_offset: int | None = Field(None, ge=-12, le=14)
    llm: dict[str, Any] | None = None


@router.put("/radar/settings")
def put_settings(body: SettingsIn, ctx: AppContext = Depends(require_auth_mutating)):
    if body.llm is not None:
        agents.validated(ctx, "AI Radar", body.llm)  # as it will be saved: malformed, or an agent that cannot run, refused now
    return {**st.save(ctx, {k: v for k, v in body.model_dump().items() if v is not None}), "endpoint": insights_st.llm_public(ctx)}


@router.get("/radar/overview")
def overview(ctx: AppContext = Depends(require_auth)):
    """The days with items (and how many are unread), the digests, the reports, the new things read, the sources' last
    fetch, what runs."""
    from .scheduler import state

    m = store.marks(ctx)
    days = []
    for d in store.days(ctx)[:120]:
        its = store.items(ctx, d)
        days.append({"day": d, "items": len(its), "unread": sum(1 for x in its if not (m.get(x["id"]) or {}).get("read"))})
    return {"today": store.today(ctx), "days": days, "daily": store.digests(ctx, "daily")[:400], "weekly": store.digests(ctx, "weekly")[:200],
            "reports": rp.reports(ctx)[:400], "read": rp.read_new(ctx), "sources": store.source_state(ctx), "starred": sum(1 for v in m.values() if v.get("star")),
            "jobs": [_public(j) for j in pl.jobs("AI Radar")][-10:], "schedule": {**st.load(ctx)["schedule"], "held": state["held"]}}


def _with_marks(ctx: AppContext, its: list[dict[str, Any]]) -> list[dict[str, Any]]:
    m = store.marks(ctx)
    return [{**x, **{k: bool((m.get(x["id"]) or {}).get(k)) for k in ("star", "read", "hidden")}} for x in its]


@router.get("/radar/items")
def items(day: str | None = Query(None, max_length=10), ctx: AppContext = Depends(require_auth)):
    """The items first seen on a day (default: the latest day that has some)."""
    if day is None:
        have = store.days(ctx)
        day = have[0] if have else store.today(ctx)
    day = _day(day)
    return {"day": day, "items": _with_marks(ctx, store.items(ctx, day))}


@router.get("/radar/item")
def one_item(id: str = Query(..., max_length=400), ctx: AppContext = Depends(require_auth)):
    it = store.item(ctx, id)
    if it is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
    return _with_marks(ctx, [it])[0]


class MarksIn(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=5000)
    star: bool | None = None
    read: bool | None = None
    hidden: bool | None = None


@router.put("/radar/marks")
def put_marks(body: MarksIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Star / read / "not interested" items (each given as on or off)."""
    change = {k: v for k, v in (("star", body.star), ("read", body.read), ("hidden", body.hidden)) if v is not None}
    found = []
    by_day: dict[str, list[dict[str, Any]]] = {}
    known = store.seen(ctx)
    for i in dict.fromkeys(body.ids):
        d = known.get(i)
        if d and store.DAY.match(d):
            by_day.setdefault(d, [])
    for d in by_day:
        by_day[d] = store.items(ctx, d)
    ids = set(body.ids)
    for rows in by_day.values():
        found += [x for x in rows if x["id"] in ids]
    if not found:
        raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
    store.set_marks(ctx, found, change)
    return {"changed": len(found)}


class ReadIn(BaseModel):
    id: str | None = Field(None, max_length=400)
    url: str | None = Field(None, max_length=2000)
    refresh: bool = False


@router.post("/radar/read")
async def read_item(body: ReadIn, ctx: AppContext = Depends(require_auth_mutating)):
    """An item (or a link of a digest) for the app's reader: a paper's PDF, a post / card / README as Markdown — the
    document `.waw-radar/<name>` to open ({path, title, format, url}) — or, for a pull request, {pr: {repo, number}}."""
    from . import reader

    if not body.id and not body.url:
        raise ApiError(400, "INVALID_REQUEST", "an item id or a link")
    try:
        return await reader.prepare(ctx, iid=body.id, url=body.url, refresh=body.refresh)
    except ApiError:
        raise
    except Exception as e:  # noqa: BLE001 — the network: said to the user
        raise ApiError(502, "READ_FAILED", f"could not get it: {str(e)[:300]}")


@router.get("/radar/starred")
def starred(ctx: AppContext = Depends(require_auth)):
    """The reading list: the starred items, newest star first."""
    rows = [{"id": k, **v} for k, v in store.marks(ctx).items() if v.get("star")]
    rows.sort(key=lambda r: -(r.get("at") or 0))
    return {"items": rows}


@router.get("/radar/digests/{kind}/{day}")
def get_digest(kind: str, day: str, ctx: AppContext = Depends(require_auth)):
    if kind not in ("daily", "weekly"):
        raise ApiError(400, "INVALID_KIND", "daily or weekly")
    d = store.digest(ctx, kind, _day(day))
    if d is None:
        raise ApiError(404, "DIGEST_NOT_FOUND", "no such digest")
    return d


@router.get("/radar/trends")
def get_trends(weeks: int = Query(8, ge=2, le=52), until: str | None = Query(None, max_length=10), ctx: AppContext = Depends(require_auth)):
    return dg.trends(ctx, _day(until) if until else None, weeks)


class RunIn(BaseModel):
    fetch: bool = True
    sources: list[str] | None = Field(None, max_length=200)  # only these (else every enabled one)
    daily: str | None = Field(None, max_length=10)  # (after the fetch) the day's digest
    agent_config: AgentConfig | None = None  # the agent the digest is written with (empty: as the settings say)


@router.post("/radar/run", status_code=202)
async def run_now(body: RunIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Fetch now and / or write a day's digest."""
    daily = _day(body.daily) if body.daily else None
    if not (body.fetch or daily):
        raise ApiError(400, "NOTHING_TO_DO", "fetch or daily")
    if any(j["status"] == "running" and j["kind"] == "radar" for j in pl.jobs("AI Radar")):
        raise ApiError(409, "RADAR_BUSY", "AI Radar is already fetching or writing a digest")
    if daily and not body.fetch and not store.items(ctx, daily):
        dg.raise_empty(daily)
    action = agents.check(ctx, body.agent_config)
    j = pl.new_job("radar", "AI Radar", fetch=body.fetch, daily=daily, agent_action=action)

    async def go() -> dict[str, Any]:
        out: dict[str, Any] = {}
        if body.fetch:
            pl.step(j, "fetching the sources")
            out["fetch"] = await dg.fetch_all(ctx, j, body.sources)
            if body.sources is None:
                await pp.fetch_with_radar(ctx)
        if daily:
            if store.items(ctx, daily):
                out["daily"] = await dg.make_daily(ctx, daily, j)
            else:
                pl.step(j, f"nothing new on {daily}: no digest")
        return out

    pl.start(ctx, j, go())
    return _public(j)


@router.get("/radar/jobs/{jid}")
def get_job(jid: str, ctx: AppContext = Depends(require_auth)):
    j = pl.job(jid)
    if j is None or j["repo"] != "AI Radar":
        raise ApiError(404, "JOB_NOT_FOUND", "no such job (the server restarted?)")
    return _public(j)


# ---------------------------------------------------------------------- reports (a week, a month … or any dates)

@router.get("/radar/reports")
def list_reports(ctx: AppContext = Depends(require_auth)):
    return {"reports": rp.reports(ctx), "read": rp.read_new(ctx)}


class ReportIn(BaseModel):
    period: str = Field(..., max_length=10)  # week | month | quarter | year | custom
    value: str | None = Field(None, max_length=10)  # a day of the week, YYYY-MM, YYYY-Qn, YYYY (default: the current one)
    since: str | None = Field(None, max_length=10)  # (custom)
    until: str | None = Field(None, max_length=10)
    focus: str = Field("", max_length=2000)
    agent_config: AgentConfig | None = None  # the agent the report is written with (empty: as the settings say)


@router.post("/radar/reports", status_code=202)
async def new_report(body: ReportIn, ctx: AppContext = Depends(require_auth_mutating)):
    """A report of the period's technical trends, creative ideas and new things, from its daily digests."""
    if body.period == "custom":
        _day(body.since)
        _day(body.until)
    a, b, label = rp.period(ctx, body.period, body.value, body.since, body.until)
    return rp.new(ctx, body.period, a, b, label, body.focus, agent_action=agents.check(ctx, body.agent_config))


@router.get("/radar/reports/{rid}")
def get_report(rid: str, ctx: AppContext = Depends(require_auth)):
    r = rp.report(ctx, rid)
    if r is None:
        raise ApiError(404, "REPORT_NOT_FOUND", "no such report")
    return r


@router.delete("/radar/reports/{rid}")
def delete_report(rid: str, ctx: AppContext = Depends(require_auth_mutating)):
    r = rp.report(ctx, rid)
    if r is None:
        raise ApiError(404, "REPORT_NOT_FOUND", "no such report")
    if r.get("status") == "running":
        raise ApiError(409, "REPORT_RUNNING", "the report is still being written")
    rp.delete(ctx, rid)
    return {"deleted": rid}


class ReadNewIn(BaseModel):
    key: str = Field(..., max_length=100)  # d:<day> (a daily digest) | w:<Monday> (an earlier weekly digest) | r:<report id>
    names: list[str] = Field(..., min_length=1, max_length=500)
    read: bool = True


@router.put("/radar/read-new")
def read_new(body: ReadNewIn, ctx: AppContext = Depends(require_auth_mutating)):
    """Marks new things of a digest or a report read (or unread again)."""
    kind, _, ref = body.key.partition(":")
    if not ((kind in ("d", "w") and store.digest(ctx, "daily" if kind == "d" else "weekly", _day(ref))) or (kind == "r" and rp.report(ctx, ref))):
        raise ApiError(404, "NOT_FOUND", "no such digest or report")
    return {"key": body.key, "read": rp.mark_read(ctx, body.key, [n[:200] for n in body.names], body.read)}


# ---------------------------------------------------------------------- discussions (next to a digest / an item)

def _private_key(ctx: AppContext, request: Request, key: str) -> bool:
    """Whether the discussion is about a monitored person's item (then only the owner may see or start it)."""
    if not key.startswith((pp.DISC_PREFIX, pp.SUMMARY_PREFIX)):
        return False
    if not is_hub_owner(ctx, request):
        raise ApiError(403, "NOT_GITHUB_OWNER", "only the server's owner signed in with GitHub can see this")
    return True


@router.get("/radar/discussion")
def discussion(request: Request, key: str = Query(..., max_length=600), ctx: AppContext = Depends(require_auth)):
    from ..insights.chat import discussion_lookup

    _private_key(ctx, request, key.strip())
    return discussion_lookup(ctx, DISC, key.strip())


class DiscussIn(BaseModel):
    discussion: str = Field(..., max_length=600)  # digest:daily:<day> | report:<id> | item:<id> (digest:weekly:<monday>: earlier)
    workspace_id: str | None = Field(None, max_length=36)
    quote: str = Field("", max_length=20_000)
    question: str = Field("", max_length=8_000)
    dirs: list[str] = Field(default_factory=list, max_length=30)
    answer_format: Literal["markdown", "html"] | None = None  # the form of the answers (annotations.ThreadCreateIn)
    days: int = Field(30, ge=1, le=365)  # person-summary:<id>: the days summarized
    agent_config: AgentConfig | None = None  # the agent for this discussion (empty: the Wiki chat preferences)
    # the question's inputs in their order (annotations.ThreadCreateIn.items: Designer's wire shape)
    items: Any = None


def _material(ctx: AppContext, key: str, days: int = 30) -> tuple[str, str, str]:
    """(title, the material for the agent, the default question) of a discussion key."""
    if key.startswith(pp.SUMMARY_PREFIX):
        return pp.summary_material(ctx, key[len(pp.SUMMARY_PREFIX):], days)
    if key.startswith("digest:"):
        _, kind, day = (key.split(":", 2) + ["", ""])[:3]
        d = store.digest(ctx, kind, _day(day)) if kind in ("daily", "weekly") else None
        if d is None:
            raise ApiError(404, "DIGEST_NOT_FOUND", "no such digest")
        label = day if kind == "daily" else f"week of {day}"
        return (f"AI Radar · {label}", f"Material: the AI Radar digest of {label}:\n<<<DIGEST\n{d['text'][:300_000]}\nDIGEST>>>",
                f"Here is the AI Radar digest of {label}. Which three things should I look at first, and why?")
    if key.startswith("report:"):
        r = rp.report(ctx, key[7:])
        if r is None or r.get("status") != "done":
            raise ApiError(404, "REPORT_NOT_FOUND", "no such report")
        return (f"AI Radar · {r['label']}", f"Material: the AI Radar report of {r['label']} ({r['since']} – {r['until']}):\n<<<REPORT\n"
                f"{r['text'][:300_000]}\nREPORT>>>",
                f"Here is the AI Radar report of {r['label']}. Which of its trends and ideas matter most for my interests, and what should I read first?")
    if key.startswith("item:"):
        it = store.item(ctx, key[5:])
        if it is None:
            raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
        lines = [f"Title: {it['title']}", f"Link: {it['url']}", f"Kind: {it['kind']} (from {it.get('source')})"]
        if it.get("authors"):
            lines.append("Authors: " + ", ".join(it["authors"]))
        if it.get("published"):
            lines.append(f"Published: {it['published']}")
        for k, v in (it.get("extra") or {}).items():
            if v:
                lines.append(f"{k}: {v}")
        if it.get("summary"):
            lines.append(f"Summary: {it['summary']}")
        read = ""
        if it["id"].startswith(("arxiv:", "hf-paper:")):
            aid = it["id"].split(":", 1)[1]
            read = f" (the full paper: https://arxiv.org/html/{aid} or https://arxiv.org/pdf/{aid})"
        q = (f"Explain this {it['kind']}: what it is, what is new in it (the method or the change), the results, the limits, and why "
             f"it matters for my interests. Read the full text at its link{read} first.")
        return f"AI Radar · {it['title'][:80]}", "Material: an AI Radar item:\n" + "\n".join(lines), q
    if key.startswith(pp.DISC_PREFIX):
        it = pp.item(ctx, key[len(pp.DISC_PREFIX):])
        if it is None:
            raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
        who = (it.get("authors") or ["someone"])[0]
        lines = [f"Person: {who}", f"Where: {', '.join(it.get('tags') or [])}", f"Title: {it['title']}", f"Link: {it['url']}"]
        if it.get("published"):
            lines.append(f"Published: {it['published']}")
        if it.get("summary"):
            lines.append(f"Summary: {it['summary']}")
        q = (f"What is this post / activity of {who} about, and why might it matter to me? Read it at its link first (it may need a login: "
             "then say so and work from the summary).")
        return f"AI Radar · {who}: {it['title'][:80]}", "Material: an item of a person the user follows privately in AI Radar:\n" + "\n".join(lines), q
    raise ApiError(400, "INVALID_KEY", "digest:daily:<day>, report:<id>, item:<id>, person-item:<id> or person-summary:<id>")


@router.post("/radar/discuss", status_code=201)
async def discuss(body: DiscussIn, request: Request, ctx: AppContext = Depends(require_auth_mutating)):
    """One more discussion with the agent about a digest or an item (a selected part of it, or all of it), in the
    document its discussions share (shown next to it)."""
    from dataclasses import replace

    from .. import message_inputs
    from ..annotations import ThreadCreateIn, ThreadService
    from ..chats import new_chat
    from ..github_hub import clean_dirs
    from ..insights.chat import discussion_doc, mark_discussion
    from ..kv import kv_get, kv_put

    message_inputs.parse(body.items)  # (checked before a chat is made for it; ThreadCreateIn keeps them)
    key = body.discussion.strip()
    private = _private_key(ctx, request, key)
    if private and config_dict(body.agent_config).get("system_id"):  # (refused before its chat is made)
        raise ApiError(400, "AGENT_SYSTEM_NOT_HERE", pp.SINGLE_AGENT)
    title, brief, q = _material(ctx, key, body.days)
    if ctx.workspaces is None:
        raise ApiError(409, "NO_WIKI", "no wiki folder is open")
    shared = discussion_doc(ctx, DISC, key)
    rt = ctx.workspaces.runtimes.get(shared["workspace_id"] if shared else body.workspace_id) if (shared or body.workspace_id) else ctx.workspaces.primary
    if rt is None:
        raise ApiError(404, "WORKSPACE_NOT_FOUND", "that wiki folder is not open")
    if shared:
        chat = shared
    elif private:  # only its owner can read it (chats.can_read_chat); its path does not name the person
        from ..chats import chat_snapshot_path

        chat = new_chat(rt.docs, "AI Radar · private")
        pp.mark_private_chat(ctx, rt.id, chat["path"])
        snap = chat_snapshot_path(rt.docs.snapshots_dir, rt.id, chat["path"])
        if snap is not None:
            what = "the activity" if key.startswith(pp.SUMMARY_PREFIX) else "a post"
            snap.write_text(f"# {title[:160]}\n\nA private discussion of {what} of someone you follow in AI Radar.\n", encoding="utf-8")
        mark_discussion(ctx, DISC, key, rt.id, chat["path"])
    else:
        chat = new_chat(rt.docs, title[:160])
        mark_discussion(ctx, DISC, key, rt.id, chat["path"])
    dirs = clean_dirs(body.dirs)
    if dirs:
        had = kv_get(ctx, f"context:chat:{rt.id}:{chat['path']}", []) or []
        kv_put(ctx, f"context:chat:{rt.id}:{chat['path']}", list(dict.fromkeys([*had, *dirs])))
    quote, asked = body.quote.strip(), body.question.strip()
    # (a default question only for a message of no inputs: inputs sent alone go without a made-up text)
    inputs = bool(body.items)
    if quote:
        quoted = "\n".join("> " + line for line in quote.splitlines())
        q = f"About this part of it:\n\n{quoted}" + (
            f"\n\n{asked}" if asked else "" if inputs else "\n\nExplain it: what it is about, why it matters, and what I should look at, with the links.")
    elif asked or inputs:
        q = asked
    sctx = replace(ctx, documents=rt.docs, locks=rt.locks, watcher=rt.watcher, workspace_id=rt.id, workspace_root=rt.root)
    opened = rt.docs.open_document(chat["path"])
    t = await ThreadService(sctx).create_thread(chat["document_id"], ThreadCreateIn(version_sha256=opened["sha256"], question=q,
                                                                                   whole_document=True, chat_brief=brief,
                                                                                   answer_format=body.answer_format, items=body.items,
                                                                                   agent_config=config_dict(body.agent_config) or None))
    return {"path": chat["path"], "document_id": chat["document_id"], "workspace_id": rt.id, "thread_id": t["thread_id"], "job_id": t["job_id"]}


# ---------------------------------------------------------------------- radar chats (an agent on the radar's data)

@router.get("/radar/chats")
def chats(ctx: AppContext = Depends(require_auth)):
    from ..chats import chat_snapshot_path, chat_title
    from ..models import Document, Message, Thread
    from .chat import listed

    out: list[dict[str, Any]] = []
    snaps = ctx.workspaces.primary.docs.snapshots_dir if ctx.workspaces else (ctx.documents.snapshots_dir if ctx.documents else None)
    with ctx.db.read() as s:
        for x in listed(ctx):
            d = s.query(Document).filter_by(workspace_id=x["workspace_id"], path=x["path"]).one_or_none()
            p = chat_snapshot_path(snaps, x["workspace_id"], x["path"]) if snaps else None
            if d is None or d.hidden or p is None or not p.is_file():
                continue
            threads = s.query(Thread).filter_by(document_id=d.id).all()
            n = s.query(Message).filter(Message.thread_id.in_([t.id for t in threads])).count() if threads else 0
            times = [t.updated_at for t in threads if t.updated_at] + ([d.created_at] if d.created_at else [])
            last = max(times) if times else None
            out.append({"path": d.path, "document_id": d.id, "workspace_id": x["workspace_id"], "title": chat_title(p.read_text(encoding="utf-8")),
                        "messages": n, "updated_at": (last if last.tzinfo else last.replace(tzinfo=dt.timezone.utc)).isoformat() if last else None})
    out.sort(key=lambda c: c["updated_at"] or "", reverse=True)
    return {"chats": out}


class ChatIn(BaseModel):
    title: str = Field("", max_length=200)


@router.post("/radar/chats", status_code=201)
def new_radar_chat(body: ChatIn, ctx: AppContext = Depends(require_auth_mutating)):
    from ..chats import new_chat
    from .chat import mark

    if ctx.workspaces is None:
        raise ApiError(409, "NO_WIKI", "no wiki folder is open")
    rt = ctx.workspaces.primary
    chat = new_chat(rt.docs, body.title.strip() or "AI Radar · chat")
    mark(ctx, rt.id, chat["path"])
    return {**chat, "workspace_id": rt.id}


# ---------------------------------------------------------------------- people (the owner's only)

@router.get("/radar/people")
def list_people(owner: tuple[AppContext, str] = Depends(require_owner)):
    """The people followed, with their profiles' last fetch and how many items are unread."""
    return pp.overview(owner[0])


class PersonIn(BaseModel):
    name: str = Field(..., max_length=200)
    note: str = Field("", max_length=1000)
    enabled: bool = True
    include_in_digest: bool = False
    profiles: list[dict[str, Any]] = Field(default_factory=list, max_length=pp.MAX_PROFILES)


@router.post("/radar/people", status_code=201)
def add_person(body: PersonIn, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return pp.add(owner[0], body.model_dump())


@router.put("/radar/people/{pid}")
def update_person(pid: str, body: PersonIn, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    return pp.update(owner[0], pid, body.model_dump())


@router.delete("/radar/people/{pid}")
def delete_person(pid: str, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    pp.remove(owner[0], pid)
    return {"deleted": pid}


@router.get("/radar/people/{pid}/items")
def person_items(pid: str, owner: tuple[AppContext, str] = Depends(require_owner)):
    """A person's timeline, newest first."""
    ctx = owner[0]
    pp.get(ctx, pid)
    return {"items": pp.with_marks(ctx, pp.items(ctx, pid))}


class DiscoverIn(BaseModel):
    login: str = Field(..., max_length=500)  # a GitHub login (or its address), or the address of their site or a profile


@router.post("/radar/people/discover")
async def discover_person(body: DiscoverIn, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    """A person's name and bio and the profiles they published themselves, from their GitHub login or their site, with a
    feed where the site has one."""
    return await pp.discover(owner[0], body.login)


class PeopleMarksIn(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=5000)
    star: bool | None = None
    read: bool | None = None


@router.put("/radar/people/{pid}/marks")
def person_marks(pid: str, body: PeopleMarksIn, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx = owner[0]
    pp.get(ctx, pid)
    change = {k: v for k, v in (("star", body.star), ("read", body.read)) if v is not None}
    n = pp.set_marks(ctx, pid, body.ids, change)
    if not n:
        raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
    return {"changed": n}


class PeopleFetchIn(BaseModel):
    id: str | None = Field(None, max_length=60)  # one person (else every enabled one)


@router.post("/radar/people/fetch", status_code=202)
async def fetch_people(body: PeopleFetchIn, owner: tuple[AppContext, str] = Depends(require_owner_mutating)):
    ctx = owner[0]
    if body.id:
        pp.get(ctx, body.id)
    if not await pp.fetch_in_background(ctx, body.id):
        raise ApiError(409, "PEOPLE_BUSY", "the people are being fetched already")
    return {"running": True}
