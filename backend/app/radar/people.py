"""AI Radar · People: the people the owner follows — their public GitHub activity (through the app's `gh`) and what they
post elsewhere (X / Twitter, Facebook, LinkedIn, Bluesky, Mastodon, YouTube, a blog …) through feed URLs the owner gives
(e.g. an RSSHub or nitter bridge) or a public page watched for new links. No logged-in scraping, no paid APIs.

Private to the owner (the server's gh account signed in with GitHub, as PR Review): only the `/radar/people…` routes
show it, and they refuse everyone else. Nothing of it is in the general radar's items, counts or chats, nor in the
digests and reports (the external model) unless a person is explicitly included; it is kept out of the backup
export (`scrub_export`) and lives outside the radar's data folder and the snapshots:

  <state_dir>/radar-people/<person id>.json   {"items": [... newest first], "seen": {item id: day}}

kv: `radar_people` (the people), `radar_people_state` (each profile's last fetch), `radar_people_marks` (star / read)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ..errors import ApiError
from ..kv import kv_get, kv_put
from . import sources as src_
from . import store

log = logging.getLogger("waw.radar")
KEY = "radar_people"
STATE_KEY = "radar_people_state"  # {"<person id>/<profile id>": {at, ok_at, error, new, total}}
MARKS_KEY = "radar_people_marks"  # {item id: {star, read, at}}
PRIVATE_CHAT = "chat_private:"  # chat_private:<ws>:<path> = {"owner": identity}: a chat only its owner can read (chats.can_read_chat)
DISC_PREFIX = "person-item:"  # the radar discussion key of a person's item
KINDS = ("github", "x", "facebook", "linkedin", "bluesky", "mastodon", "youtube", "blog", "other")
MAX_PEOPLE = 200
MAX_PROFILES = 20
KEEP_ITEMS = 1000  # a person's newest items kept
KEEP_SEEN = 20_000
WINDOW_DAYS = 30  # what is older than this is not new (a feed showing old posts again; a first fetch's history)
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
URL = re.compile(r"^https?://\S+$")
_lock = threading.Lock()
_fetching: dict[str, Any] = {"task": None, "people": None}


# ---------------------------------------------------------------------- the people

def _url(v: Any, what: str) -> str | None:
    v = str(v or "").strip()
    if not v:
        return None
    if not URL.match(v) or len(v) > 500:
        raise ApiError(400, "INVALID_PERSON", f"{what}: give an http(s) address")
    return v


def _profile(x: Any) -> dict[str, Any]:
    if not isinstance(x, dict):
        raise ApiError(400, "INVALID_PERSON", "a profile is an object")
    kind = str(x.get("kind") or "other").strip().lower()
    if kind not in KINDS:
        raise ApiError(400, "INVALID_PERSON", f"a profile's kind is one of {', '.join(KINDS)}")
    handle = str(x.get("handle") or "").strip().lstrip("@")[:100]
    out: dict[str, Any] = {"kind": kind, "handle": handle or None, "url": _url(x.get("url"), f"{kind} profile address"),
                           "feed": _url(x.get("feed"), f"{kind} feed"), "page": _url(x.get("page"), f"{kind} page")}
    if out["page"]:
        out["pattern"] = str(x.get("pattern") or "/").strip()[:200] or "/"
    if kind == "github":
        if not LOGIN.match(handle):
            raise ApiError(400, "INVALID_PERSON", f"GitHub: {handle!r} is not a GitHub login")
        out["url"] = out["url"] or f"https://github.com/{handle}"
    elif not (out["handle"] or out["url"] or out["feed"] or out["page"]):
        raise ApiError(400, "INVALID_PERSON", f"{kind}: give a feed, a page, an address or a handle")
    out["id"] = src_._id(kind, handle.lower(), out["feed"] or "", out["page"] or "", out["url"] or "")[:10]
    return out


def _slug(name: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30].strip("-") or "person") + "-" + secrets.token_hex(2)


def _person(x: Any, pid: str | None = None) -> dict[str, Any]:
    if not isinstance(x, dict):
        raise ApiError(400, "INVALID_PERSON", "a person is an object")
    name = " ".join(str(x.get("name") or "").split())[:80]
    if not name:
        raise ApiError(400, "INVALID_PERSON", "give the person's name")
    pid = pid or _slug(name)
    if not ID.match(pid):
        raise ApiError(400, "INVALID_PERSON", "an id is lower-case letters, digits, - and _")
    profs = x.get("profiles") or []
    if not isinstance(profs, list) or len(profs) > MAX_PROFILES:
        raise ApiError(400, "INVALID_PERSON", f"at most {MAX_PROFILES} profiles a person")
    out = {p["id"]: p for p in (_profile(p) for p in profs)}
    return {"id": pid, "name": name, "note": str(x.get("note") or "").strip()[:1000], "enabled": bool(x.get("enabled", True)),
            "include_in_digest": bool(x.get("include_in_digest", False)), "profiles": list(out.values())}


def load(ctx: Any) -> list[dict[str, Any]]:
    rows = kv_get(ctx, KEY, []) or []
    return [p for p in rows if isinstance(p, dict) and p.get("id")] if isinstance(rows, list) else []


def get(ctx: Any, pid: str) -> dict[str, Any]:
    p = next((p for p in load(ctx) if p["id"] == pid), None)
    if p is None:
        raise ApiError(404, "PERSON_NOT_FOUND", "no such person")
    return p


def add(ctx: Any, body: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        rows = load(ctx)
        if len(rows) >= MAX_PEOPLE:
            raise ApiError(400, "TOO_MANY_PEOPLE", f"at most {MAX_PEOPLE} people")
        p = _person(body)
        while any(r["id"] == p["id"] for r in rows):
            p["id"] = _slug(p["name"])
        kv_put(ctx, KEY, rows + [p])
    return p


def update(ctx: Any, pid: str, body: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        rows = load(ctx)
        i = next((i for i, r in enumerate(rows) if r["id"] == pid), None)
        if i is None:
            raise ApiError(404, "PERSON_NOT_FOUND", "no such person")
        rows[i] = _person({**rows[i], **body}, pid)
        kv_put(ctx, KEY, rows)
        keep = {f"{pid}/{x['id']}" for x in rows[i]["profiles"]}
        st = fetch_state(ctx)
        kv_put(ctx, STATE_KEY, {k: v for k, v in st.items() if not k.startswith(f"{pid}/") or k in keep})
    return rows[i]


def remove(ctx: Any, pid: str) -> None:
    with _lock:
        rows = load(ctx)
        if not any(r["id"] == pid for r in rows):
            raise ApiError(404, "PERSON_NOT_FOUND", "no such person")
        kv_put(ctx, KEY, [r for r in rows if r["id"] != pid])
        kv_put(ctx, STATE_KEY, {k: v for k, v in fetch_state(ctx).items() if not k.startswith(f"{pid}/")})
        kv_put(ctx, MARKS_KEY, {k: v for k, v in marks(ctx).items() if not k.startswith(f"person:{pid}:")})
        _file(ctx, pid).unlink(missing_ok=True)


# ---------------------------------------------------------------------- their items (files outside the radar's folder)

def root(ctx: Any) -> Path:
    p = Path(ctx.settings.state_dir) / "radar-people"
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    return p


def _file(ctx: Any, pid: str) -> Path:
    assert ID.match(pid)
    return root(ctx) / f"{pid}.json"


def _read(ctx: Any, pid: str) -> dict[str, Any]:
    try:
        d = json.loads(_file(ctx, pid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    return {"items": d.get("items") or [], "seen": d.get("seen") or {}}


def _write(ctx: Any, pid: str, data: dict[str, Any]) -> None:
    p = _file(ctx, pid)
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, p)


def _when(it: dict[str, Any]) -> str:
    return it.get("published") or it.get("fetched") or ""


def items(ctx: Any, pid: str) -> list[dict[str, Any]]:
    return _read(ctx, pid)["items"]


def item(ctx: Any, iid: str) -> dict[str, Any] | None:
    m = re.match(r"^person:([a-z0-9][a-z0-9_-]{0,40}):", iid)
    if not m or not any(p["id"] == m.group(1) for p in load(ctx)):
        return None
    return next((x for x in items(ctx, m.group(1)) if x["id"] == iid), None)


def _add(ctx: Any, pid: str, got: list[dict[str, Any]], baseline: list[str], day: str) -> list[dict[str, Any]]:
    with _lock:
        d = _read(ctx, pid)
        seen = d["seen"]
        for i in baseline:
            seen.setdefault(i, f"{day}:baseline")
        new = []
        for it in got:
            if it["id"] in seen:
                continue
            seen[it["id"]] = day
            new.append(it)
        if new or baseline:
            rows = sorted(new + d["items"], key=_when, reverse=True)[:KEEP_ITEMS]
            if len(seen) > KEEP_SEEN:
                seen = dict(list(seen.items())[-KEEP_SEEN:])
            _write(ctx, pid, {"items": rows, "seen": seen})
    return new


def marks(ctx: Any) -> dict[str, dict[str, Any]]:
    m = kv_get(ctx, MARKS_KEY, {}) or {}
    return m if isinstance(m, dict) else {}


def set_marks(ctx: Any, pid: str, ids: list[str], change: dict[str, bool]) -> int:
    with _lock:
        have = {x["id"] for x in items(ctx, pid)}
        m = marks(ctx)
        n = 0
        for i in ids:
            if i not in have:
                continue
            n += 1
            cur = {**(m.get(i) or {}), **{k: bool(v) for k, v in change.items() if k in ("star", "read")}}
            if change.get("star"):
                cur["at"] = time.time()
            if cur.get("star") or cur.get("read"):
                m[i] = cur
            else:
                m.pop(i, None)
        kv_put(ctx, MARKS_KEY, m)
    return n


def with_marks(ctx: Any, its: list[dict[str, Any]]) -> list[dict[str, Any]]:
    m = marks(ctx)
    return [{**x, "star": bool((m.get(x["id"]) or {}).get("star")), "read": bool((m.get(x["id"]) or {}).get("read"))} for x in its]


def fetch_state(ctx: Any) -> dict[str, dict[str, Any]]:
    s = kv_get(ctx, STATE_KEY, {}) or {}
    return s if isinstance(s, dict) else {}


def _put_state(ctx: Any, key: str, rec: dict[str, Any]) -> None:
    with _lock:
        cur = fetch_state(ctx)
        cur[key] = {**(cur.get(key) or {}), **rec}
        kv_put(ctx, STATE_KEY, cur)


def overview(ctx: Any) -> dict[str, Any]:
    """Every person with their profiles' last fetch, how many items they have and how many are unread."""
    st, m = fetch_state(ctx), marks(ctx)
    out = []
    for p in load(ctx):
        its = items(ctx, p["id"])
        out.append({**p, "profiles": [{**x, "state": st.get(f"{p['id']}/{x['id']}") or {}} for x in p["profiles"]],
                    "items": len(its), "unread": sum(1 for x in its if not (m.get(x["id"]) or {}).get("read")),
                    "starred": sum(1 for x in its if (m.get(x["id"]) or {}).get("star")), "latest": _when(its[0]) if its else None})
    task = _fetching["task"]
    return {"people": out, "running": bool(task and not task.done()), "fetching": _fetching["people"] if task and not task.done() else None,
            "unread": sum(p["unread"] for p in out)}


# ---------------------------------------------------------------------- the digests (only who is included)

def digest_items(ctx: Any, day: str) -> list[dict[str, Any]]:
    """The day's new items of the people included in the digests (none by default)."""
    out = []
    for p in load(ctx):
        if p.get("include_in_digest") and p.get("enabled", True):
            out += [x for x in items(ctx, p["id"]) if x.get("day") == day]
    return out


def digest_names(ctx: Any) -> dict[str, str]:
    return {f"person:{p['id']}": p["name"] for p in load(ctx) if p.get("include_in_digest")}


# ---------------------------------------------------------------------- fetching

USER = """query($login: String!) { user(login: $login) { login url
  repositories(first: 10, privacy: PUBLIC, ownerAffiliations: OWNER, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { nameWithOwner url description createdAt stargazerCount isFork primaryLanguage { name } } }
  pushed: repositories(first: 10, privacy: PUBLIC, ownerAffiliations: OWNER, orderBy: {field: PUSHED_AT, direction: DESC}) {
    nodes { nameWithOwner releases(first: 2, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes { name tagName url publishedAt isPrerelease isDraft description } } } }
  pullRequests(first: 15, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { title url createdAt state body repository { nameWithOwner isPrivate } } }
  issues(first: 10, orderBy: {field: CREATED_AT, direction: DESC}) {
    nodes { title url createdAt state body repository { nameWithOwner isPrivate } } }
  starredRepositories(first: 10, orderBy: {field: STARRED_AT, direction: DESC}) {
    edges { starredAt node { nameWithOwner url description stargazerCount isPrivate } } } } }"""
NETWORK = {"github": "GitHub", "x": "X", "facebook": "Facebook", "linkedin": "LinkedIn", "bluesky": "Bluesky", "mastodon": "Mastodon",
           "youtube": "YouTube", "blog": "Blog", "other": "Web"}


def _item(p: dict[str, Any], prof: dict[str, Any], raw: str, what: str, title: str, url: str, summary: str | None = "",
          published: str | None = None, score: int | None = None, tags: list[str] | None = None) -> dict[str, Any]:
    return {"id": f"person:{p['id']}:{src_._id(raw)}", "source": f"person:{p['id']}", "kind": "person", "title": src_._clean(title, 300), "url": url,
            "summary": src_._clean(summary, 600), "authors": [p["name"]], "published": published, "score": score,
            "tags": [NETWORK[prof["kind"]]] + (tags or []), "extra": {"person": p["id"], "profile": prof["id"], "network": prof["kind"], "what": what}}


async def _github(ctx: Any, p: dict[str, Any], prof: dict[str, Any], since: dt.datetime) -> list[dict[str, Any]]:
    login = prof["handle"]
    d = await asyncio.to_thread(src_._gql(ctx), USER, {"login": login})
    u = (d or {}).get("user")
    if not u:
        raise RuntimeError(f"GitHub has no user {login}")
    out = []
    recent = lambda v: src_._recent(src_._iso(v), since) and bool(v)  # noqa: E731
    for r in (u.get("repositories") or {}).get("nodes") or []:
        if r and not r.get("isFork") and recent(r.get("createdAt")):
            lang = (r.get("primaryLanguage") or {}).get("name")
            out.append(_item(p, prof, f"gh-repo:{r['nameWithOwner']}", "repo", f"New repository {r['nameWithOwner']}", r.get("url"), r.get("description"),
                             src_._iso(r.get("createdAt")), r.get("stargazerCount"), ["new repository"] + ([lang] if lang else [])))
    for r in (u.get("pushed") or {}).get("nodes") or []:
        for rel in ((r or {}).get("releases") or {}).get("nodes") or []:
            if rel and not rel.get("isDraft") and recent(rel.get("publishedAt")):
                name = r["nameWithOwner"]
                title = f"{name} {rel.get('tagName')}" + (f" — {rel['name']}" if rel.get("name") and rel["name"] != rel.get("tagName") else "")
                out.append(_item(p, prof, f"gh-release:{name}@{rel.get('tagName')}", "release", title, rel.get("url"), rel.get("description"),
                                 src_._iso(rel.get("publishedAt")), None, ["release"] + (["pre-release"] if rel.get("isPrerelease") else [])))
    for what, key in (("pr", "pullRequests"), ("issue", "issues")):
        for x in (u.get(key) or {}).get("nodes") or []:
            repo = (x or {}).get("repository") or {}
            if x and not repo.get("isPrivate") and recent(x.get("createdAt")):
                label = "pull request" if what == "pr" else "issue"
                out.append(_item(p, prof, f"gh-{what}:{x.get('url')}", what, f"{x.get('title')} ({repo.get('nameWithOwner')})", x.get("url"), x.get("body"),
                                 src_._iso(x.get("createdAt")), None, [label] + ([str(x["state"]).lower()] if x.get("state") else [])))
    for e in (u.get("starredRepositories") or {}).get("edges") or []:
        n = (e or {}).get("node") or {}
        if n and not n.get("isPrivate") and recent(e.get("starredAt")):
            out.append(_item(p, prof, f"gh-star:{n['nameWithOwner']}", "star", f"Starred {n['nameWithOwner']}", n.get("url"), n.get("description"),
                             src_._iso(e.get("starredAt")), n.get("stargazerCount"), ["starred"]))
    return out


async def _feed(ctx: Any, p: dict[str, Any], prof: dict[str, Any], since: dt.datetime) -> list[dict[str, Any]]:
    entries = src_.parse_feed(await src_.http_get(ctx, prof["feed"]), prof["feed"])
    dated = [e for e in entries if e["published"]]
    keep = [e for e in entries if src_._recent(e["published"], since)] if dated else entries[:20]
    return [_item(p, prof, f"feed:{e['guid']}", "post", e["title"], e["url"], e["summary"], e["published"]) for e in keep]


async def _page(ctx: Any, p: dict[str, Any], prof: dict[str, Any]) -> list[dict[str, Any]]:
    links = src_.page_links(await src_.http_get(ctx, prof["page"]), prof["page"], prof.get("pattern") or "/")
    return [_item(p, prof, f"page:{url}", "post", title, url, summary) for url, title, summary in links]


async def fetch_person(ctx: Any, p: dict[str, Any], sem: asyncio.Semaphore | None = None) -> dict[str, int]:
    """Every profile of a person (a page's first fetch: what is there is the baseline, not new)."""
    sem = sem or asyncio.Semaphore(4)
    day = store.today(ctx)
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=WINDOW_DAYS)
    state = fetch_state(ctx)
    counts = {"new": 0, "errors": 0}

    async def one(prof: dict[str, Any]) -> None:
        key = f"{p['id']}/{prof['id']}"
        first_page = not (state.get(key) or {}).get("page_ok_at")
        jobs = ([_github(ctx, p, prof, since)] if prof["kind"] == "github" else []) + ([_feed(ctx, p, prof, since)] if prof.get("feed") else [])
        if prof.get("page"):
            jobs.append(_page(ctx, p, prof))
        if not jobs:
            return
        got: list[dict[str, Any]] = []
        baseline: list[str] = []
        errors = []
        page_ok = False
        async with sem:
            res = await asyncio.gather(*jobs, return_exceptions=True)
        for i, r in enumerate(res):
            is_page = bool(prof.get("page")) and i == len(jobs) - 1
            if isinstance(r, BaseException):
                errors.append(getattr(r, "message", None) or f"{r.__class__.__name__}: {r}")
                continue
            page_ok = page_ok or is_page
            if is_page and first_page:
                baseline += [x["id"] for x in r]
            else:
                got += r
        fetched = now.isoformat().replace("+00:00", "Z")
        new = _add(ctx, p["id"], [{**x, "day": day, "fetched": fetched} for x in got if x["id"] not in set(baseline) and x.get("url")], baseline, day)
        counts["new"] += len(new)
        rec: dict[str, Any] = {"at": now.isoformat(), "error": "; ".join(errors)[:500] or None, "new": len(new), "total": len(got) + len(baseline)}
        if len(errors) < len(jobs):
            rec["ok_at"] = now.isoformat()
        if page_ok:
            rec["page_ok_at"] = now.isoformat()
        counts["errors"] += bool(errors)
        _put_state(ctx, key, rec)

    await asyncio.gather(*(one(x) for x in p["profiles"]))
    return counts


async def fetch_all(ctx: Any, only: str | None = None) -> dict[str, int]:
    """Every enabled person (or `only` that one), a few profiles at a time. Logs no names (the log is not private)."""
    people = [p for p in load(ctx) if (p["id"] == only if only else p.get("enabled", True))]
    sem = asyncio.Semaphore(4)
    total = {"people": len(people), "new": 0, "errors": 0}
    for c in await asyncio.gather(*(fetch_person(ctx, p, sem) for p in people), return_exceptions=True):
        if isinstance(c, BaseException):
            log.warning("radar people: a fetch failed (%s)", c.__class__.__name__)
            total["errors"] += 1
        else:
            total["new"] += c["new"]
            total["errors"] += c["errors"]
    return total


def running() -> bool:
    t = _fetching["task"]
    return bool(t and not t.done())


async def fetch_in_background(ctx: Any, only: str | None = None) -> bool:
    """Starts a fetch (False: one runs already)."""
    if running():
        return False

    async def go() -> None:
        try:
            await fetch_all(ctx, only)
        except Exception:  # noqa: BLE001
            log.warning("radar people: the fetch failed")

    _fetching["people"] = only
    _fetching["task"] = asyncio.get_running_loop().create_task(go())
    return True


async def fetch_with_radar(ctx: Any) -> None:
    """The radar's own fetch (Fetch & digest, the schedule): the people too, unless a fetch of them runs already."""
    if not load(ctx):
        return
    t = _fetching["task"]
    if t and not t.done():
        await asyncio.shield(t)
        return
    try:
        await fetch_all(ctx)
    except Exception:  # noqa: BLE001 - never fails the radar's run
        log.warning("radar people: the fetch failed")


# ---------------------------------------------------------------------- private chats and the backup

def mark_private_chat(ctx: Any, workspace_id: str, norm: str) -> None:
    kv_put(ctx, f"{PRIVATE_CHAT}{workspace_id}:{norm}", {"owner": ctx.identity})


def private_chat_owner(ctx: Any, workspace_id: str, norm: str) -> str | None:
    v = kv_get(ctx, f"{PRIVATE_CHAT}{workspace_id}:{norm}", None)
    return str(v.get("owner") or "") if isinstance(v, dict) else None


def private_chat_files(ctx: Any) -> set[Path]:
    """The snapshot files of the private chats (left out of the backup)."""
    from ..chats import chat_snapshot_path
    from ..models import KvSetting

    with ctx.db.read() as s:
        keys = [r.key for r in s.query(KvSetting).filter(KvSetting.key.like(f"{PRIVATE_CHAT}%")).all()]
    out = set()
    for k in keys:
        ws, _, norm = k[len(PRIVATE_CHAT):].partition(":")
        p = chat_snapshot_path(ctx.settings.snapshots_dir, ws, norm)
        if p is not None:
            out.add(p.resolve())
    return out


def scrub_export(conn: sqlite3.Connection) -> None:
    """Removes from a copy of the database (the backup) the people, their state and marks, and the private chats with
    their threads, messages and agent jobs."""
    conn.execute("DELETE FROM kv_settings WHERE key IN (?, ?, ?) OR key LIKE ?", (KEY, STATE_KEY, MARKS_KEY, f"insights_disc:@radar:{DISC_PREFIX}%"))
    for (key,) in conn.execute("SELECT key FROM kv_settings WHERE key LIKE ?", (f"{PRIVATE_CHAT}%",)).fetchall():
        ws, _, norm = key[len(PRIVATE_CHAT):].partition(":")
        docs = [r[0] for r in conn.execute("SELECT id FROM documents WHERE workspace_id = ? AND path = ?", (ws, norm))]
        for doc in docs:
            threads = [r[0] for r in conn.execute("SELECT id FROM threads WHERE document_id = ?", (doc,))]
            for t in threads:
                jobs = [r[0] for r in conn.execute("SELECT id FROM jobs WHERE thread_id = ?", (t,))]
                for j in jobs:
                    conn.execute("DELETE FROM job_events WHERE job_id = ?", (j,))
                    conn.execute("UPDATE reviews SET job_id = NULL WHERE job_id = ?", (j,))
                    conn.execute("DELETE FROM previews WHERE job_id = ?", (j,))
                conn.execute("DELETE FROM jobs WHERE thread_id = ?", (t,))
                conn.execute("DELETE FROM messages WHERE thread_id = ?", (t,))
                conn.execute("DELETE FROM anchor_history WHERE thread_id = ?", (t,))
                conn.execute("UPDATE review_comments SET thread_id = NULL WHERE thread_id = ?", (t,))
            conn.execute("DELETE FROM threads WHERE document_id = ?", (doc,))
            for table in ("document_versions", "reading_state", "review_marks", "previews"):
                conn.execute(f"DELETE FROM {table} WHERE document_id = ?", (doc,))
            conn.execute("UPDATE dev_workspaces SET document_id = NULL WHERE document_id = ?", (doc,))
            conn.execute("DELETE FROM documents WHERE id = ?", (doc,))
        conn.execute("DELETE FROM kv_settings WHERE key LIKE ? ESCAPE '\\'", ("%:" + norm.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"),))
        conn.execute("DELETE FROM kv_settings WHERE key = ?", (key,))
    conn.commit()
