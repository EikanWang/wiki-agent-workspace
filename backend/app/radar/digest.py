"""AI Radar's work: fetching every source (the new items of the day), the daily and weekly digests (written by the model
for the user's interests, with the day's topics), and the topics' trend (new, rising, fading) across the digests."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import re
from typing import Any

from ..insights import llm
from ..insights import pipeline as pl
from . import settings as st
from . import sources as src_
from . import store

log = logging.getLogger("waw.radar")
KIND_TITLES = {"paper": "Papers", "model": "Models", "dataset": "Datasets", "space": "Spaces (demos)", "release": "Releases",
               "repo": "New repositories", "blog": "Labs & blogs", "community": "Community"}
ARXIV_TITLES_MAX = 1500  # arXiv papers go to the digest by title (there are hundreds a day); at most this many


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def monday(day: str) -> str:
    d = dt.date.fromisoformat(day)
    return (d - dt.timedelta(days=d.weekday())).isoformat()


# ---------------------------------------------------------------------- fetching

async def fetch_all(ctx: Any, j: dict[str, Any] | None = None, only: list[str] | None = None) -> dict[str, Any]:
    """Every enabled source (or `only` these), a few at a time; the new items go to today's file."""
    cfg = st.load(ctx)
    day = store.today(ctx)
    srcs = [s for s in cfg["sources"] if (s["id"] in only if only else s["enabled"])]
    state = store.source_state(ctx)
    now = _now()
    sem = asyncio.Semaphore(6)
    counts: dict[str, Any] = {}

    async def one(s: dict[str, Any]) -> None:
        fn = src_.FETCHERS.get(s["type"])
        if fn is None:
            return
        first = not (state.get(s["id"]) or {}).get("ok_at")
        async with sem:
            try:
                got = await fn(ctx, s, first, now)
            except Exception as exc:  # noqa: BLE001 - one source failing does not stop the others
                msg = getattr(exc, "message", None) or f"{exc.__class__.__name__}: {exc}"
                log.warning("radar source %s failed: %s", s["id"], msg)
                store.put_source_state(ctx, s["id"], {"at": now.isoformat(), "error": msg[:500]})
                counts[s["id"]] = {"error": msg[:500]}
                pl.step(j, f"{s['name']}: failed ({msg[:120]})")
                return
        base = [x["id"] for x in got if x.pop("baseline", False)]
        if base:
            store.mark_seen(ctx, base, day)
        new = store.add_items(ctx, day, [x for x in got if x["id"] not in set(base)])
        store.put_source_state(ctx, s["id"], {"at": now.isoformat(), "ok_at": now.isoformat(), "error": None, "new": len(new), "total": len(got)})
        counts[s["id"]] = {"new": len(new), "total": len(got)}
        pl.step(j, f"{s['name']}: {len(new)} new of {len(got)}")

    await asyncio.gather(*(one(s) for s in srcs))
    return {"day": day, "sources": counts, "new": sum(c.get("new", 0) for c in counts.values())}


# ---------------------------------------------------------------------- the prompts

def _line(it: dict[str, Any], summary: int = 500) -> str:
    bits = [it.get("source") or ""]
    if it.get("score") is not None:
        bits.append({"paper": "upvotes", "model": "likes", "dataset": "likes", "space": "likes", "repo": "stars", "community": "points"}.get(it["kind"], "score")
                    + f" {it['score']}")
    if it.get("tags"):
        bits.append(", ".join(str(t) for t in it["tags"][:5]))
    out = f"- [{it['id']}] {it['title']} <{it['url']}> ({'; '.join(b for b in bits if b)})"
    extra = it.get("extra") or {}
    if extra.get("discussion"):
        out += f" discussion <{extra['discussion']}>"
    if it.get("summary") and summary:
        s = it["summary"] if len(it["summary"]) <= summary else it["summary"][: summary - 1] + "…"
        out += f"\n  {s}"
    return out


def known_topics(ctx: Any, before: str, days: int = 60) -> dict[str, int]:
    """The topics of the daily digests of the days before `before` (name → on how many days), most frequent first."""
    lo = (dt.date.fromisoformat(before) - dt.timedelta(days=days)).isoformat()
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for d in store.digests(ctx, "daily"):
        if lo <= d["day"] < before:
            for t in d["topics"]:
                k = norm(t.get("name") or "")
                if k:
                    names.setdefault(k, t["name"])
                    counts[k] = counts.get(k, 0) + 1
    return {names[k]: n for k, n in sorted(counts.items(), key=lambda kv: -kv[1])}


def norm(name: str) -> str:
    return " ".join(re.sub(r"[^\w+#.\- ]", " ", name.lower()).split())


def _feedback(ctx: Any) -> str:
    m = store.marks(ctx)
    star = sorted((v for v in m.values() if v.get("star")), key=lambda v: -(v.get("at") or 0))[:30]
    hid = sorted((v for v in m.values() if v.get("hidden")), key=lambda v: -(v.get("at") or 0))[:30]
    out = []
    if star:
        out.append("The user starred these earlier (more like them is welcome):\n" + "\n".join(f"- {v.get('title')}" for v in star))
    if hid:
        out.append("The user marked these as not interesting (rank such things lower, leave them out unless important):\n"
                   + "\n".join(f"- {v.get('title')}" for v in hid))
    return "\n\n".join(out)


TOPICS_JSON = ("After the digest, add a fenced ```json block (the app reads it and removes it from what is shown): "
               '{"topics": [{"name": "…", "new": true|false, "items": ["item id", …]}], "top": ["item id", …]} — topics: the 5–25 themes '
               "of the day (a technique, a model family, a problem, a kind of tool: e.g. \"speculative decoding\", \"FP4 training\", "
               "\"video diffusion\", \"Qwen models\"), each with the ids of its items; reuse the exact name of a known topic when it "
               "is the same theme; new: true only for a theme no known topic covers. top: the ids of the top stories, in order.")


def daily_prompt(ctx: Any, day: str, its: list[dict[str, Any]]) -> str:
    cfg = st.load(ctx)
    names = {s["id"]: s["name"] for s in cfg["sources"]}
    hidden = {k for k, v in store.marks(ctx).items() if v.get("hidden")}
    its = [{**x, "source": names.get(x.get("source"), x.get("source"))} for x in its if x["id"] not in hidden]
    arxiv = [x for x in its if x["id"].startswith("arxiv:")]
    rest = [x for x in its if not x["id"].startswith("arxiv:")]
    hf_ids = {x["id"].split(":", 1)[1] for x in rest if x["id"].startswith("hf-paper:")}
    arxiv = [x for x in arxiv if x["id"].split(":", 1)[1] not in hf_ids][:ARXIV_TITLES_MAX]
    known = known_topics(ctx, day)
    parts = [
        f"You write the daily AI Radar digest for {day}: what is new in AI / deep learning, for a reader who wants to stay current. "
        f"The reader's interests:\n{cfg['interests']}",
        "Below are the new items of the day from the sources the app watches, one per line as `[id] title <url> (source; signals)` "
        "with a summary under most. Signals: upvotes on Hugging Face Daily Papers (the community's pick of the day's papers), "
        "likes for models / datasets (newly trending on Hugging Face), stars for repositories, points on Hacker News.",
    ]
    fb = _feedback(ctx)
    if fb:
        parts.append(fb)
    if known:
        parts.append("Known topics (from the digests of the last weeks, with on how many days they came up): "
                     + "; ".join(f"{k} ({n})" for k, n in list(known.items())[:300]))
    by_kind: dict[str, list[dict[str, Any]]] = {}
    for x in rest:
        by_kind.setdefault(x["kind"], []).append(x)
    for k, rows in by_kind.items():
        rows.sort(key=lambda x: -(x.get("score") or 0))
        parts.append(f"### {KIND_TITLES.get(k, k)} ({len(rows)})\n" + "\n".join(_line(x, 0 if k == "release" and len(rows) > 30 else 600) for x in rows))
    if arxiv:
        parts.append(f"### New arXiv papers, by title only ({len(arxiv)}; pick the notable ones yourself)\n"
                     + "\n".join(f"- [{x['id']}] {x['title']} <{x['url']}>" for x in arxiv))
    parts.append(
        "Write the digest in Markdown:\n"
        f"# AI Radar — {day}\n"
        "- One paragraph \"In short\": the 3–5 things that matter most today.\n"
        "- `## Top stories`: the 5–10 most important things for this reader. Group what belongs together (a paper, its model, "
        "its blog post, its Hacker News thread) into one story. Each: a bold title, two or three sentences on what it is and why it "
        "matters, then its links as [source](url).\n"
        "- Then one section per area that has something worth it (e.g. `## Papers`, `## Models & datasets`, `## Releases & tools`, "
        "`## From the labs`, `## Community`): short bullets, each with its link. Notable arXiv papers go under Papers.\n"
        "- `## 🆕 New topics`: the themes that appear today for the first time (none of the known topics), one bullet each with what "
        "it is and its links; leave the section out when there is none.\n"
        "Leave out what is minor, routine (small patch releases, minor updates) or off-topic for the reader. Use only the links given "
        "above; never invent one. Prefer the paper's Hugging Face page when it has one.\n" + TOPICS_JSON)
    return "\n\n".join(parts)


JSON_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```\s*$", re.S)


def split_meta(text: str) -> tuple[str, dict[str, Any]]:
    """The digest without its trailing ```json block, and that block (topics, top)."""
    m = JSON_BLOCK.search(text.strip())
    if not m:
        return text.strip(), {}
    try:
        meta = json.loads(m.group(1))
    except ValueError:
        return text.strip(), {}
    return text.strip()[: m.start()].rstrip(), meta if isinstance(meta, dict) else {}


def _topics(meta: dict[str, Any], ids: set[str]) -> list[dict[str, Any]]:
    out, seen = [], set()
    for t in meta.get("topics") or []:
        if not isinstance(t, dict) or not str(t.get("name") or "").strip():
            continue
        name = str(t["name"]).strip()[:80]
        if norm(name) in seen:
            continue
        seen.add(norm(name))
        out.append({"name": name, "new": bool(t.get("new")), "items": [str(i) for i in t.get("items") or [] if str(i) in ids][:50]})
    return out[:40]


def _who(ctx: Any) -> dict[str, Any]:
    return st.load(ctx)["llm"]


async def make_daily(ctx: Any, day: str, j: dict[str, Any] | None = None) -> dict[str, Any]:
    its = store.items(ctx, day)
    if not its:
        raise_empty(day)
    pl.step(j, f"writing the digest of {day} ({len(its)} items)")
    out = await llm.complete(ctx, "AI Radar daily digest", daily_prompt(ctx, day, its), cfg=_who(ctx))
    text, meta = split_meta(out)
    ids = {x["id"] for x in its}
    topics = _topics(meta, ids)
    known = {norm(k) for k in known_topics(ctx, day)}
    for t in topics:  # "new" is what no earlier digest had (whatever the model said)
        t["new"] = norm(t["name"]) not in known
    store.save_digest(ctx, "daily", day, text, {"items": len(its), "topics": topics, "top": [str(i) for i in meta.get("top") or [] if str(i) in ids][:20],
                                               "llm": _who(ctx)})
    return {"day": day, "topics": len(topics)}


def raise_empty(day: str) -> None:
    from ..errors import ApiError

    raise ApiError(409, "NO_ITEMS", f"nothing was fetched on {day} (fetch first)")


def weekly_prompt(ctx: Any, week: str, dailies: list[dict[str, Any]]) -> str:
    cfg = st.load(ctx)
    end = (dt.date.fromisoformat(week) + dt.timedelta(days=6)).isoformat()
    tr = trends(ctx, end)
    star = [v for v in store.marks(ctx).values() if v.get("star") and week <= (v.get("day") or "") <= end]
    parts = [f"You write the weekly AI Radar digest for the week {week} – {end}: what happened in AI / deep learning that week, for a "
             f"reader who wants to stay current. The reader's interests:\n{cfg['interests']}",
             "The daily digests of the week (made from papers, models, datasets, releases, new repositories, lab blogs and Hacker News):"]
    room = 300_000 // max(1, len(dailies))
    parts += [f"<<<DAILY {d['day']}\n{d['text'][:room]}\nDAILY>>>" for d in dailies]
    if tr["topics"]:
        def fmt(rows: list[dict[str, Any]]) -> str:
            return "; ".join(f"{t['name']} ({t['last']} days this week, {t['prev']} the week before)" for t in rows[:25]) or "none"
        parts.append("Topics by the digests' counts: new this week: " + fmt([t for t in tr["topics"] if t["status"] == "new"])
                     + "\nrising: " + fmt([t for t in tr["topics"] if t["status"] == "rising"])
                     + "\nfading: " + fmt([t for t in tr["topics"] if t["status"] == "fading"]))
    if star:
        parts.append("The user starred these this week:\n" + "\n".join(f"- {v.get('title')} <{v.get('url')}>" for v in star[:40]))
    parts.append(
        "Write the weekly digest in Markdown:\n"
        f"# AI Radar — week of {week}\n"
        "- `## The week in brief`: one paragraph on what defined the week.\n"
        "- `## Top stories`: the 5–10 most important things of the week, each with two or three sentences and its links.\n"
        "- `## Trends`: 🆕 new this week, 📈 rising, 📉 fading — one bullet each with a few words on why (use the counts above).\n"
        "- One section per area that had something worth it (papers, models & datasets, releases & tools, labs, community).\n"
        "- `## Worth reading in full`: the 3–5 papers or posts most worth a deep read, and why.\n"
        "Use only links from the daily digests; never invent one.")
    return "\n\n".join(parts)


async def make_weekly(ctx: Any, week: str, j: dict[str, Any] | None = None) -> dict[str, Any]:
    from ..errors import ApiError

    week = monday(week)
    days = [(dt.date.fromisoformat(week) + dt.timedelta(days=i)).isoformat() for i in range(7)]
    dailies = [d for d in (store.digest(ctx, "daily", x) for x in days) if d]
    if not dailies:
        raise ApiError(409, "NO_DIGESTS", f"no daily digest in the week of {week} yet")
    pl.step(j, f"writing the digest of the week of {week} (from {len(dailies)} daily digests)")
    out = await llm.complete(ctx, "AI Radar weekly digest", weekly_prompt(ctx, week, dailies), cfg=_who(ctx))
    text, _ = split_meta(out)
    store.save_digest(ctx, "weekly", week, text, {"items": sum(int(d.get("items") or 0) for d in dailies), "days": [d["day"] for d in dailies],
                                                 "topics": [], "llm": _who(ctx)})
    return {"week": week}


async def run(ctx: Any, j: dict[str, Any], fetch: bool = True, daily: str | None = None, weekly: str | None = None) -> dict[str, Any]:
    """Fetch, then the day's digest (and the week's): what the schedule and "Fetch & digest" do."""
    out: dict[str, Any] = {}
    if fetch:
        pl.step(j, "fetching the sources")
        out["fetch"] = await fetch_all(ctx, j)
        daily = daily or out["fetch"]["day"]
    if daily and store.items(ctx, daily):
        out["daily"] = await make_daily(ctx, daily, j)
    if weekly:
        out["weekly"] = await make_weekly(ctx, weekly, j)
    return out


# ---------------------------------------------------------------------- trends

def trends(ctx: Any, until: str | None = None, weeks: int = 8) -> dict[str, Any]:
    """Every topic of the daily digests: on how many days of each of the last `weeks` weeks (7-day windows ending on
    `until`) it came up, its first day, and whether it is new (first seen in the last 7 days), rising, fading or steady."""
    until = until or store.today(ctx)
    end = dt.date.fromisoformat(until)
    starts = [(end - dt.timedelta(days=7 * (weeks - i) - 1)) for i in range(weeks)]
    rows: dict[str, dict[str, Any]] = {}
    for d in sorted(store.digests(ctx, "daily"), key=lambda x: x["day"]):
        if d["day"] > until:
            continue
        day = dt.date.fromisoformat(d["day"])
        for t in d["topics"]:
            k = norm(t.get("name") or "")
            if not k:
                continue
            r = rows.setdefault(k, {"name": t["name"], "first": d["day"], "counts": [0] * weeks, "days": [], "items": 0})
            r["last_day"] = d["day"]
            r["days"].append(d["day"])
            r["items"] += len(t.get("items") or [])
            idx = (day - starts[0]).days // 7
            if 0 <= idx < weeks:
                r["counts"][idx] += 1
    out = []
    for r in rows.values():
        last, prev = r["counts"][-1], r["counts"][-2] if weeks > 1 else 0
        older = sum(1 for x in r["days"] if dt.date.fromisoformat(x) < starts[-1])
        if last and not older:
            status = "new"
        elif last >= 2 and last >= prev * 1.5 + 1:
            status = "rising"
        elif prev >= 2 and last * 2 <= prev:
            status = "fading"
        else:
            status = "steady"
        out.append({**{k: v for k, v in r.items() if k != "days"}, "total": len(r["days"]), "last": last, "prev": prev, "status": status})
    order = {"new": 0, "rising": 1, "steady": 2, "fading": 3}
    out.sort(key=lambda r: (order[r["status"]], -r["last"], -r["total"], r["name"].lower()))
    return {"until": until, "weeks": [s.isoformat() for s in starts], "topics": out}
