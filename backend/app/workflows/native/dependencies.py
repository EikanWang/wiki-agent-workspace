"""The definitions a composite workflow reaches through its calls, as one dependency graph.

A `workflowAgent` names an exact child revision (`id@revision`), so a dependency is installed at exactly that
revision: an absent one is stored as it is, an identical one is kept, and a different one stored under the same
identity is a conflict (a caller never silently runs other bytes than the ones it was saved with). A portable project
carries its root and every reachable definition (callees first), each with its layout.
"""

from __future__ import annotations

import json
from typing import Any, Iterator

from sqlalchemy import select

from ...db import new_id
from ...models import WfDefinition
from .grammar import walk


class DependencyConflict(Exception):
    def __init__(self, ident: str, message: str):
        super().__init__(message)
        self.ident = ident


def calls(d: dict[str, Any]) -> Iterator[tuple[str, int]]:
    """The (id, revision) each call of `d` names, in node order (once each)."""
    seen: set[tuple[str, int]] = set()
    for _, n, _ in walk(d):
        ref = n.get("workflow") if n.get("kind") == "workflowAgent" else None
        if isinstance(ref, dict) and isinstance(ref.get("id"), str) and isinstance(ref.get("revision"), int):
            key = (ref["id"], ref["revision"])
            if key not in seen:
                seen.add(key)
                yield key


def reachable(resolver: Any, d: dict[str, Any]) -> list[dict[str, Any]]:
    """Every definition `d` reaches (not `d` itself), callees first; one that cannot be resolved is left out (the
    caller's validation reports it at the call)."""
    out: dict[tuple[str, int], dict[str, Any]] = {}
    active: set[tuple[str, int]] = {(str(d.get("id")), d.get("revision"))}  # type: ignore[arg-type]

    def visit(x: dict[str, Any]) -> None:
        for key in calls(x):
            if key in out or key in active:
                continue  # a cycle is the validator's to report
            child = resolver(*key)
            if not isinstance(child, dict):
                continue
            active.add(key)
            visit(child)
            active.discard(key)
            out[key] = child

    visit(d)
    return list(out.values())


def _canon(d: Any) -> str:
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def install(db: Any, releases: dict[str, Any], resolver: Any, d: dict[str, Any], source: str) -> bool:
    """Store `d` at exactly its revision (validated against the stored definitions it calls); True when stored, False
    when the identical revision is there already. DependencyConflict when other content holds that revision; a
    ValueError with the problems when it is invalid."""
    from ..definition import prepare

    ident = f"{d.get('id')}@{d.get('revision')}"
    with db.read() as s:
        row = s.scalar(select(WfDefinition).where(WfDefinition.wf_id == d.get("id"),
                                                  WfDefinition.revision == d.get("revision")))
        if row is not None:
            if _canon(json.loads(row.definition_json)) == _canon(d):
                return False
            raise DependencyConflict(ident, f"{ident} is stored already with other content: a caller of {ident} "
                                            f"would run other bytes than the ones it was saved with")
    _, p = prepare(d, releases, resolver)
    if p.errors:
        raise ValueError(p.errors)
    with db.write() as s:
        s.add(WfDefinition(id=new_id(), wf_id=d["id"], revision=d["revision"], title=d.get("title"),
                           definition_json=json.dumps(d), source=source))
    return True
