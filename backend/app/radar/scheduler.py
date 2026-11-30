"""AI Radar's schedule (off by default): once a day, at its time (UTC+offset), fetch the sources and write the day's
digest; on a Monday (when the weekly digest is on) also the digest of the week before. A failed run is tried again
an hour later, three times a day at most."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from typing import Any

from ..insights import pipeline as pl
from ..kv import kv_get, kv_put
from . import digest as dg
from . import settings as st
from . import store

log = logging.getLogger("waw.radar")
RUNS_KEY = "radar_runs"  # {"day": the last day run, "failed": {"day", "n", "at", "error"}}
RETRY_MIN = 60
TRIES = 3
_task: asyncio.Task | None = None
state: dict[str, Any] = {"running": None, "next": None, "held": None}


def due(ctx: Any, now: dt.datetime | None = None) -> tuple[str | None, str | None, str]:
    """(the day to run, the week to digest, why not when nothing is due)."""
    cfg = st.load(ctx)
    sc = cfg["schedule"]
    if not sc["enabled"]:
        return None, None, "the schedule is off"
    now = now or dt.datetime.now(dt.timezone.utc)
    local = now + dt.timedelta(hours=int(cfg["timezone_offset"]))
    day = local.date().isoformat()
    if local.strftime("%H:%M") < sc["time"]:
        return None, None, f"next run today at {sc['time']}"
    runs = kv_get(ctx, RUNS_KEY, {}) or {}
    if runs.get("day") == day:
        return None, None, f"done today; next run tomorrow at {sc['time']}"
    f = runs.get("failed") or {}
    if f.get("day") == day:
        if int(f.get("n") or 0) >= TRIES:
            return None, None, f"failed {f['n']} times today ({str(f.get('error'))[:200]}); next run tomorrow"
        if time.time() < float(f.get("at") or 0) + RETRY_MIN * 60:
            return None, None, f"failed ({str(f.get('error'))[:200]}); tried again within the hour"
    week = None
    if sc["weekly"]:
        last_week = dg.monday((local.date() - dt.timedelta(days=7)).isoformat())
        if store.digest(ctx, "weekly", last_week) is None:
            week = last_week
    return day, week, ""


def tick(ctx: Any, now: dt.datetime | None = None) -> str | None:
    """Starts the day's run when it is due (returns its job id)."""
    if state["running"] and (pl.job(state["running"]) or {}).get("status") == "running":
        return None
    day, week, why = due(ctx, now)
    state["held"] = why or None
    if not day:
        return None
    j = pl.new_job("radar", "AI Radar", day=day)

    async def go() -> dict[str, Any]:
        out = await dg.run(ctx, j, fetch=True)  # (the digest of the day fetched)
        if week:
            have = [x for x in store.digests(ctx, "daily") if week <= x["day"] <= (dt.date.fromisoformat(week) + dt.timedelta(days=6)).isoformat()]
            if have:
                out["weekly"] = await dg.make_weekly(ctx, week, j)
        return out

    def done(jj: dict[str, Any]) -> None:
        runs = kv_get(ctx, RUNS_KEY, {}) or {}
        if jj["status"] == "done":
            runs = {"day": day}
        elif jj["status"] == "failed":
            f = runs.get("failed") or {}
            runs["failed"] = {"day": day, "n": (int(f.get("n") or 0) if f.get("day") == day else 0) + 1, "at": time.time(), "error": jj.get("error")}
        kv_put(ctx, RUNS_KEY, runs)

    j["on_done"] = done
    pl.start(ctx, j, go())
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
