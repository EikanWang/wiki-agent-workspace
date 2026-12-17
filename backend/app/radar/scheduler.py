"""AI Radar's schedule (off by default): once a day, at its time (UTC+offset), fetch the sources and write the day's
digest of what is new. A failed run is tried again an hour later, three times a day at most. After the day's run, the
scheduled reports (week / month / quarter / year, each its own switch): once a period has ended, its report, once."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from typing import Any

from ..insights import pipeline as pl
from ..kv import kv_get, kv_put
from . import digest as dg
from . import reports as rp
from . import settings as st
from . import store

log = logging.getLogger("waw.radar")
RUNS_KEY = "radar_runs"  # {"day": the last day run, "failed": {"day", "n", "at", "error"}}
RETRY_MIN = 60
TRIES = 3
_task: asyncio.Task | None = None
state: dict[str, Any] = {"running": None, "next": None, "held": None}


def _local(ctx: Any, now: dt.datetime | None) -> dt.datetime:
    return (now or dt.datetime.now(dt.timezone.utc)) + dt.timedelta(hours=int(st.load(ctx)["timezone_offset"]))


def due(ctx: Any, now: dt.datetime | None = None) -> tuple[str | None, str]:
    """(the day to run, why not when nothing is due)."""
    cfg = st.load(ctx)
    sc = cfg["schedule"]
    if not sc["enabled"]:
        return None, "the schedule is off"
    local = _local(ctx, now)
    day = local.date().isoformat()
    if local.strftime("%H:%M") < sc["time"]:
        return None, f"next run today at {sc['time']}"
    runs = kv_get(ctx, RUNS_KEY, {}) or {}
    if runs.get("day") == day:
        return None, f"done today; next run tomorrow at {sc['time']}"
    f = runs.get("failed") or {}
    if f.get("day") == day:
        if int(f.get("n") or 0) >= TRIES:
            return None, f"failed {f['n']} times today ({str(f.get('error'))[:200]}); next run tomorrow"
        if time.time() < float(f.get("at") or 0) + RETRY_MIN * 60:
            return None, f"failed ({str(f.get('error'))[:200]}); tried again within the hour"
    return day, ""


def reports_due(ctx: Any, now: dt.datetime | None = None) -> list[tuple[str, str, str, str]]:
    """The scheduled reports to make now (kind, since, until, label): for each kind turned on, the latest period that
    has ended — once the day's run is done (or failed for the day), when it has daily digests and no report yet."""
    cfg = st.load(ctx)
    sc = cfg["schedule"]
    if not sc["enabled"]:
        return []
    local = _local(ctx, now)
    day = local.date().isoformat()
    runs = kv_get(ctx, RUNS_KEY, {}) or {}
    f = runs.get("failed") or {}
    if local.strftime("%H:%M") < sc["time"] or not (runs.get("day") == day or (f.get("day") == day and int(f.get("n") or 0) >= TRIES)):
        return []
    have = {d["day"] for d in store.digests(ctx, "daily")}
    out = []
    for kind in ("week", "month", "quarter", "year"):
        if not sc["reports"].get(kind):
            continue
        a, b, label = rp.period(ctx, kind, rp.previous(kind, day))
        if not any(a <= d <= b for d in have) or rp.find(ctx, kind, a) is not None:
            continue
        failed = [m for m in rp.reports(ctx) if m.get("scheduled") and m.get("kind") == kind and m.get("since") == a]
        if len(failed) >= TRIES or any(time.time() < float(m.get("finished_at") or 0) + RETRY_MIN * 60 for m in failed):
            continue  # (a failed one is tried again an hour later, three times at most)
        out.append((kind, a, b, label))
    return out


def _busy() -> bool:
    return any(j["status"] == "running" for j in pl.jobs("AI Radar"))


def tick(ctx: Any, now: dt.datetime | None = None) -> str | None:
    """Starts the day's run when it is due, else a scheduled report that is due (returns its job id); one at a time."""
    if _busy():
        return None
    day, why = due(ctx, now)
    state["held"] = why or None
    if not day:
        todo = reports_due(ctx, now)
        if not todo:
            return None
        kind, a, b, label = todo[0]
        meta = rp.new(ctx, kind, a, b, label, scheduled=True)
        state["running"] = meta["job_id"]
        return meta["job_id"]
    j = pl.new_job("radar", "AI Radar", day=day, background=True)  # (background work: not "scheduled", which Insights waits for)

    def done(jj: dict[str, Any]) -> None:
        runs = kv_get(ctx, RUNS_KEY, {}) or {}
        if jj["status"] == "done":
            runs = {"day": day}
        elif jj["status"] == "failed":
            f = runs.get("failed") or {}
            runs["failed"] = {"day": day, "n": (int(f.get("n") or 0) if f.get("day") == day else 0) + 1, "at": time.time(), "error": jj.get("error")}
        kv_put(ctx, RUNS_KEY, runs)

    j["on_done"] = done
    pl.start(ctx, j, dg.run(ctx, j, fetch=True))
    state["running"] = j["id"]
    return j["id"]


async def _loop(ctx: Any) -> None:
    while True:
        try:
            tick(ctx)
        except Exception:  # noqa: BLE001 - the loop keeps going
            log.exception("radar scheduler")
        await asyncio.sleep(60)


def start(ctx: Any) -> None:
    global _task
    if _task is None or _task.done():
        _task = asyncio.get_running_loop().create_task(_loop(ctx))


async def stop() -> None:
    global _task
    if _task is not None:
        _task.cancel()
        _task = None
