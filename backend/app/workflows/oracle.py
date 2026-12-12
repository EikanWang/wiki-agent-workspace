"""The trace oracle (§8.5): a run's persisted transitions compared with a checked-in expected trace.

An expected trace (`traces/<fixture>.json`) is written by hand from the specification, independently of the executor:

    {"accepted": [{"iteration": 1, "node": "review_loop.research", "outcome": "done", "to": "review_loop.source_review",
                   "ids": {"evidence": ["E12@1", "E13@1"]}}, ...],
     "retries": [{"iteration": 1, "node": "...", "attempt": 1}], "ignored": [{"type": "...", "note": "..."}]}

Accepted rows are the transitions that moved the run (node, repeat, exit, resume, timeout and end) in order; `to` is
the destination: a node path, `exit:<reason>` or, for the end node, the run status. `ids` holds the relevant evidence,
draft, PR, baseline or measurement ids a handler recorded under `decision["ids"]`. Only the fields an expected row
names are compared (generated ids and wall-clock times are never part of a row); the comparison stops at the first
divergent field and reports the expected and the actual value.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ..db import Database
from ..models import WfEvent, WfRun, WfTransition

TRACES_DIR = Path(__file__).resolve().parent / "traces"
ACCEPTED = ("node", "repeat", "exit", "resume", "timeout", "end")


def _dest(t: WfTransition) -> str | None:
    if t.kind == "end":
        return None
    r = json.loads(t.route_json or "{}")
    if "node" in r:
        return f"{t.loop_node}.{r['node']}" if t.loop_node else r["node"]
    if "repeat" in r:
        return f"{t.loop_node}.{r['repeat']}"
    if "exit" in r:
        return f"exit:{r['exit']}"
    return None


def rows(db: Database, run_id: str) -> dict[str, list[dict[str, Any]]]:
    """The run's accepted transitions, retry attempts and ignored events as oracle rows."""
    with db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == run_id).order_by(WfTransition.seq)))
        evs = list(s.scalars(select(WfEvent).where(WfEvent.run_id == run_id, WfEvent.status == "ignored")
                             .order_by(WfEvent.inbox_seq)))
        r = s.get(WfRun, run_id)
        status = r.status if r else None
    acc: list[dict[str, Any]] = []
    for t in trs:
        if t.kind not in ACCEPTED:
            continue
        d = json.loads(t.decision_json or "{}")
        row = {"iteration": t.iteration, "node": f"{t.loop_node}.{t.node}" if t.loop_node else t.node,
               "outcome": t.outcome, "to": status if t.kind == "end" else _dest(t), "kind": t.kind,
               "ids": d.get("ids") if isinstance(d, dict) else None}
        acc.append(row)
    retries = [{"iteration": t.iteration, "node": f"{t.loop_node}.{t.node}" if t.loop_node else t.node,
                "attempt": t.attempt} for t in trs if t.kind == "retry"]
    ignored = [{"type": e.type, "note": e.note} for e in evs]
    return {"accepted": acc, "retries": retries, "ignored": ignored}


def load(name: str) -> dict[str, Any]:
    return json.loads((TRACES_DIR / f"{name}.json").read_text("utf-8"))


def _diff(exp: Any, act: Any, path: str) -> tuple[str, Any, Any] | None:
    if isinstance(exp, dict):
        if not isinstance(act, dict):
            return path, exp, act
        for k, v in exp.items():
            d = _diff(v, act.get(k), f"{path}.{k}")
            if d:
                return d
        return None
    return None if exp == act else (path, exp, act)


def first_divergence(expected: dict[str, Any], actual: dict[str, Any]) -> dict[str, Any] | None:
    """The first field where `actual` departs from `expected` (per section, in order), or None."""
    for section in ("accepted", "retries", "ignored"):
        if section not in expected:
            continue
        e, a = expected[section], actual.get(section) or []
        for i, row in enumerate(e):
            if i >= len(a):
                return {"section": section, "row": i, "field": "(row)", "expected": row, "actual": None}
            d = _diff(row, a[i], "")
            if d:
                return {"section": section, "row": i, "field": d[0].lstrip("."), "expected": d[1], "actual": d[2],
                        "actualRow": a[i]}
        if len(a) > len(e):
            return {"section": section, "row": len(e), "field": "(row)", "expected": None, "actual": a[len(e)]}
    return None


def describe(div: dict[str, Any]) -> str:
    return (f"{div['section']} row {div['row']}, field {div['field']}: expected {div['expected']!r}, "
            f"actual {div['actual']!r}" + (f" (actual row {div['actualRow']})" if "actualRow" in div else ""))
