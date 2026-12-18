"""Engineering usage: the tokens and dollars spent on one issue's Studio missions, and the per-issue budget gate.

Read-only, from durable Studio records in one snapshot (see docs/ENGINEERING_USAGE.md):

- The runs of a mission are its `force_dispatch` reservations and the runs on its board (manager and every task
  attempt, failed and superseded ones too), plus every fork (`branch_origin`) of any run or nested invocation of
  them, transitively. A nested workflow call shares its root's ledger, so the runs' `dispatch_record` rows hold every
  provider attempt of the whole invocation tree.
- An attempt is metered when its provider declares request usage and it has a known value of both `input_tokens`
  and `output_tokens` (Studio's `usage.known_value`; a reported zero is known). Estimates never count. An attempt
  of a host-scope provider (one opaque CLI invocation) or one with a missing report is unknown, never zero.
- A run whose engine is still running may have a provider call whose record is not yet written: in flight.
- No Studio record carries a dollar amount and no price is assumed, so `cost_usd` is known (0.0) only when nothing
  was dispatched at all.

`budget_block` is pure: a reason to start no new attempt, or ''.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from typing import Any

from .studio import store as studio_store, usage as usage_mod

METRICS = usage_mod.DEFAULT_METRICS  # input and output tokens; cached and reasoning tokens are subsets of them
TERMINAL = ("completed", "partial", "blocked", "failed", "cancelled")
NO_PRICE = "no Studio record carries a dollar amount and no prices are assumed"


def _ids(db, sql: str, ids: set[str]) -> list[Any]:
    return db.execute(sql, (json.dumps(sorted(ids)),)).fetchall()


def _runs_of(db, project: str, mid: str) -> set[str] | None:
    row = db.execute("SELECT body FROM force_mission WHERE mission_id=? AND project_id=?", (mid, project)).fetchone()
    if row is None:
        return None
    body = json.loads(row[0])
    runs = {r[0] for r in db.execute("SELECT run_id FROM force_dispatch WHERE mission_id=?", (mid,))}
    for a in list(body.get("manager") or []) + [a for t in body.get("tasks") or [] for a in t.get("attempts") or []]:
        if isinstance(a, dict) and isinstance(a.get("run"), str) and a["run"]:
            runs.add(a["run"])
    return runs


def _with_forks(db, roots: set[str]) -> set[str]:
    """`roots` and every fork of a run in their trees, transitively (a fork is a root of its own)."""
    seen, todo = set(), set(roots)
    while todo:
        seen |= todo
        tree = {r[0] for r in _ids(db, "SELECT id FROM wf_runs WHERE root_id IN (SELECT value FROM json_each(?))",
                                   todo)} | todo
        todo = {r[0] for r in _ids(db, "SELECT child_run FROM branch_origin WHERE parent_run IN "
                                       "(SELECT value FROM json_each(?))", tree)} - seen
    return seen


def _attempt(rows: list[Any]) -> dict[str, int | None]:
    by: dict[str, list[Any]] = {}
    for o in rows:
        if not str(o["source"]).startswith(usage_mod.ESTIMATE):
            by.setdefault(o["metric"], []).append(o)
    return {m: usage_mod.known_value(by.get(m, [])) for m in METRICS}


def collect(db, project: str, mission_ids: list[str]) -> dict[str, Any]:
    """The usage of `mission_ids` of `project` from one read snapshot of a Studio store."""
    missing, roots_of = [], {}
    for mid in dict.fromkeys(mission_ids):
        runs = _runs_of(db, project, mid)
        if runs is None:
            missing.append(mid)
        else:
            roots_of[mid] = _with_forks(db, runs) if runs else set()
    every = set().union(*roots_of.values()) if roots_of else set()
    atts = _ids(db, "SELECT * FROM dispatch_record WHERE run_id IN (SELECT value FROM json_each(?)) "
                    "ORDER BY recorded_seq", every) if every else []
    obs = _ids(db, "SELECT * FROM usage_observation WHERE run_id IN (SELECT value FROM json_each(?)) "
                   "ORDER BY recorded_seq", every) if every else []
    live = {r["root"] for r in _ids(db, "SELECT coalesce(root_id,id) AS root,status FROM wf_runs WHERE "
                                        "coalesce(root_id,id) IN (SELECT value FROM json_each(?))", every)
            if r["status"] not in TERMINAL and r["status"] != "waiting"} if every else set()
    unresolved = set()
    if every:
        from .studio.host import _lease_prefix
        for row in _ids(db, 'SELECT * FROM pending_dispatch WHERE run_id IN '
                                  '(SELECT value FROM json_each(?))', every):
            call, root = row['call_id'], row['run_id']
            if call.startswith('interrupted:'):
                atts.append(usage_mod.interrupted(row))
            elif call.startswith(_lease_prefix()):
                live.add(root)
            else:
                unresolved.add(root)
    scope = usage_mod.scopes(db, atts)
    obs_by: dict[str, list[Any]] = {}
    for o in obs:
        obs_by.setdefault(o["attempt_id"], []).append(o)

    def summarise(runs: set[str]) -> dict[str, Any]:
        mine = [a for a in atts if a["run_id"] in runs]
        known = {m: 0 for m in METRICS}
        metered, opaque, unreported = 0, [], []
        for a in mine:
            if scope.get(a["attempt_id"]) == "host":
                opaque.append(a["attempt_id"])
                continue
            vals = _attempt(obs_by.get(a["attempt_id"], []))
            if all(v is not None for v in vals.values()):
                metered += 1
            else:
                unreported.append({"attempt": a["attempt_id"], "provider": a["provider"], "state": a["state"],
                                   "missing": [m for m, v in vals.items() if v is None]})
            for m, v in vals.items():
                known[m] += v or 0
        flying = sorted(runs & live)
        tokens_complete = not opaque and not unreported and not flying and not runs & unresolved
        any_known = metered > 0 or any(u["missing"] != list(METRICS) for u in unreported)
        tokens = sum(known.values()) if tokens_complete or any_known else None
        cost_complete = not mine and not flying and not runs & unresolved
        return {"tokens": tokens, "cost_usd": 0.0 if cost_complete else None,
                "complete": tokens_complete and cost_complete,
                "tokensComplete": tokens_complete, "costComplete": cost_complete,
                "inputTokens": known["input_tokens"], "outputTokens": known["output_tokens"],
                "runs": len(runs), "attempts": len(mine), "metered": metered,
                "opaque": opaque, "unreported": unreported, "inFlight": flying}

    total = summarise(every)
    reasons = []
    if unresolved:
        reasons.append('Cannot establish the outcome of a provider call; usage unknown. Review the issue and clear '
                       'the repository token limit to allow another attempt')
    interrupted = sum(a['op_id'].startswith('interrupted:') or 'invocation_id' in a.keys() for a in atts)
    if interrupted:
        reasons.append(f'{interrupted} provider call(s) interrupted; usage unknown. Review the issue and clear '
                       'the repository token limit to allow another attempt')
    if any('usage extraction failed' in (dict(a).get('error') or '') for a in atts):
        reasons.append('Provider audit or usage extraction failed; usage unknown')
    if missing:
        reasons.append(f"{len(missing)} mission(s) not found in this project")
    if total["opaque"]:
        reasons.append(f"{len(total['opaque'])} opaque host invocation(s) report no usage")
    if total["unreported"]:
        reasons.append(f"{len(total['unreported'])} provider attempt(s) reported no or partial token usage")
    if total["inFlight"]:
        reasons.append(f"{len(total['inFlight'])} run(s) still in flight")
    if not total["costComplete"]:
        reasons.append(f"dollar cost unknown: {NO_PRICE}")
    if missing:
        total.update(tokens=total["tokens"] if total["attempts"] else None, cost_usd=None, complete=False,
                     tokensComplete=False, costComplete=False)
    return {"tokens": total.pop("tokens"), "cost_usd": total.pop("cost_usd"), "complete": total.pop("complete"),
            "detail": {**total, "missingMissions": missing, "reasons": reasons,
                       "missions": {mid: {k: v for k, v in summarise(r).items()
                                          if k in ("tokens", "cost_usd", "complete", "runs", "attempts")}
                                    for mid, r in roots_of.items()}}}


def _unavailable(reason: str, mission_ids: list[str]) -> dict[str, Any]:
    if not mission_ids:
        return {"tokens": 0, "cost_usd": 0.0, "complete": True,
                "detail": {"tokensComplete": True, "costComplete": True, "reasons": [], "missions": {}}}
    return {"tokens": None, "cost_usd": None, "complete": False,
            "detail": {"tokensComplete": False, "costComplete": False, "reasons": [reason], "missions": {}}}


async def usage(app: Any, project_id: str, mission_ids: list[str], *, store: str | None = None) -> dict[str, Any]:
    """The usage of an issue's missions (`mission_ids`, all its attempts) in the Studio project `project_id` of the
    store `store` (the configured Studio store by default): `{tokens, cost_usd, complete, detail}`. `tokens` is the
    known subtotal (a lower bound unless `detail.tokensComplete`), None when no token count is known; `cost_usd` is
    None when unknown. `complete` only when every token and dollar is metered."""
    from .errors import ApiError
    from .studio import routes as studio_routes

    if not isinstance(project_id, str) or not isinstance(mission_ids, (list, tuple)) or \
            not all(isinstance(m, str) for m in mission_ids):
        raise TypeError("usage(app, project_id: str, mission_ids: list[str])")
    mission_ids = list(dict.fromkeys(mission_ids))
    ctx = getattr(getattr(app, "state", None), "ctx", None) or app
    name = store or ctx.settings.studio_store

    def read() -> dict[str, Any]:
        try:
            h = studio_routes._host(ctx, name)
            return h.session.read(collect, project_id, mission_ids)
        except ApiError as exc:
            return _unavailable(f"Studio store unavailable: {exc.message}", mission_ids)
        except (studio_store.Invalid, sqlite3.OperationalError) as exc:
            return _unavailable(f"Studio store unavailable: {exc}", mission_ids)

    if not mission_ids:
        return _unavailable("", mission_ids)
    return await asyncio.to_thread(read)


def _limit(v: Any) -> int | float | None:
    return v if type(v) in (int, float) and 0 <= v < float('inf') else None


def budget_block(usage: dict, token_limit: int, usd_limit: float) -> str:
    """Why no new attempt may start under these per-issue limits (0 disables one), or '' when it may. An exhausted
    limit (used >= limit, also by a known lower bound) wins over one that cannot be checked because usage is not
    fully metered."""
    tl, ul = _limit(token_limit), _limit(usd_limit)
    if tl is None or ul is None:
        return "The budget limits are invalid: each must be a number of 0 (no limit) or more."
    if not tl and not ul:
        return ""
    if not isinstance(usage, dict):
        return "Usage is unavailable, so the budget cannot be checked."
    detail = usage.get("detail") if isinstance(usage.get("detail"), dict) else {}
    complete = usage.get("complete") is True
    tokens, cost = usage.get("tokens"), usage.get("cost_usd")
    tokens = tokens if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= 0 else None
    cost = float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0 else None
    tokens_ok = detail.get("tokensComplete", complete) is True and tokens is not None
    cost_ok = detail.get("costComplete", complete) is True and cost is not None
    if tl and tokens is not None and tokens >= tl:
        return f"Token budget exhausted: {tokens:,} of {int(tl):,} tokens used."
    if ul and cost is not None and cost >= ul:
        return f"Spend budget exhausted: ${cost:,.2f} of ${ul:,.2f} used."
    why = "; ".join(r for r in detail.get("reasons") or [] if isinstance(r, str)) or "usage is not fully metered"
    if tl and not tokens_ok:
        return f"Token budget unavailable: {why}."
    if ul and not cost_ok:
        return f"Spend budget unavailable: {why}."
    return ""
