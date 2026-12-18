"""Usage of a run: the projection of the attempt ledger (`dispatch_record`) and its append-only observations
(`usage_observation`), visible-text estimates kept apart from reported usage, and the launch check of requested hard
limits.

Projection, per metric (V13 module 10, `check_usage.py`): `[subtotal, covered, eligible, total]`.

- `eligible` is the number of dispatch attempts whose provider exposes request usage (`usageScope: request`, the
  default); `covered` is the number of those with a known value. A reported zero is known and covered; an attempt
  that reported nothing (also a failed one) stays uncovered and is listed under `missing`. Nothing is extrapolated.
- `subtotal` sums the known values (null when nothing is covered); `total` is the subtotal only when every eligible
  attempt is covered.
- An attempt's known value is its last final report, else its largest cumulative snapshot (snapshots are never
  added), else the sum of its deltas. A report delivered twice under one report id is stored once.
- A provider whose descriptor declares `usageScope: host` (one opaque host invocation may hold any number of model
  requests) gives four nulls; if a run mixes it with reporting providers, their known values are shown separately
  (`knownSubset`) and the overall figures stay null.
- Subset metrics (`SUBSETS`: cached input, reasoning output) are projected on their own and never added to the
  metric they are part of.
- An estimate (`source` `estimate:<tokenizer>`) is recorded only for a provider whose descriptor names a `tokenizer`
  this host has, counts the visible request data and reply and keeps no text; it never enters reported figures.
"""

from __future__ import annotations

import json
from typing import Any

from .impls.core import tokens

SUBSETS = {"cached_input_tokens": "input_tokens", "reasoning_tokens": "output_tokens"}
DEFAULT_METRICS = ("input_tokens", "output_tokens")
ESTIMATE = "estimate:"
TOKENIZERS = {"utf8-bytes-4@1": tokens}
ESTIMATOR = {"method": "visible-text", "serialization": "canonical JSON of the port values",
             "covers": ["request data", "reply data"],
             "omits": ["instructions", "skill text", "tool calls and results", "provider-internal requests"]}
TOKEN_LIMITS = ("tokens", "input_tokens", "output_tokens")


def calculate(scope: str, calls: list[int | None]) -> list[int | None]:
    """The reference projection of one metric over the eligible attempts (`None` is an attempt with no known
    value)."""
    if scope not in ("host", "request") or not isinstance(calls, list) or not calls:
        raise ValueError("expected a usage scope and a nonempty attempt list")
    known = [x for x in calls if x is not None]
    if any(type(x) is not int or x < 0 for x in known):
        raise ValueError("invalid token count")
    if scope == "host":
        return [None] * 4
    subtotal = sum(known) if known else None
    return [subtotal, len(known), len(calls), subtotal if len(known) == len(calls) else None]


def known_value(rows: list[Any]) -> int | None:
    """One attempt's value of one metric from its reports (ordered by arrival)."""
    seen: dict[str, Any] = {}
    for r in rows:
        seen.setdefault(r["report_id"], r)
    rows = list(seen.values())
    finals = [r["value"] for r in rows if r["report"] == "final"]
    cums = [r["value"] for r in rows if r["report"] == "cumulative"]
    deltas = [r["value"] for r in rows if r["report"] == "delta"]
    if finals:
        return finals[-1]
    if cums:
        return max(cums)
    if deltas:
        return sum(deltas)
    return None


def record(db, aid: str, run: str, source: str, seq: int, obs: list[dict[str, Any]]) -> int:
    """Append an attempt's observations; a report already admitted under the same report id is not stored again.
    The number of new observations."""
    from .service import new_id

    n = 0
    for i, o in enumerate(obs):
        cur = db.execute("INSERT OR IGNORE INTO usage_observation(obs_id,attempt_id,run_id,metric,report,value,unit,"
                         "source,report_id,recorded_seq) VALUES(?,?,?,?,?,?,?,?,?,?)",
                         ("uo_" + new_id()[:16], aid, run, o["metric"], o["report"], o.get("value"), o["unit"],
                          o.get("source") or source, o.get("reportId") or f"r{i}", seq))
        n += cur.rowcount
    return n


def estimates(pdesc: dict[str, Any] | None, data: Any, reply: Any) -> list[dict[str, Any]]:
    """The visible-text estimate of one attempt, for a provider that names a tokenizer this host has: counts only."""
    tok = (pdesc or {}).get("tokenizer")
    if tok not in TOKENIZERS:
        return []
    fn = TOKENIZERS[tok]
    out = [{"metric": "input_tokens", "report": "final", "value": fn(data), "unit": "token",
            "source": ESTIMATE + tok, "reportId": "estimate"}]
    if reply is not None:
        out.append({"metric": "output_tokens", "report": "final", "value": fn(reply.get("data")), "unit": "token",
                    "source": ESTIMATE + tok, "reportId": "estimate"})
    return out


def scopes(db, atts: list[Any]) -> dict[str, str]:
    """attempt id → the usage scope its provider descriptor declares (`request` unless it says `host`)."""
    refs = {a["provider"] for a in atts}
    found = {}
    for ref in refs:
        row = db.execute("SELECT descriptor FROM capability WHERE ref=?", (ref,)).fetchone()
        found[ref] = (json.loads(row[0]).get("usageScope") if row else None) or "request"
    return {a["attempt_id"]: a['usage_scope'] if isinstance(a, dict) and 'usage_scope' in a else found[a['provider']]
            for a in atts}


def project(atts: list[Any], obs: list[Any], scope: dict[str, str]) -> dict[str, Any]:
    """Per metric: the projection, its missing attempts and its estimate, next to the earlier summary fields."""
    reported = [o for o in obs if not str(o["source"]).startswith(ESTIMATE)]
    est = [o for o in obs if str(o["source"]).startswith(ESTIMATE)]
    by_att: dict[str, dict[str, list[Any]]] = {}
    for o in reported:
        by_att.setdefault(o["attempt_id"], {}).setdefault(o["metric"], []).append(o)
    host = [a for a in atts if scope.get(a["attempt_id"]) == "host"]
    req = [a for a in atts if scope.get(a["attempt_id"]) != "host"]
    metrics = sorted({o["metric"] for o in obs} | (set(DEFAULT_METRICS) if host else set()))
    out: dict[str, Any] = {}
    for m in metrics:
        vals = {a["attempt_id"]: known_value(by_att.get(a["attempt_id"], {}).get(m, [])) for a in req}
        calls = [vals[a["attempt_id"]] for a in req]
        known = calculate("request", calls) if req else [None, 0, 0, None]
        proj = calculate("host", [None]) if host else known
        missing = [{"attempt": a["attempt_id"], "op": a["op_id"], "attemptNo": a["attempt_no"], "state": a["state"],
                    "reason": "absent" if m in by_att.get(a["attempt_id"], {}) else "no_report"} for a in req if vals[a["attempt_id"]] is None]
        mine = [o for o in est if o["metric"] == m]
        entry = {
            # the earlier summary (reported usage only)
            "total": known[0], "reported": known[1], "absent": len(req) - known[1],
            "coverage": f"{known[1]}/{len(atts)}", "complete": bool(atts) and not host and known[1] == len(atts),
            "projection": dict(zip(("subtotal", "covered", "eligible", "total"), proj),
                               scope="mixed" if host and req else "host" if host else "request"),
            "missing": missing, "hostCalls": len(host),
        }
        if host and req:
            entry["knownSubset"] = dict(zip(("subtotal", "covered", "eligible", "total"), known))
        if m in SUBSETS:
            entry["subsetOf"] = SUBSETS[m]
        if mine:
            entry["estimate"] = {"value": sum(o["value"] for o in mine), "attempts": len({o["attempt_id"] for o in mine}),
                                 "tokenizer": sorted({o["source"][len(ESTIMATE):] for o in mine}), **ESTIMATOR}
        out[m] = entry
    return out


def requests(atts: list[Any], scope: dict[str, str]) -> dict[str, Any]:
    """Host calls are always known; the provider request count only when no attempt is opaque."""
    host = sum(1 for a in atts if scope.get(a["attempt_id"]) == "host")
    return {"hostCalls": len(atts), "opaqueCalls": host, "providerRequests": None if host else len(atts)}


def attempt_bounds(max_budget: int, default_retries: int, max_retries: int) -> list[dict[str, Any]]:
    """The attempt bounds the engine enforces, each selectable by a launch field. There is no time bound."""
    return [{"field": "budget", "unit": "activation", "min": 1, "max": max_budget, "enforcedBy": "engine",
             "meaning": "node activations of the run's invocation tree"},
            {"field": "retries", "unit": "retry", "min": 0, "max": max_retries, "default": default_retries,
             "enforcedBy": "engine",
             "meaning": "transient retries of one activation: at most retries + 1 attempts each"}]


def limit_problems(limits: Any, providers: dict[str, dict[str, Any]], bounds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Requested hard limits that this release cannot enforce. No provider of this build enforces a token ceiling,
    so every token limit is refused before anything is dispatched; the diagnostic offers the attempt bounds the
    engine does enforce (`bounds`: the activation budget and the retry limit) for explicit selection. No time bound
    is offered."""
    if limits is None:
        return []
    if not isinstance(limits, dict):
        return [{"path": "limits", "code": "invalid_limits", "message": "limits maps a resource to its ceiling"}]
    out = []
    names = sorted(providers) or ["(no provider)"]
    for k, v in limits.items():
        if k in TOKEN_LIMITS:
            strict = not isinstance(v, dict) or v.get("strict", True)
            out.append({"path": f"limits.{k}", "code": "unenforceable_limit",
                        "message": f"a {'strict ' if strict else ''}{k} ceiling cannot be enforced by "
                                   f"{', '.join(names)}: none can bound the tokens of a request before it is sent",
                        "providers": names, "alternatives": [dict(x) for x in bounds], "timeBound": None})
        else:
            out.append({"path": f"limits.{k}", "code": "unknown_limit", "message": f"{k} is not a limit of a launch"})
    return out


def interrupted(row):
    """Project the durable interruption marker until a late final ledger write replaces it."""
    _, seq, identity = row['call_id'].split(':', 2)
    return dict(attempt_id='da_' + identity.rsplit(':', 1)[-1], run_id=row['run_id'],
                op_id=row['op_id'] or 'interrupted:' + identity, invocation_id=row['invocation_id'],
                identified=bool(row['op_id']), usage_scope=row['usage_scope'] or 'host',
                attempt_no=row['attempt_no'] or 1, call_no=row['call_no'] or 1,
                provider=row['provider'] or 'unknown', model_ref='unknown', state='permanent',
                error='Provider call interrupted; usage unknown', duration_ms=0, recorded_seq=int(seq))
