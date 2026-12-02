"""Fetching AI Radar's sources. Each source gives items:
{id, source, kind, title, url, summary, authors, published (ISO or None), score (upvotes / likes / points / stars), tags, extra}.

The web goes through httpx (the host's proxy settings apply); GitHub through the app's `gh` GraphQL (its quota).
Tests replace the web with ctx.extra["radar_http"] = callable(url) -> text (or a coroutine) and GitHub with
ctx.extra["gh_graphql"]."""

from __future__ import annotations

import asyncio
import datetime as dt
import email.utils
import hashlib
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from typing import Any
from urllib.parse import urljoin

import httpx

log = logging.getLogger("waw.radar")
UA = "Mozilla/5.0 (compatible; wiki-agent-workspace AI Radar)"
FIRST_DAYS = 3  # a source's first fetch keeps what it published in the last days only
MAX_AGE_DAYS = 14  # an item older than this is not new any more (a feed that shows old posts again)
SUMMARY_CHARS = 1200

AI_WORDS = re.compile(
    r"\b(ai|a\.i\.|agi|llms?|gpts?|chatgpt|openai|anthropic|claude|gemini|deepmind|mistral|llama|qwen|deepseek|grok|copilot|"
    r"machine learning|deep learning|neural|transformers?|diffusion|inference|fine-?tun\w*|embeddings?|rag|agents?|agentic|"
    r"models?|reasoning|reinforcement learning|rlhf|gpus?|cuda|tpus?|nvidia|pytorch|tensorflow|jax|hugging ?face|vllm|"
    r"multimodal|vision-language|text-to-\w+|stable diffusion|midjourney|sora|benchmarks?|tokens?|prompt\w*|chatbots?)\b", re.I)


def _id(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def _clean(text: str | None, n: int = SUMMARY_CHARS) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    t = " ".join(t.split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _iso(v: str | None) -> str | None:
    if not v:
        return None
    v = v.strip()
    try:
        d = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        try:
            d = email.utils.parsedate_to_datetime(v)
        except (TypeError, ValueError):
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def _recent(published: str | None, since: dt.datetime) -> bool:
    if not published:
        return True
    try:
        return dt.datetime.fromisoformat(published.replace("Z", "+00:00")) >= since
    except ValueError:
        return True


async def http_get(ctx: Any, url: str) -> str:
    fake = ctx.extra.get("radar_http")
    if fake is not None:
        out = fake(url)
        out = await out if asyncio.iscoroutine(out) else out
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, str) else json.dumps(out)
    async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=20), follow_redirects=True, headers={"User-Agent": UA}) as c:
        r = await c.get(url)
    if r.status_code >= 400:
        raise RuntimeError(f"{url}: HTTP {r.status_code}")
    return r.text


async def http_get_bytes(ctx: Any, url: str, limit: int = 60 * 1024 * 1024) -> bytes:
    """A file (a paper's PDF); a fake web gives bytes (or text)."""
    fake = ctx.extra.get("radar_http")
    if fake is not None:
        out = fake(url)
        out = await out if asyncio.iscoroutine(out) else out
        if isinstance(out, Exception):
            raise out
        return out if isinstance(out, bytes) else str(out).encode()
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=20), follow_redirects=True, headers={"User-Agent": UA}) as c:
        r = await c.get(url)
    if r.status_code >= 400:
        raise RuntimeError(f"{url}: HTTP {r.status_code}")
    if len(r.content) > limit:
        raise RuntimeError(f"{url}: larger than {limit // (1024 * 1024)} MB")
    return r.content


# ---------------------------------------------------------------------- RSS / Atom

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element, *names: str) -> ET.Element | None:
    for c in el:
        if _local(c.tag) in names:
            return c
    return None


def _text(el: ET.Element, *names: str) -> str:
    c = _child(el, *names)
    return "".join(c.itertext()).strip() if c is not None else ""


def parse_feed(text: str, base: str = "") -> list[dict[str, Any]]:
    """The entries of an RSS 2.0 / RSS 1.0 / Atom feed: {title, url, summary, published, authors, guid}."""
    root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        url = ""
        for c in el:
            if _local(c.tag) != "link":
                continue
            href = c.get("href")
            if href and c.get("rel", "alternate") == "alternate":
                url = href
                break
            if not href and (c.text or "").strip():
                url = c.text.strip()
                break
            if href and not url:
                url = href
        url = urljoin(base, url) if url else ""
        guid = _text(el, "guid", "id")
        published = _iso(_text(el, "pubDate", "published", "date", "issued") or _text(el, "updated", "modified"))
        authors = []
        for c in el:
            if _local(c.tag) in ("author", "creator"):
                name = _text(c, "name") or "".join(c.itertext()).strip()
                if name:
                    authors.append(name[:80])
        summary = _text(el, "description", "summary") or _text(el, "encoded", "content")
        out.append({"title": _clean(_text(el, "title"), 300), "url": url or guid, "summary": _clean(summary), "published": published,
                    "authors": authors[:8], "guid": guid or url, "announce": _text(el, "announce_type")})
    return [e for e in out if e["title"] and e["url"]]


async def fetch_rss(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    entries = parse_feed(await http_get(ctx, src["url"]), src["url"])
    since = now - dt.timedelta(days=FIRST_DAYS if first else MAX_AGE_DAYS)
    dated = [e for e in entries if e["published"]]
    keep = [e for e in entries if _recent(e["published"], since)] if dated else entries[: 5 if first else 30]
    return [{"id": f"feed:{src['id']}:{_id(e['guid'])}", "source": src["id"], "kind": src["kind"], "title": e["title"], "url": e["url"],
             "summary": e["summary"], "authors": e["authors"], "published": e["published"], "score": None, "tags": []} for e in keep]


# ---------------------------------------------------------------------- a page of links (no feed)

ANCHOR = re.compile(r"<a\b[^>]*?href=\"([^\"#?]+)\"[^>]*>(.*?)</a>", re.S | re.I)
HEADING = re.compile(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", re.S | re.I)
PARA = re.compile(r"<p\b[^>]*>(.*?)</p>", re.S | re.I)
ALT = re.compile(r"<img\b[^>]*?\balt=\"([^\"]{8,})\"", re.I)
GENERIC = re.compile(r"^(learn more|read more|read the (post|story|article|paper)|continue reading|more|see more|view all|.{0,7})$", re.I)


def page_links(text: str, base: str, pattern: str) -> list[tuple[str, str, str]]:
    """(url, title, summary) of the page's links to its posts: the address under `pattern` (one more path part at
    least). The title: a heading in a link, else an image's alt text, else the link's text; "Learn more" links count
    only for their address."""
    found: dict[str, dict[str, str]] = {}
    for href, inner in ANCHOR.findall(text):
        url = urljoin(base, href).rstrip("/")
        path = re.sub(r"^https?://[^/]+", "", url)
        if not path.startswith(pattern.rstrip("/") + "/") or len(path) <= len(pattern.rstrip("/")) + 1:
            continue
        r = found.setdefault(url, {"h": "", "alt": "", "text": "", "p": ""})
        for h in HEADING.findall(inner):  # (the longest: a "FEATURED" label can be a heading too)
            h = _clean(h, 300)
            if len(h) > len(r["h"]):
                r["h"] = h
        a = ALT.search(inner)
        if a and not r["alt"]:
            r["alt"] = _clean(a.group(1), 300)
        p = PARA.search(inner)
        if p and not r["p"]:
            r["p"] = _clean(p.group(1))
        t = _clean(HEADING.sub(" ", PARA.sub(" ", inner)), 300)
        # the shortest text of three words or more (a link's text can be the title and its summary; a label is one word)
        rank = lambda x: (len(x.split()) < 3, len(x))  # noqa: E731
        if not GENERIC.match(t) and (not r["text"] or rank(t) < rank(r["text"])):
            r["text"] = t
    out = []
    for url, r in found.items():
        slug = url.rsplit("/", 1)[-1]
        title = r["h"] or r["alt"] or r["text"] or slug.replace("-", " ").strip().capitalize()
        out.append((url, title, r["p"]))
    return out


async def fetch_page(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    links = page_links(await http_get(ctx, src["url"]), src["url"], src.get("pattern") or "/")
    return [{"id": f"page:{src['id']}:{_id(url)}", "source": src["id"], "kind": src["kind"], "title": title, "url": url, "summary": summary,
             "authors": [], "published": None, "score": None, "tags": [], "baseline": first} for url, title, summary in links]


# ---------------------------------------------------------------------- arXiv

async def fetch_arxiv(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """The newest submissions of the categories from the API; when the API refuses (it blocks some networks with a
    403, or is down), the day's announcements from the categories' RSS feeds."""
    try:
        return await _arxiv_api(ctx, src, first, now)
    except Exception as e:  # noqa: BLE001
        log.info("arXiv API failed (%s): the RSS feeds instead", e)
        try:
            return await _arxiv_rss(ctx, src)
        except Exception as e2:  # noqa: BLE001
            raise RuntimeError(f"arXiv: the API failed ({e}) and so did the RSS feeds ({e2})") from e2


def _arxiv_item(src: dict[str, Any], e: dict[str, Any], aid: str) -> dict[str, Any]:
    summary = re.sub(r"^arXiv:\S+\s+Announce Type:\s*\S+\s*(Abstract:\s*)?", "", e["summary"])
    return {"id": f"arxiv:{aid}", "source": src["id"], "kind": "paper", "title": e["title"], "url": f"https://arxiv.org/abs/{aid}",
            "summary": summary, "authors": e["authors"], "published": e["published"], "score": None, "tags": []}


async def _arxiv_rss(ctx: Any, src: dict[str, Any]) -> list[dict[str, Any]]:
    """The latest announcement of each category (new papers and cross-lists, not replacements); one feed per category
    (a combined feed times out)."""
    out: dict[str, dict[str, Any]] = {}
    errors = []
    for i, cat in enumerate(src.get("categories") or ["cs.LG"]):
        if i and ctx.extra.get("radar_http") is None:
            await asyncio.sleep(1)
        try:
            entries = parse_feed(await http_get(ctx, f"https://rss.arxiv.org/rss/{cat}"))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{cat}: {e}")
            continue
        for e in entries:
            if e.get("announce") and e["announce"] not in ("new", "cross"):
                continue
            m = re.search(r"abs/([^v\s]+?)(v(\d+))?$", e["url"]) or re.search(r"arXiv\.org:([^v\s]+?)(v(\d+))?$", e["guid"])
            if m:
                out.setdefault(m.group(1), _arxiv_item(src, e, m.group(1)))
    if errors and not out:
        raise RuntimeError("; ".join(errors))
    return list(out.values())


async def _arxiv_api(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """The newest submissions of the categories (newest first, until what is older than the last days)."""
    cats = src.get("categories") or ["cs.LG"]
    q = "+OR+".join(f"cat:{c}" for c in cats)
    since = now - dt.timedelta(days=FIRST_DAYS if first else 7)
    out: list[dict[str, Any]] = []
    for page in range(6):
        url = (f"https://export.arxiv.org/api/query?search_query={q}&sortBy=submittedDate&sortOrder=descending"
               f"&start={page * 500}&max_results=500")
        entries = parse_feed(await http_get(ctx, url))
        if not entries:
            break
        if page == 0 and first:
            # after a quiet stretch (weekends, holidays) the newest papers are older than the first days: their day still counts
            newest = max((e["published"] for e in entries if e["published"]), default=None)
            try:
                if newest:
                    since = min(since, dt.datetime.fromisoformat(newest.replace("Z", "+00:00")) - dt.timedelta(days=1))
            except ValueError:
                pass
        old = False
        for e in entries:
            m = re.search(r"abs/([^v\s]+?)(v(\d+))?$", e["guid"] or e["url"])
            if not m:
                continue
            if not _recent(e["published"], since):
                old = True
                continue
            out.append(_arxiv_item(src, e, m.group(1)))
        if old or len(entries) < 500:
            break
        if ctx.extra.get("radar_http") is None:
            await asyncio.sleep(3)  # arXiv asks for a pause between requests
    return out


# ---------------------------------------------------------------------- Hugging Face

async def fetch_hf_papers(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    out = []
    for back in range(FIRST_DAYS if first else 2):
        day = (now - dt.timedelta(days=back)).date().isoformat()
        for p in json.loads(await http_get(ctx, f"https://huggingface.co/api/daily_papers?date={day}&limit=100")) or []:
            paper = p.get("paper") or {}
            aid = paper.get("id") or ""
            if not aid:
                continue
            org = (p.get("organization") or paper.get("organization") or {})
            out.append({"id": f"hf-paper:{aid}", "source": src["id"], "kind": "paper", "title": _clean(p.get("title") or paper.get("title"), 300),
                        "url": f"https://huggingface.co/papers/{aid}", "summary": _clean(p.get("summary") or paper.get("summary")),
                        "authors": [a.get("name") for a in paper.get("authors") or [] if a.get("name")][:8],
                        "published": _iso(paper.get("publishedAt") or p.get("publishedAt")), "score": paper.get("upvotes"),
                        "tags": [t for t in [org.get("fullname") or org.get("name")] if t],
                        "extra": {"arxiv": f"https://arxiv.org/abs/{aid}", "comments": p.get("numComments")}})
    return out


async def fetch_hf_trending(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """What newly entered the trending list (the first time it is seen there)."""
    what = {"hf_models": "models", "hf_datasets": "datasets", "hf_spaces": "spaces"}[src["type"]]
    rows = json.loads(await http_get(ctx, f"https://huggingface.co/api/{what}?sort=trendingScore&limit={int(src.get('limit') or 30)}")) or []
    out = []
    for r in rows:
        name = r.get("id") or r.get("modelId")
        if not name:
            continue
        path = {"models": "", "datasets": "datasets/", "spaces": "spaces/"}[what]
        tags = [t for t in (r.get("tags") or []) if ":" not in t][:10]
        bits = [x for x in (r.get("pipeline_tag"), r.get("library_name"), r.get("sdk")) if x]
        out.append({"id": f"hf-{what[:-1]}:{name}", "source": src["id"], "kind": src["kind"], "title": name, "url": f"https://huggingface.co/{path}{name}",
                    "summary": _clean(" · ".join(bits + tags) + (f" — {r['cardData']['title']}" if (r.get("cardData") or {}).get("title") else "")),
                    "authors": [name.split("/")[0]] if "/" in name else [], "published": _iso(r.get("createdAt")),
                    "score": r.get("likes"), "tags": tags, "extra": {"downloads": r.get("downloads"), "trending": r.get("trendingScore")}})
    return out


# ---------------------------------------------------------------------- GitHub

RELEASES = """repository(owner: %s, name: %s) { nameWithOwner releases(first: 3, orderBy: {field: CREATED_AT, direction: DESC}) {
  nodes { name tagName url publishedAt isPrerelease isDraft description } } }"""
NEW_REPOS = """query($q: String!) { search(type: REPOSITORY, query: $q, first: 20) { nodes { ... on Repository {
  nameWithOwner url description stargazerCount createdAt primaryLanguage { name } } } } }"""


def _gql(ctx: Any):
    from ..github_hub import _hooks

    return _hooks(ctx)[0]


async def fetch_gh_releases(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """The newest release of each repository (one per repository and fetch, so nightly builds do not flood)."""
    repos = src.get("repos") or []
    if not repos:
        return []
    parts = [f"r{i}: " + RELEASES % (json.dumps(r.split("/")[0]), json.dumps(r.split("/")[1])) for i, r in enumerate(repos)]
    d = await asyncio.to_thread(_gql(ctx), "query { " + "\n".join(parts) + " }", {})
    since = now - dt.timedelta(days=FIRST_DAYS * 2 if first else MAX_AGE_DAYS)
    out = []
    for i, repo in enumerate(repos):
        node = (d or {}).get(f"r{i}") or {}
        rels = [r for r in ((node.get("releases") or {}).get("nodes") or []) if r and not r.get("isDraft")]
        rels = [r for r in rels if _recent(_iso(r.get("publishedAt")), since)]
        if not rels:
            continue
        r = rels[0]
        name = node.get("nameWithOwner") or repo
        title = f"{name} {r.get('tagName')}" + (f" — {r['name']}" if r.get("name") and r["name"] != r.get("tagName") else "")
        out.append({"id": f"gh-release:{name}@{r.get('tagName')}", "source": src["id"], "kind": "release", "title": _clean(title, 300),
                    "url": r.get("url"), "summary": _clean(r.get("description"), 2000), "authors": [], "published": _iso(r.get("publishedAt")),
                    "score": None, "tags": ["pre-release"] if r.get("isPrerelease") else []})
    return out


async def fetch_gh_new(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """Repositories created in the last weeks that already have many stars, by topic."""
    topics = src.get("topics") or []
    if not topics:
        return []
    after = (now - dt.timedelta(days=21)).date().isoformat()
    out: dict[str, dict[str, Any]] = {}
    for t in topics:  # (one search per request: several in one take GitHub too long)
        q = f"topic:{t} created:>={after} stars:>={int(src.get('min_stars') or 300)} sort:stars"
        d = await asyncio.to_thread(_gql(ctx), NEW_REPOS, {"q": q})
        for n in ((d or {}).get("search") or {}).get("nodes") or []:
            if not n or not n.get("nameWithOwner") or n["nameWithOwner"] in out:
                continue
            tags = [t]
            lang = (n.get("primaryLanguage") or {}).get("name")
            out[n["nameWithOwner"]] = {"id": f"gh-repo:{n['nameWithOwner']}", "source": src["id"], "kind": "repo", "title": n["nameWithOwner"],
                                       "url": n.get("url"), "summary": _clean(n.get("description")), "authors": [n["nameWithOwner"].split("/")[0]],
                                       "published": _iso(n.get("createdAt")), "score": n.get("stargazerCount"),
                                       "tags": ([lang] if lang else []) + tags}
    return list(out.values())


# ---------------------------------------------------------------------- Hacker News

async def fetch_hn(ctx: Any, src: dict[str, Any], first: bool, now: dt.datetime) -> list[dict[str, Any]]:
    """Front-page stories of the last two days about AI (by their title), with enough points."""
    after = int((now - dt.timedelta(days=2)).timestamp())
    url = (f"https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=200"
           f"&numericFilters=created_at_i>{after},points>={int(src.get('min_points') or 80)}")
    out = []
    for h in (json.loads(await http_get(ctx, url)) or {}).get("hits") or []:
        title = h.get("title") or ""
        if not title or not AI_WORDS.search(title):
            continue
        hn = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        out.append({"id": f"hn:{h.get('objectID')}", "source": src["id"], "kind": "community", "title": _clean(title, 300), "url": h.get("url") or hn,
                    "summary": "", "authors": [h["author"]] if h.get("author") else [], "published": _iso(h.get("created_at")),
                    "score": h.get("points"), "tags": [], "extra": {"discussion": hn, "comments": h.get("num_comments")}})
    return out


FETCHERS = {"rss": fetch_rss, "page": fetch_page, "arxiv": fetch_arxiv, "hf_papers": fetch_hf_papers, "hf_models": fetch_hf_trending,
            "hf_datasets": fetch_hf_trending, "hf_spaces": fetch_hf_trending, "gh_releases": fetch_gh_releases, "gh_new": fetch_gh_new,
            "hn": fetch_hn}
