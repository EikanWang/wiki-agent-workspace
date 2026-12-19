"""AI Radar · People: the people the owner follows — their public GitHub activity (through the app's `gh`) and what they
post elsewhere (X / Twitter, Facebook, LinkedIn, Bluesky, Mastodon, YouTube, a blog …) through feed URLs the owner gives
(e.g. an RSSHub or nitter bridge) or a public page watched for new links; without either, what the profile's public page
shows (LinkedIn's posts, X's public timeline, a site's new links: `crawl_mode`). No logged-in scraping, no paid APIs.

Private to the owner (the server's gh account signed in with GitHub, as PR Review): only the `/radar/people…` routes
show it, and they refuse everyone else. Nothing of it is in the general radar's items, counts or chats, nor in the
digests and reports (the external model) unless a person is explicitly included; it is kept out of the backup
export (`scrub_export`, `private_files`), its private discussions are answered by a single agent (never a team or a
Studio workflow, whose runs are kept elsewhere), and it lives outside the radar's data folder and the snapshots:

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
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from ..errors import ApiError
from ..kv import kv_get, kv_put
from . import sources as src_
from . import store

log = logging.getLogger("waw.radar")
KEY = "radar_people"
STATE_KEY = "radar_people_state"  # {"<person id>/<profile id>": {at, ok_at, error, new, total}}
MARKS_KEY = "radar_people_marks"  # {item id: {star, read, at}}
PRIVATE_CHAT = "chat_private:"  # chat_private:<ws>:<path> = {"owner": identity}: a chat only its owner can read (chats.can_read_chat)
SINGLE_AGENT = ("a private discussion of someone you follow in AI Radar is answered by a single agent: choose an agent, "
                "not a team or a Studio workflow")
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
GITHUB_PAGE = re.compile(r"^(?:https?://)?(?:www\.)?github\.com/([^/?#\s]+)/?(?:[?#]\S*)?$", re.I)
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


def _github_login(v: str) -> str:
    """A GitHub login as typed: `ezyang`, `@ezyang` or the profile's address `https://github.com/ezyang`."""
    m = GITHUB_PAGE.match(v)
    return m.group(1) if m else v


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
        handle = _github_login(handle or str(x.get("url") or "").strip())
        out["handle"] = handle or None
        if out["url"] and GITHUB_PAGE.match(out["url"]):
            out["url"] = None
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
    page = prof.get("page") or prof["url"]
    links = src_.page_links(await src_.http_get(ctx, page), page, prof.get("pattern") or "/")
    if not prof.get("page"):  # their site crawled: its own new links, not the sites it links
        host = (urlsplit(page).hostname or "").lower().removeprefix("www.")
        links = [x for x in links if (urlsplit(x[0]).hostname or "").lower().removeprefix("www.") == host]
    return [_item(p, prof, f"page:{url}", "post", title, url, summary) for url, title, summary in links]


LD_JSON = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I)
NEXT_DATA = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I)


def crawl_mode(prof: dict[str, Any]) -> str | None:
    """How a profile without a feed or a page is read from its public page: "linkedin" (the posts and articles its
    public profile shows), "x" (the public timeline X's embeds use) or "site" (the site's new links); None: it stays a
    link (Facebook and the others show nothing without logging in)."""
    if prof["kind"] == "github" or prof.get("feed") or prof.get("page"):
        return None
    if prof["kind"] == "linkedin" and _linkedin_handle(prof):
        return "linkedin"
    if prof["kind"] == "x" and prof.get("handle"):
        return "x"
    if prof["kind"] == "blog" and prof.get("url"):
        return "site"
    return None


def _linkedin_handle(prof: dict[str, Any]) -> str | None:
    m = re.match(r"^https?://(?:[\w-]+\.)?linkedin\.com/in/([^/?#]+)", prof.get("url") or "", re.I)
    return (m.group(1) if m else None) or prof.get("handle")


def linkedin_posts(text: str, handle: str) -> list[dict[str, Any]]:
    """The posts and articles of a LinkedIn public profile, from its schema.org data (only those it says are theirs:
    the page also shows others' posts)."""
    out = []
    for block in LD_JSON.findall(text):
        try:
            d = json.loads(block)
        except ValueError:
            continue
        for x in (d.get("@graph") if isinstance(d, dict) and isinstance(d.get("@graph"), list) else [d]):
            if not isinstance(x, dict) or x.get("@type") not in ("Article", "DiscussionForumPosting", "SocialMediaPosting"):
                continue
            author = (x.get("author") or {}).get("url") if isinstance(x.get("author"), dict) else ""
            if not re.search(rf"/in/{re.escape(handle)}/?$", str(author or ""), re.I):
                continue
            url = str(x.get("url") or x.get("mainEntityOfPage") or "").split("?")[0]
            body = str(x.get("text") or "")
            title = str(x.get("headline") or "").strip() or body.strip().split("\n")[0]
            if url and title:
                out.append({"url": url, "title": title, "summary": body if body.strip() != title else "",
                            "published": src_._iso(x.get("datePublished")), "what": "article" if x["@type"] == "Article" else "post"})
    return out


def x_posts(text: str, handle: str) -> list[dict[str, Any]]:
    """The posts of an X account's public timeline (the page X's embedded timelines load), without its reposts."""
    m = NEXT_DATA.search(text)
    try:
        d = json.loads(m.group(1)) if m else {}
    except ValueError:
        d = {}
    entries = (((d.get("props") or {}).get("pageProps") or {}).get("timeline") or {}).get("entries") or []
    out = []
    for e in entries:
        t = ((e or {}).get("content") or {}).get("tweet") or {}
        who = ((t.get("user") or {}).get("screen_name") or "")
        if not t.get("id_str") or who.lower() != handle.lower() or "retweeted_status" in t:
            continue
        body = str(t.get("full_text") or t.get("text") or "")
        try:
            when = dt.datetime.strptime(t.get("created_at") or "", "%a %b %d %H:%M:%S %z %Y").isoformat()
        except ValueError:
            when = None
        out.append({"url": f"https://x.com/{who}/status/{t['id_str']}", "title": body.split("\n")[0] or f"Post {t['id_str']}", "summary": body,
                    "published": when, "what": "post"})
    return out


async def _crawl(ctx: Any, p: dict[str, Any], prof: dict[str, Any], mode: str, since: dt.datetime) -> list[dict[str, Any]]:
    if mode == "linkedin":
        h = _linkedin_handle(prof) or ""
        got = linkedin_posts(await src_.http_get(ctx, f"https://www.linkedin.com/in/{h}"), h)
    else:
        h = prof["handle"]
        try:
            got = x_posts(await src_.http_get(ctx, f"https://syndication.twitter.com/srv/timeline-profile/screen-name/{h}"), h)
        except RuntimeError as exc:
            if "HTTP 429" in str(exc):
                raise RuntimeError("X refused its public timeline for now (HTTP 429, too many requests): tried again at the next fetch") from exc
            raise
    return [_item(p, prof, f"crawl:{x['url']}", x["what"], x["title"], x["url"], x["summary"], x["published"])
            for x in got if src_._recent(x["published"], since)]


async def fetch_person(ctx: Any, p: dict[str, Any], sem: asyncio.Semaphore | None = None) -> dict[str, int]:
    """Every profile of a person (a page's first fetch: what is there is the baseline, not new); a profile without a
    feed or a page is read from its public page where it can be (`crawl_mode`)."""
    sem = sem or asyncio.Semaphore(4)
    day = store.today(ctx)
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=WINDOW_DAYS)
    state = fetch_state(ctx)
    counts = {"new": 0, "errors": 0}

    async def one(prof: dict[str, Any]) -> None:
        key = f"{p['id']}/{prof['id']}"
        first_page = not (state.get(key) or {}).get("page_ok_at")
        mode = crawl_mode(prof)
        jobs = ([_github(ctx, p, prof, since)] if prof["kind"] == "github" else []) + ([_feed(ctx, p, prof, since)] if prof.get("feed") else [])
        if mode in ("linkedin", "x"):
            jobs.append(_crawl(ctx, p, prof, mode, since))
        is_page_job = bool(prof.get("page")) or mode == "site"
        if is_page_job:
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
            is_page = is_page_job and i == len(jobs) - 1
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


# ---------------------------------------------------------------------- finding a GitHub user's other profiles

PROFILE = """query($login: String!) { user(login: $login) { login name bio company location websiteUrl twitterUsername url
  socialAccounts(first: 20) { nodes { provider url displayName } } } }"""
MAX_SITES = 4  # sites read for their feed and the profiles they link
NOT_USERS = {"orgs", "sponsors", "topics", "features", "about", "login", "settings", "marketplace", "explore", "site", "apps"}


class _Links(HTMLParser):
    """A page's <link rel="alternate"> feeds, its rel="me" links (the identities the site's owner claims) and its other
    links with their text."""

    def __init__(self) -> None:
        super().__init__()
        self.feeds: list[str] = []
        self.me: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._a: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        rel = a.get("rel", "").lower().split()
        if tag == "link" and "alternate" in rel and re.search(r"(rss|atom)\+xml", a.get("type", ""), re.I) and a.get("href"):
            self.feeds.append(a["href"])
        if tag in ("a", "link") and "me" in rel and a.get("href"):
            self.me.append(a["href"])
        elif tag == "a" and a.get("href") and len(self.links) < 1000:
            self.links.append((a["href"], ""))
            self._a = []

    def handle_data(self, data: str) -> None:
        if self._a is not None:
            self._a.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._a is not None and self.links:
            self.links[-1] = (self.links[-1][0], "".join(self._a).strip()[:80])
            self._a = None


def classify(url: str) -> dict[str, Any] | None:
    """A profile for a profile's address: its kind, handle and — where the site has one — its feed (None: not a profile)."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    try:
        u = urlsplit(url)
    except ValueError:
        return None
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    seg = [s for s in u.path.split("/") if s]
    out: dict[str, Any] = {"kind": "other", "handle": None, "url": url, "feed": None}
    if not host or "." not in host or u.scheme.lower() not in ("http", "https"):
        return None
    if host in ("github.com", "gist.github.com"):
        return None
    if host in ("x.com", "twitter.com") and seg:
        out.update(kind="x", handle=seg[0].lstrip("@"))
    elif host == "bsky.app" and len(seg) >= 2 and seg[0] == "profile":
        out.update(kind="bluesky", handle=seg[1], feed=f"https://bsky.app/profile/{seg[1]}/rss")
    elif host.endswith("linkedin.com"):
        out.update(kind="linkedin", handle=seg[1] if len(seg) >= 2 and seg[0] in ("in", "company") else None)
    elif host in ("facebook.com", "fb.com") and seg:
        out.update(kind="facebook", handle=seg[0])
    elif host in ("youtube.com", "youtu.be"):
        out["kind"] = "youtube"
        if len(seg) >= 2 and seg[0] == "channel" and re.match(r"^UC[\w-]{10,}$", seg[1]):
            out.update(handle=seg[1], feed=f"https://www.youtube.com/feeds/videos.xml?channel_id={seg[1]}")
        elif seg and seg[0].startswith("@"):
            out["handle"] = seg[0]
    elif host == "medium.com" and seg and seg[0].startswith("@"):
        out.update(kind="blog", handle=seg[0], feed=f"https://medium.com/feed/{seg[0]}")
    elif host.endswith(".tumblr.com") and host.count(".") == 2:
        sub = host.split(".")[0]
        out.update(kind="blog", handle=sub, url=f"https://{sub}.tumblr.com", feed=f"https://{sub}.tumblr.com/rss")
    elif host.endswith("reddit.com") and len(seg) >= 2 and seg[0] in ("u", "user"):
        out.update(handle=seg[1], feed=f"https://www.reddit.com/user/{seg[1]}/.rss")
    elif host in ("instagram.com", "threads.net", "threads.com", "tiktok.com", "twitch.tv", "npmjs.com", "huggingface.co") and seg:
        out["handle"] = seg[-1].lstrip("@")
    elif len(seg) == 1 and re.match(r"^@[\w.]+$", seg[0]):  # a Mastodon (fediverse) profile: https://<instance>/@<user>
        out.update(kind="mastodon", handle=f"{seg[0][1:]}@{host}", feed=f"https://{host}/{seg[0]}.rss")
    else:
        out["kind"] = "blog"
    return out


def _same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    def key(p: dict[str, Any]) -> tuple[str, str]:
        if p.get("handle"):
            return p["kind"], (p.get("handle") or "").lower()
        return p["kind"], re.sub(r"^https?://(www\.)?", "", (p.get("url") or "").lower()).rstrip("/")
    return key(a) == key(b)


def _bare(handle: str | None) -> str:
    """A handle without its @ and its Mastodon instance, to compare with the person's other handles."""
    return (handle or "").lstrip("@").split("@")[0].lower()


def _github_of(href: str) -> str | None:
    m = re.match(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9-]{1,39})(?:[/?#]|$)", href, re.I)
    return m.group(1) if m and m.group(1).lower() not in NOT_USERS and LOGIN.match(m.group(1)) else None


async def _gh_user(ctx: Any, login: str) -> dict[str, Any]:
    try:
        d = await asyncio.to_thread(src_._gql(ctx), PROFILE, {"login": login})
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ApiError(502, "GITHUB_ERROR", f"GitHub: {getattr(exc, 'message', None) or exc}") from exc
    u = (d or {}).get("user")
    if not u:
        raise ApiError(404, "GITHUB_USER_NOT_FOUND", f"GitHub has no user {login}")
    return u


async def discover(ctx: Any, start: str) -> dict[str, Any]:
    """A person's profiles from one of them — a GitHub login (or its address), or the address of their site or of a
    profile elsewhere: their GitHub profile's website, X account and social accounts, and what their own sites link —
    rel="me" links, links to a profile with one of their handles, and their blog on the site's domain (each site read
    for its feed). Nothing is guessed from the name, and others' profiles the sites link are left out."""
    start = str(start or "").strip()
    login = _github_login(start.lstrip("@"))
    found: list[dict[str, Any]] = []
    notes: list[str] = []
    read: set[str] = set()
    gh_votes: dict[str, int] = {}

    def add(p: dict[str, Any] | None, where: str) -> None:
        if not p:
            return
        old = next((x for x in found if _same(x, p)), None)
        if old:
            old["found"] = list(dict.fromkeys(old["found"] + [where]))
            old["feed"] = old.get("feed") or p.get("feed")
        else:
            found.append({**p, "found": [where]})

    def handles() -> set[str]:
        return {h for h in [_bare(login if LOGIN.match(login) else "")] + [_bare(x.get("handle")) for x in found if x["kind"] != "blog" or x.get("handle")] if h}

    pages: list[tuple[str, str, _Links]] = []  # (site, its host, what it links)

    def scan(site: str, host: str, parser: _Links) -> None:
        base = ".".join(host.split(".")[-2:])
        mine = handles()
        for href, text in parser.links:
            href = urljoin(site, href)
            if _github_of(href):
                continue
            p = classify(href)
            if not p:
                continue
            phost = (urlsplit(p["url"]).hostname or "").lower().removeprefix("www.")
            if p.get("handle") and _bare(p["handle"]) in mine:  # a profile with one of their handles
                add(p, f"linked from {host}")
            elif (p["kind"] == "blog" and phost != host and phost.endswith("." + base)
                  and (phost.startswith("blog.") or re.search(r"\bblog\b", text, re.I))):  # their blog on their domain
                add({**p, "url": f"{urlsplit(p['url']).scheme}://{urlsplit(p['url']).netloc}"}, f"linked from {host}")

    def bare_url(url: str) -> str:
        return re.sub(r"^https?://(www\.)?", "", url.lower()).rstrip("/")

    async def read_sites() -> None:
        for page in pages:  # a handle learnt since (their GitHub login) may match more of what was read
            scan(*page)
        while len(read) < MAX_SITES:
            site = next((x for x in found if x["kind"] == "blog" and not x.get("feed") and bare_url(x["url"]) not in read), None)
            if site is None:
                return
            read.add(bare_url(site["url"]))
            host = (urlsplit(site["url"]).hostname or "").lower().removeprefix("www.")
            try:
                parser = _Links()
                parser.feed(await src_.http_get(ctx, site["url"]))
            except Exception as exc:  # noqa: BLE001 - an unreachable site leaves it a link
                notes.append(f"{site['url']}: not read ({getattr(exc, 'message', None) or exc.__class__.__name__})")
                continue
            if parser.feeds:
                site["feed"] = urljoin(site["url"], parser.feeds[0])
            for href in parser.me[:20]:
                href = urljoin(site["url"], href)
                if (g := _github_of(href)):
                    gh_votes[g] = gh_votes.get(g, 0) + 100
                add(classify(href), f'rel="me" on {host}')
            for href, _ in parser.links:
                if (g := _github_of(urljoin(site["url"], href))):
                    gh_votes[g] = gh_votes.get(g, 0) + 1
            pages.append((site["url"], host, parser))
            scan(site["url"], host, parser)

    u: dict[str, Any] | None = None
    gh_where = "GitHub"
    if LOGIN.match(login):
        u = await _gh_user(ctx, login)
    else:
        first = classify(start) if re.match(r"^(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:[/?#]\S*)?$", start, re.I) else None
        if not first:
            raise ApiError(400, "INVALID_PERSON", f"{start!r} is not a GitHub login, nor the address of a site or a profile")
        add(first, "the address given")
        await read_sites()
        if gh_votes:
            login = max(gh_votes, key=lambda k: gh_votes[k])
            gh_where = f"linked from {urlsplit(first['url']).hostname}"
            try:
                u = await _gh_user(ctx, login)
            except ApiError as exc:
                notes.append(f"GitHub {login}: {exc.message}")
        elif first["kind"] != "blog":
            notes.append(f"Nothing to read on a {NETWORK.get(first['kind'], 'web')} profile: give their GitHub login or their site to find more")
    if u:
        login = u.get("login") or login
        if u.get("twitterUsername"):
            add({"kind": "x", "handle": u["twitterUsername"], "url": f"https://x.com/{u['twitterUsername']}", "feed": None}, "GitHub profile")
        for a in ((u.get("socialAccounts") or {}).get("nodes") or []):
            if a and a.get("url"):
                add(classify(a["url"]), "GitHub social accounts")
        if u.get("websiteUrl"):
            add(classify(u["websiteUrl"]), "GitHub profile (website)")
        await read_sites()
    for p in found:
        p["monitor"] = "feed" if p.get("feed") else ("crawl" if crawl_mode(p) else "link")
    gh = [{"kind": "github", "handle": login, "url": f"https://github.com/{login}", "feed": None, "found": [gh_where], "monitor": "github"}] if u else []
    u = u or {}
    return {"login": login if gh else "", "name": u.get("name") or (login if gh else ""), "bio": u.get("bio") or "",
            "company": u.get("company") or "", "location": u.get("location") or "",
            "url": u.get("url") or (f"https://github.com/{login}" if gh else ""), "profiles": gh + found, "notes": notes}


# ---------------------------------------------------------------------- a summary of a person's activity (the agent)

SUMMARY_PREFIX = "person-summary:"  # the radar discussion key of a summary of a person: person-summary:<person id>
CRAWLED = {"linkedin": "the posts and articles LinkedIn shows publicly", "x": "X's public timeline, often refused",
           "site": "new links on the site"}
SEARCHED = ("x", "facebook")  # the networks a summary also searches the web for (none can be read without logging in)
FOUND_BY_SEARCH = "found by search"


def search_targets(p: dict[str, Any]) -> list[str]:
    """The person's X and Facebook accounts a summary searches the web for: "X @ezyang (https://x.com/ezyang)"."""
    out = []
    for x in p["profiles"]:
        if x["kind"] in SEARCHED and (x.get("handle") or x.get("url")):
            h = x.get("handle")
            url = x.get("url") or (f"https://x.com/{h}" if x["kind"] == "x" else f"https://www.facebook.com/{h}")
            out.append(f"{NETWORK[x['kind']]} " + (f"@{h} " if h else "") + f"({url})")
    return list(dict.fromkeys(out))


def summary_material(ctx: Any, pid: str, days: int) -> tuple[str, str, str]:
    """(title, material, question) of a summary of what a person did and posted in the last `days` days."""
    p = next((x for x in load(ctx) if x["id"] == pid), None)
    if p is None:
        raise ApiError(404, "PERSON_NOT_FOUND", "no such person")
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    its = [x for x in items(ctx, pid) if src_._recent(_when(x) or None, since)][:400]
    lines = [f"Person: {p['name']}"] + ([f"Note of the user: {p['note']}"] if p.get("note") else []) + ["Profiles:"]
    for x in p["profiles"]:
        watched = ("monitored" if x["kind"] == "github" or x.get("feed") or x.get("page")
                   else f"monitored by reading its public page ({CRAWLED[m]})" if (m := crawl_mode(x))
                   else "NOT monitored (a link only: its site shows nothing without logging in)")
        lines.append(f"- {NETWORK[x['kind']]}: {x.get('handle') or ''} {x.get('url') or ''} — {watched}".replace("  ", " "))
    lines.append(f"Their items of the last {days} days ({len(its)}, newest first; where, date, what, title, link, summary):")
    for x in its:
        net = NETWORK.get((x.get("extra") or {}).get("network") or "", "?")
        what = (x.get("extra") or {}).get("what") or ""
        lines.append(f"- [{net}] {(_when(x) or '')[:10]} {what}: {x['title']} <{x['url']}>" + (f" — {src_._clean(x.get('summary'), 300)}" if x.get("summary") else ""))
    q = (f"Summarize what {p['name']} did and posted in the last {days} days across their profiles: the main themes (grouped by theme, "
         "not by site), the notable work and posts with their links, and what of it may matter to me. Then say which profiles are "
         "not monitored or had nothing, so I know what the picture leaves out. Work from the items given; open a link only when an "
         "item's title is not enough.")
    targets = search_targets(p)
    if targets:
        q += (f"\n\nAlso search the web for their recent posts (the last {days} days, since {since.date().isoformat()}) on these "
              f"accounts, which the app cannot read without logging in: {'; '.join(targets)}. Use your web search tool (for example "
              "\"from:<handle>\" or \"site:x.com/<handle>\" queries, and news or blogs that quote their posts), and never log in to a site. "
              "Keep only posts by these accounts themselves, not by people with the same name, and leave out what is already in the items. "
              f"Mark everything that comes from this search as **{FOUND_BY_SEARCH}** — next to each such post, with its link and its date "
              "as the search showed it (or \"date unknown\") — and list them apart from the monitored items, under a heading \"Found by "
              "search (X, Facebook)\". Search results can be old, incomplete or wrong: say how sure you are of each. If you have no web "
              "search tool, or the search finds nothing, say so in one line.")
    return f"AI Radar · {p['name']}: summary", "Material: the activity of a person the user follows privately in AI Radar:\n" + "\n".join(lines), q


# ---------------------------------------------------------------------- private chats and the backup

def mark_private_chat(ctx: Any, workspace_id: str, norm: str) -> None:
    kv_put(ctx, f"{PRIVATE_CHAT}{workspace_id}:{norm}", {"owner": ctx.identity})


def private_chat_owner(ctx: Any, workspace_id: str, norm: str) -> str | None:
    v = kv_get(ctx, f"{PRIVATE_CHAT}{workspace_id}:{norm}", None)
    return str(v.get("owner") or "") if isinstance(v, dict) else None


def _private_chats(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    rows = conn.execute("SELECT key FROM kv_settings WHERE key LIKE ?", (f"{PRIVATE_CHAT}%",)).fetchall()
    return [(k, *k[len(PRIVATE_CHAT):].partition(":")[::2]) for (k,) in rows if k.startswith(PRIVATE_CHAT)]


def private_files(conn: sqlite3.Connection, snapshots: Path) -> set[Path]:
    """What the snapshots folder `snapshots` holds of the private chats the database open in `conn` knows (left out of
    the backup): each chat's file, its versions (the folder `<document id>/`), its threads' attachments
    (`attachments/<thread id>/`) and the files of its previews."""
    from ..chats import chat_snapshot_path

    out: set[Path] = set()
    for _, ws, norm in _private_chats(conn):
        p = chat_snapshot_path(snapshots, ws, norm)
        if p is not None:
            out.add(p)
        for (doc,) in conn.execute("SELECT id FROM documents WHERE workspace_id = ? AND path = ?", (ws, norm)).fetchall():
            out.add(snapshots / doc)
            out.update(snapshots / "attachments" / t for (t,) in conn.execute("SELECT id FROM threads WHERE document_id = ?", (doc,)))
            for pid, ref in conn.execute("SELECT id, proposed_snapshot_ref FROM previews WHERE document_id = ?", (doc,)).fetchall():
                out.add(snapshots / "previews" / f"{pid}.md")  # (written before the preview's row names it)
                if ref:
                    out.add(snapshots / ref)
    return out


def _value(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()
    try:
        return json.loads(row[0]) if row else None
    except (TypeError, ValueError):
        return None


def _job_ids(v: Any) -> set[str]:
    """The ids of the agent jobs a team run records (its steps' `job_id`, at any depth)."""
    if isinstance(v, dict):
        return {x for k, x in v.items() if k == "job_id" and isinstance(x, str)} | {j for x in v.values() for j in _job_ids(x)}
    return {j for x in v for j in _job_ids(x)} if isinstance(v, list) else set()


def _drop_job(conn: sqlite3.Connection, job: str) -> None:
    conn.execute("DELETE FROM job_events WHERE job_id = ?", (job,))
    conn.execute("DELETE FROM message_renderings WHERE job_id = ?", (job,))
    conn.execute("UPDATE reviews SET job_id = NULL WHERE job_id = ?", (job,))
    conn.execute("DELETE FROM previews WHERE job_id = ?", (job,))
    conn.execute("DELETE FROM jobs WHERE id = ?", (job,))


def scrub_export(conn: sqlite3.Connection) -> None:
    """Removes from a copy of the database (the backup) the people, their state and marks, and the private chats with
    their threads, messages (their other forms and inputs), agent jobs and the team runs that answered them (before
    teams were kept out of private chats). (The copy's connection does not enforce foreign keys: nothing is removed by
    cascade.)"""
    conn.execute("DELETE FROM kv_settings WHERE key IN (?, ?, ?) OR key LIKE ? OR key LIKE ?",
                 (KEY, STATE_KEY, MARKS_KEY, f"insights_disc:@radar:{DISC_PREFIX}%", f"insights_disc:@radar:{SUMMARY_PREFIX}%"))
    runs: set[str] = set()
    for key, ws, norm in _private_chats(conn):
        docs = [r[0] for r in conn.execute("SELECT id FROM documents WHERE workspace_id = ? AND path = ?", (ws, norm))]
        for doc in docs:
            threads = [r[0] for r in conn.execute("SELECT id FROM threads WHERE document_id = ?", (doc,))]
            for t in threads:
                for (j,) in conn.execute("SELECT id FROM jobs WHERE thread_id = ?", (t,)).fetchall():
                    _drop_job(conn, j)
                team = _value(conn, f"agent_system_thread:{t}")
                rid = team.get("run_id") if isinstance(team, dict) else None
                if isinstance(rid, str):
                    for j in _job_ids(_value(conn, f"agent_system_run:{rid}")):
                        _drop_job(conn, j)
                    conn.execute("DELETE FROM kv_settings WHERE key = ?", (f"agent_system_run:{rid}",))
                    runs.add(rid)
                inputs = f"message_inputs:{t}:"
                conn.execute("DELETE FROM kv_settings WHERE key = ? OR substr(key, 1, ?) = ?", (f"agent_system_thread:{t}", len(inputs), inputs))
                conn.execute("DELETE FROM message_renderings WHERE message_id IN (SELECT id FROM messages WHERE thread_id = ?)", (t,))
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
    index = _value(conn, "agent_system_runs") if runs else None  # (agent_systems.RUNS_KEY)
    if isinstance(index, list):
        conn.execute("UPDATE kv_settings SET value = ? WHERE key = 'agent_system_runs'",
                     (json.dumps([x for x in index if not (isinstance(x, dict) and x.get("id") in runs)], ensure_ascii=False),))
    conn.commit()
