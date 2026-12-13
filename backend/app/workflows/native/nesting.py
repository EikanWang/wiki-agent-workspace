"""Nested coordinates: a node path that passes through workflow Agent nodes names a node of the pinned child revision.

`tune/roundAgent/attempts/build/analyze` in `optimize@1` is the node `analyze` of `candidate@1`, reached through
`optimize/tune/roundAgent` (which calls `round-cycle@1`) and `round-cycle/attempts/build` (which calls `candidate@1`).
Each step uses the exact revision the caller names: from the run's pinned closure when a run is given (a restart or a
later revision of a dependency never changes what a historical run resolves), else from the saved revisions. A step
into a workflow the principal may not see, or into a revision that is not available, stops at the caller's path.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from sqlalchemy import select

from ...models import WfRun
from .grammar import all_nodes


class NestingProblem(Exception):
    def __init__(self, code: str, message: str, status: int, **details: Any):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details


def _child_pins(db: Any, run: str | None, ident: str, defs: dict[str, Any]) -> dict[str, Any] | None:
    """The pins a descendant invocation of `run` recorded for `ident` (its packages), with the root's closure."""
    if not run:
        return None
    wid, _, rev = ident.rpartition("@")
    with db.read() as s:
        r = s.scalars(select(WfRun).where(WfRun.root_id == run, WfRun.wf_id == wid, WfRun.revision == int(rev))
                      .order_by(WfRun.created_at)).first()
        own = json.loads(r.resolved_json) if r is not None and r.resolved_json else {}
    return {**own, "_definitions": defs}


def descend(engine: Any, d: dict[str, Any], path: list[str], pins: dict[str, Any] | None, *, run: str | None = None,
            visible: Callable[[str], bool] | None = None) -> tuple[dict[str, Any], list[str], dict[str, Any] | None,
                                                                     list[dict[str, Any]]]:
    """(the definition that owns the node, its node path there, that definition's pins, the ancestry of calls)."""
    ancestry: list[dict[str, Any]] = []
    while d.get("schemaVersion") == 4 and len(path) > 1:
        nodes = all_nodes(d)
        cut = next((i for i in range(1, len(path)) if (nodes.get("/".join(path[:i])) or {}).get("kind") == "workflowAgent"),
                   None)
        if cut is None:
            break
        site = "/".join(path[:cut])
        ref = nodes[site]["workflow"]
        ident = f"{ref['id']}@{ref['revision']}"
        here = {"workflow": d["id"], "revision": d["revision"], "node": site, "calls": dict(ref)}
        if visible is not None and not visible(ref["id"]):
            raise NestingProblem("no_binding", f"{d['id']} revision {d['revision']}, node {site}: no such node", 404)
        defs = (pins or {}).get("_definitions") or {}
        child = (defs.get(ident) or {}).get("definition") if pins is not None else None
        if child is None and pins is None:
            child = engine.resolver(ref["id"], ref["revision"])
        if not isinstance(child, dict):
            raise NestingProblem("dependency_unavailable", f"{d['id']} revision {d['revision']}, node {site} calls {ident}, "
                                                           f"which is not available on this host", 409, path=site,
                                 workflow=dict(ref))
        ancestry.append(here)
        pins = _child_pins(engine.db, run, ident, defs) if run else None
        d, path = child, path[cut:]
    return d, path, pins, ancestry


def lexical(ancestry: list[dict[str, Any]], d: dict[str, Any], path: list[str]) -> str:
    """The full lexical path: `optimize/tune/roundAgent → round-cycle/attempts/build → candidate/analyze`."""
    return " → ".join([f"{a['workflow']}/{a['node']}" for a in ancestry] + [f"{d.get('id')}/{'/'.join(path)}"])
