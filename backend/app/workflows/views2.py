"""The author's view of a schema-2 run (requirements V7, acceptance/Skills.md E13).

A schema-2 run is shown whole to the host (no `?as=`) and to the reviewer principal. `?as=author` reduces it the way
§5.3 rule 4 reduces what the gates hand on: role-private material — a reviewer's reasons, a researcher's queries and
logs, a role's memory — stays with the trusted steps that may read it.

    run detail   a state field only trusted steps read (its `readers` are restricted) keeps its records but loses
                 their `reason`, `query`, `queries`, `log`, `notes` and `memory` values; every tool call keeps its
                 tool, decision and refusal reason but not its arguments
    traces       the raw requests and replies are audit material: each invocation keeps its identity, role, node and
                 iteration, and says how many requests and replies it had
"""

from __future__ import annotations

from typing import Any

from ..errors import bad_request

PRIVATE_KEYS = frozenset({"reason", "query", "queries", "log", "logs", "notes", "memory"})
RESTRICTED = "restricted"
VIEWERS = ("author", "reviewer")


def viewer(as_: str | None) -> str | None:
    """None (the host's whole view) or the principal a schema-2 view is reduced for."""
    if as_ is None or as_ == "reviewer":
        return None
    if as_ not in VIEWERS:
        raise bad_request(f"unknown observer principal {as_!r} (simulated principals: {', '.join(VIEWERS)})", "BAD_VIEWER")
    return as_


def _strip(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: (RESTRICTED if k in PRIVATE_KEYS and x not in (None, "", [], {}) else _strip(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_strip(x) for x in v]
    return v


def run_view(reg: Any, out: dict[str, Any]) -> dict[str, Any]:
    fields = getattr(reg, "fields", None) or {}
    state = out.get("state")
    if isinstance(state, dict):
        out["state"] = {k: (_strip(v) if getattr(fields.get(k), "readers", None) is not None else v)
                        for k, v in state.items()}
    for inv in out.get("invocations") or []:
        inv["authz"] = [{k: v for k, v in a.items() if k != "args"} for a in inv.get("authz") or []]
    out["viewer"] = "author"
    return out


def traces_view(traces: list[dict[str, Any]]) -> dict[str, Any]:
    return {"viewer": "author", "traces": [
        {**{k: t[k] for k in ("invocation", "role", "node", "iteration")}, "requests": len(t.get("requests") or []),
         "replies": len(t.get("replies") or []), "content": RESTRICTED} for t in traces]}
