"""AI Radar's reports: what a week, a month, a quarter, a year or any dates brought — the technical trends (new,
rising, fading, and why), the creative ideas, the genuinely new things and what is worth reading in full — written
from the period's daily digests, its new things judged against everything before the period (as Repo Insights does).
Made on demand ("New report") or on a schedule (settings `schedule.reports`).

Files (in the radar's `data_dir`): reports/<id>.md (the report) and reports/<id>.json (what it is: period, focus,
status, new things, facts)."""

from __future__ import annotations

import datetime as dt
import json
import os
import time
from typing import Any

from ..errors import ApiError
from ..insights import agents, llm, registry
from ..insights import pipeline as pl
from ..insights import store as ins
from . import digest as dg
from . import news
from . import settings as st
from . import store

REPO = "AI Radar"  # the jobs' "repository"
PERIODS = ("week", "month", "quarter", "year", "custom")
ROOM = 250_000  # the characters of digests one request reads; a longer period is condensed month by month first


def _dir(ctx: Any):
    p = st.data_dir(ctx) / "reports"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _write(ctx: Any, meta: dict[str, Any]) -> None:
    p = _dir(ctx) / f"{meta['id']}.json"
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def _live(m: dict[str, Any]) -> dict[str, Any]:
    j = pl.job(m.get("job_id") or "")
    if m.get("status") == "running":
        if j:
            return {**m, "step": j["step"], "status": j["status"]}
        return {**m, "status": "interrupted"}
    return m


def reports(ctx: Any) -> list[dict[str, Any]]:
    """Every report (without its text), newest period first."""
    out = []
    for p in _dir(ctx).glob("*.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and m.get("id"):
            out.append(_live(m))
    return sorted(out, key=lambda m: (m.get("until") or "", m.get("created_at") or ""), reverse=True)


def report(ctx: Any, rid: str) -> dict[str, Any] | None:
    if not rid.replace("-", "").isalnum():
        return None
    try:
        m = json.loads((_dir(ctx) / f"{rid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        text = (_dir(ctx) / f"{rid}.md").read_text(encoding="utf-8")
    except OSError:
        text = ""
    return {**_live(m), "text": text}


def delete(ctx: Any, rid: str) -> bool:
    if report(ctx, rid) is None:
        return False
    for suf in (".json", ".md"):
        (_dir(ctx) / f"{rid}{suf}").unlink(missing_ok=True)
    return True


def find(ctx: Any, kind: str, since: str) -> dict[str, Any] | None:
    """The scheduled report of a period (done or still running), if there is one."""
    return next((m for m in reports(ctx) if m.get("kind") == kind and m.get("since") == since and m.get("scheduled")
                 and m.get("status") in ("done", "running")), None)


def period(ctx: Any, kind: str, value: str | None = None, since: str | None = None, until: str | None = None) -> tuple[str, str, str]:
    """(since, until, label) of a period; one still going ends today (the radar's day)."""
    if kind not in PERIODS:
        raise ApiError(400, "INVALID_PERIOD", "week, month, quarter, year or custom")
    today = store.today(ctx)
    if kind != "custom" and not value:
        t = dt.date.fromisoformat(today)
        value = {"week": today, "month": t.strftime("%Y-%m"), "quarter": f"{t.year}-Q{(t.month - 1) // 3 + 1}", "year": str(t.year)}[kind]
    a, b, label, _ = pl.calendar_period(kind, value, since, until, now=dt.date.fromisoformat(today))
    return a, b, label


def previous(kind: str, today: str) -> str:
    """The value of the latest period of the kind that has ended by `today`."""
    t = dt.date.fromisoformat(today)
    if kind == "week":
        return (t - dt.timedelta(days=t.weekday() + 7)).isoformat()
    if kind == "month":
        return (t.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    if kind == "quarter":
        q = (t.month - 1) // 3  # the quarter before (0: the last of the year before)
        return f"{t.year - 1}-Q4" if q == 0 else f"{t.year}-Q{q}"
    return str(t.year - 1)


def _topic_trend(rows: list[dict[str, Any]], before: list[dict[str, Any]]) -> str:
    """The topics of the period's digests against an as long stretch before it (on how many days each came up)."""
    def counts(rs: list[dict[str, Any]]) -> dict[str, list[Any]]:
        out: dict[str, list[Any]] = {}
        for r in rs:
            for t in r.get("topics") or []:
                k = dg.norm(t.get("name") or "")
                if k:
                    out.setdefault(k, [t["name"], 0])[1] += 1
        return out
    now, then = counts(rows), counts(before)
    if not now:
        return ""
    new = [v for k, v in now.items() if k not in then]
    rising = [(v, then[k][1]) for k, v in now.items() if k in then and v[1] >= then[k][1] * 1.5 + 1]
    fading = [(v, now.get(k, [None, 0])[1]) for k, v in then.items() if v[1] >= 2 and now.get(k, [None, 0])[1] * 2 <= v[1]]

    def fmt(xs: list[str]) -> str:
        return "; ".join(xs[:30]) or "none"
    return ("The digests' topics (on how many days each came up in the period, and in an as long stretch before it):\n"
            f"- first seen in the period: {fmt([f'{n} ({c})' for n, c in sorted(new, key=lambda v: -v[1])])}\n"
            f"- rising: {fmt([f'{v[0]} ({v[1]}, before {b})' for v, b in sorted(rising, key=lambda x: -x[0][1])])}\n"
            f"- fading: {fmt([f'{v[0]} ({n}, before {v[1]})' for v, n in sorted(fading, key=lambda x: -x[0][1])])}")


def prompt(ctx: Any, label: str, since: str, until: str, focus: str, ndigests: int, trend: str, known: str, star: list[dict[str, Any]]) -> str:
    cfg = st.load(ctx)
    parts = [f"You write the AI Radar report of {label} ({since} – {until}): the technical trends and the creative ideas in AI / deep "
             "learning over the period, for a reader who follows the field and wants the big picture, not the details. "
             f"The reader's interests:\n{cfg['interests']}",
             f"The material is the period's daily digests ({ndigests}; each lists only what was new that day), or notes condensed "
             "from them month by month."]
    if focus:
        parts.append(f"The reader asks this report to focus on: {focus}")
    if trend:
        parts.append(trend)
    if star:
        parts.append("The reader starred these in the period:\n" + "\n".join(f"- {v.get('title')} <{v.get('url')}>" for v in star[:40]))
    if known:
        parts.append(known)
    parts.append(
        "Write the report in Markdown, short (a page or two) — synthesis, not a list of everything:\n"
        f"# AI Radar — {label}: <the period's main theme, in a few words>\n"
        "- One paragraph \"In short\": what defined the period technically (3–5 sentences).\n"
        "- `## 📈 Technical trends`: 3–8 bullets, each a direction the field moved in (not a single paper): \"🆕 new\", \"📈 rising\" or "
        "\"📉 fading\", the trend in bold, then why — the evidence (2–3 examples with their links) and what it means.\n"
        "- `## 💡 Creative ideas`: 3–8 bullets on the most original or clever ideas of the period (an unusual approach, a surprising "
        "result, a new use of something known): what the idea is and why it is clever, with its link.\n"
        "- `## 🆕 What's new`: the 5–15 most significant first appearances of the period (new techniques, architectures, models, "
        "datasets, benchmarks, tools, ideas), one line each, with its link.\n"
        "- `## 📚 Worth reading in full`: the 3–5 papers or posts most worth a deep read, and why.\n"
        + news.NEW_RULE +
        "\nUse only links from the material; never invent one.")
    return "\n\n".join(parts)


def _block(d: dict[str, Any], room: int) -> str:
    return f"<<<DAILY {d['day']}\n{d['text'][:room]}\nDAILY>>>"


async def _material(ctx: Any, rows: list[dict[str, Any]], label: str, j: dict[str, Any]) -> list[str]:
    """The digests as the report reads them: whole when they fit, else notes condensed from each month's digests."""
    if sum(len(d["text"]) + 30 for d in rows) <= ROOM:
        return [_block(d, ROOM) for d in rows]
    months: dict[str, list[dict[str, Any]]] = {}
    for d in rows:
        months.setdefault(d["day"][:7], []).append(d)
    out = []
    for i, (m, ds) in enumerate(months.items(), 1):
        pl.step(j, f"condensing the digests of {m} ({i}/{len(months)}, {len(ds)} days)")
        room = max(2_000, ROOM // max(1, len(ds)))
        notes = await llm.complete(ctx, "AI Radar report", (
            f"Below are the AI Radar daily digests of {m} (part of {label}). Condense them into notes for a report on the period's "
            "technical trends and creative ideas: the directions the field moved in (with 2–3 examples each), the original or clever "
            "ideas, every genuinely new thing (keep its \"🆕 **name**\" mark and its link), and the papers or posts most worth reading. "
            "Keep the links; never invent one. At most 1500 words.\n\n" + "\n\n".join(_block(d, room) for d in ds)), cfg=news.who(ctx))
        out.append(f"<<<NOTES {m}\n{notes.strip()}\nNOTES>>>")
    return out


async def make(ctx: Any, meta: dict[str, Any], j: dict[str, Any]) -> dict[str, Any]:
    since, until, label = meta["since"], meta["until"], meta["label"]
    rows = news._dailies(ctx, since, until)
    facts = [f"Period: {since} to {until} ({len(pl.days_of(since, until))} days)", f"Days with a daily digest: {len(rows)}"]
    if not rows:
        text = "No daily digest in this period yet (fetch & digest first, or turn on the daily schedule)."
        meta["baseline"] = {"label": "nothing", "days": 0}
    else:
        hi = (dt.date.fromisoformat(since) - dt.timedelta(days=1)).isoformat()
        wlabel = f"everything before the period (up to {hi})"
        names, ndays, keys, reg = await news.baseline(ctx, "0001-01-01", hi, j)
        meta["baseline"] = {"label": wlabel, "days": ndays}
        facts.append(f"New compared with: {wlabel} — {ndays} day(s) with a digest, {len(names)} known names")
        span = len(pl.days_of(since, until))
        lo = (dt.date.fromisoformat(since) - dt.timedelta(days=span)).isoformat()
        before = [d for d in store.digests(ctx, "daily") if lo <= d["day"] <= hi]
        metas = [d for d in store.digests(ctx, "daily") if since <= d["day"] <= until]
        star = [v for v in store.marks(ctx).values() if v.get("star") and since <= (v.get("day") or "") <= until]
        material = await _material(ctx, rows, label, j)
        pl.step(j, f"writing the report ({len(rows)} daily digests)")
        ask = prompt(ctx, label, since, until, meta.get("focus") or "", len(rows), _topic_trend(metas, before),
                     news.known_note(names, wlabel, ndays), star)
        text = await llm.complete(ctx, "AI Radar report", ask + "\n\nThe material:\n\n" + "\n\n".join(material), cfg=news.who(ctx))
        text, _ = dg.split_meta(text)
        text, chk, dropped = await news.judge(ctx, text, keys, reg, f"the report of {label}", wlabel, j)
        if dropped:
            facts.append(f"Marks of new things removed (already known): {len(dropped)} — {'; '.join(dropped[:30])}")
        if chk:
            meta["check"] = chk
            facts.append(registry.summary(chk))
    (_dir(ctx) / f"{meta['id']}.md").write_text(text.strip() + "\n", encoding="utf-8")
    new = ins.new_names(text)
    meta.update(status="done", finished_at=time.time(), facts=facts, new=len(new), new_names=[ins.new_key(n) for n in new], llm=news.who(ctx),
                agent_configs=agents.receipts(j))
    _write(ctx, meta)
    return {"report": meta["id"]}


def new(ctx: Any, kind: str, since: str, until: str, label: str, focus: str = "", scheduled: bool = False,
        agent_action: dict[str, str] | None = None) -> dict[str, Any]:
    """Starts a report (a job of AI Radar); returns what it is. `agent_action`: the agent it is written with (an
    AgentConfig, over the settings and the agent preferences)."""
    j = pl.new_job("radar-report", REPO, since=since, until=until, scheduled=scheduled, agent_action=agents.choice(agent_action))
    meta = {"id": j["id"], "job_id": j["id"], "kind": kind, "since": since, "until": until, "label": label, "focus": focus.strip()[:2000],
            "status": "running", "created_at": dt.datetime.now(dt.timezone.utc).isoformat(), "scheduled": scheduled}
    _write(ctx, meta)

    def done(jj: dict[str, Any]) -> None:
        if jj["status"] in ("failed", "interrupted"):
            meta.update(status=jj["status"], error=jj.get("error"), finished_at=time.time())
            _write(ctx, meta)
    j["on_done"] = done
    pl.start(ctx, j, make(ctx, meta, j))
    return meta


# ---------------------------------------------------------------------- read marks of the new things

READ_KEY = "radar_read_new"  # {"d:<day>" | "r:<report id>": [new_key of the names read]}


def read_new(ctx: Any) -> dict[str, list[str]]:
    from ..kv import kv_get

    d = kv_get(ctx, READ_KEY, {}) or {}
    return d if isinstance(d, dict) else {}


def mark_read(ctx: Any, key: str, names: list[str], read: bool) -> list[str]:
    from ..kv import kv_put

    d = read_new(ctx)
    have = dict.fromkeys(d.get(key) or [])
    for n in map(ins.new_key, names):
        if read:
            have[n] = None
        else:
            have.pop(n, None)
    if have:
        d[key] = list(have)
    else:
        d.pop(key, None)
    kv_put(ctx, READ_KEY, d)
    return d.get(key, [])
