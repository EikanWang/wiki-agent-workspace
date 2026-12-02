"""What is new in AI Radar, judged as Repo Insights judges it: what each daily digest is about (techniques, model
families, architectures, datasets, benchmarks, tools, ideas — each with what it is; kept per digest text) makes the
term registry of a period; a digest or a report marks the new things "🆕 **name**", the names already known lose
the mark, and the model checks the rest against the registry (repeat, extension "➕", duplicate or new)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from typing import Any

from ..errors import ApiError
from ..insights import llm, registry
from ..insights import pipeline as pl
from ..insights import store as ins
from . import settings as st
from . import store

log = logging.getLogger("waw.radar")
SUBJECT = "AI / deep learning (AI Radar)"  # what the registry check says the texts are about
KNOWN_CHARS = 10_000  # the known names a prompt lists (the rest is checked in code: `ins.unmark`)
CONCURRENCY = 4

NEW_RULE = """- Only first appearances count as new: a new technique or method, architecture, training or inference recipe,
  model family, dataset, benchmark, kind of tool or system, named concept or idea. Not new: a further paper on a known
  technique, a new version or size of a known model or tool (unless it brings a genuinely new capability), routine
  releases, fixes, rankings. Start the bullet about a new thing with "🆕 " and bold its name, e.g.
  "🆕 **Lookahead speculative decoding** (new technique): …". Name it as specifically as you can (the method, not the
  field), so it can be recognised when it comes up again."""

DESCRIBE = """List the things the AI Radar text below is about that a reader could later ask "is this new?": techniques
and methods, architectures, training / inference recipes, model families and models, datasets, benchmarks, tools,
libraries and systems, named concepts and ideas. The most specific ones, no people, no companies alone. For each: its
name as written (at most 8 words), other spellings or short forms used for it, its kind, its area (e.g. LLM
reasoning, video generation, inference kernels, RL post-training), and one sentence on what it is.
Answer with ONLY a JSON object: {"terms": [{"name": "…", "aliases": ["…"], "kind": "technique|architecture|model|dataset|benchmark|tool|concept|other",
"area": "…", "what": "…"}]}

Text:
"""


def _hash(*parts: str) -> str:
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:16]


def who(ctx: Any) -> dict[str, Any]:
    return st.load(ctx)["llm"]


def _terms_file(ctx: Any, day: str):
    return st.data_dir(ctx) / "terms" / f"{day}.json"


def cached(ctx: Any, day: str, text: str) -> dict[str, Any] | None:
    """What `day_terms` kept for this digest text ({"terms": names, "entries": described terms}), if unchanged since."""
    try:
        hit = json.loads(_terms_file(ctx, day).read_text())
    except (OSError, ValueError):
        return None
    return hit if isinstance(hit, dict) and hit.get("hash") == _hash(DESCRIBE, text) else None


async def day_terms(ctx: Any, day: str, text: str) -> dict[str, Any]:
    """What one daily digest is about (kept per digest text)."""
    hit = cached(ctx, day, text)
    if hit is not None:
        return hit
    try:
        raw = await llm.complete(ctx, "AI Radar terms", DESCRIBE + text[:200_000], as_json=True, cfg=who(ctx))
        got = json.loads(raw[raw.index("{"):raw.rindex("}") + 1]).get("terms") or []
    except (ValueError, AttributeError):
        got = []
    entries = registry.entries_of(got)
    out = {"hash": _hash(DESCRIBE, text), "terms": list(dict.fromkeys(ins.new_names(text) + [n for e in entries for n in (e["name"], *e["aliases"])])),
           "entries": entries}
    p = _terms_file(ctx, day)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return out


def _dailies(ctx: Any, lo: str, hi: str) -> list[dict[str, Any]]:
    """The daily digests from `lo` to `hi` (with their text), oldest first."""
    out = []
    for d in sorted(store.digests(ctx, "daily"), key=lambda x: x["day"]):
        if lo <= d["day"] <= hi:
            full = store.digest(ctx, "daily", d["day"])
            if full and full["text"].strip():
                out.append(full)
    return out


async def baseline(ctx: Any, lo: str, hi: str, j: dict[str, Any] | None = None) -> tuple[list[str], int, set[str], list[dict[str, Any]]]:
    """What the daily digests from `lo` to `hi` are about: the names for a prompt (the most mentioned first, the most
    recent among equals, at most KNOWN_CHARS), how many days had a digest, every name's match key, and the registry.
    A digest not described yet is described now (once)."""
    rows = _dailies(ctx, lo, hi)
    sem = asyncio.Semaphore(CONCURRENCY)
    todo = [r for r in rows if cached(ctx, r["day"], r["text"]) is None]
    if todo:
        pl.step(j, f"what is known: reading what {len(todo)} earlier daily digest(s) are about")

    async def one(r: dict[str, Any]) -> dict[str, Any]:
        async with sem:
            try:
                return await day_terms(ctx, r["day"], r["text"])
            except ApiError as e:  # a digest that cannot be described counts with the names it marked new
                log.warning("radar: describing %s failed: %s", r["day"], e.message)
                return {"terms": ins.new_names(r["text"]), "entries": []}
    got = await asyncio.gather(*(one(r) for r in rows))
    counts: dict[str, list[Any]] = {}
    keys: set[str] = set()
    days = []
    for i, (r, t) in enumerate(zip(rows, got, strict=True)):
        flagged = ins.new_names(r["text"])
        for name in dict.fromkeys(list(t.get("terms") or []) + flagged):
            k = ins.new_key(name)
            keys.add(ins.match_key(name))
            if k in counts:
                counts[k][1] += 1
                counts[k][2] = i
            else:
                counts[k] = [name, 1, i]
        days.append((r["day"], (t.get("entries") or []) + registry.entries_of(flagged)))
    names, size = [], 0
    for name, _, _ in sorted(counts.values(), key=lambda x: (-x[1], -x[2])):
        size += len(name) + 2
        if size > KNOWN_CHARS:
            break
        names.append(name)
    return names, len(rows), keys, registry.build(days)


def known_note(names: list[str], label: str, days: int) -> str:
    """The prompt's note of what is already known (so it is not marked new)."""
    if not days:
        return ""
    return (f"What is new is judged against {label} ({days} day(s) with a digest). These techniques, models, datasets, tools "
            "and ideas already came up there, so they are known, not new (unless the material shows something genuinely new "
            "about them — then it is new as that new thing): " + ("; ".join(names) if names else "(nothing)"))


async def judge(ctx: Any, text: str, keys: set[str], reg: list[dict[str, Any]], what: str, label: str,
                j: dict[str, Any] | None = None) -> tuple[str, dict[str, Any], list[str]]:
    """The text's new things against what is known: the names known lose their mark, then the model check of the rest
    (repeat / duplicate: unmarked; extension: "➕"). Returns the text, the check and the names unmarked by name."""
    text, dropped = ins.unmark(text, keys)
    chk: dict[str, Any] = {}
    if reg and ins.new_names(text):
        pl.step(j, f"checking what {what} marks as new against {len(reg)} known thing(s)")
        try:
            text, chk = await registry.check(ctx, SUBJECT, text, reg, what, label, CONCURRENCY, task="AI Radar check", cfg=who(ctx))
        except ApiError as e:
            log.warning("radar: the new-things check of %s failed: %s", what, e.message)
    return text, chk, dropped
