"""Call-site authorization and reduced views of a composite run (requirements V7, contracts/Composition.md I and J
"Privileges", H.5; modules/05-Agents.md, 08-Inspection.md).

The delegation rule of this host:

    naming      A call site may name a child workflow only when the principal who makes the change (the request's
                `?as=`, default `author`) may see that child and everything it calls in turn. For that principal a
                workflow it may not see is not there: save, import, validate, the drafts it reads and the Agent
                switch / extract previews and commits (including the call sites an extraction moves into its new
                child) resolve calls through `resolver(ctx, as_)`, which reports such a call as `unknown_workflow`,
                exactly as for an id that is not stored.
    launch      A run records the principal that started it (`_principal` among the pins of its root, inherited by
                every child invocation). A run whose closure reaches a workflow that principal may not see is refused
                before anything runs (409 CHILD_NOT_ACCESSIBLE, naming only the caller's own call sites).
    each hop    Current host policy is checked again whenever a child invocation is created and whenever its sealed
                result is consumed: when the principal may no longer see the child, the caller ends `failed /
                access_denied` and the child is not started (or its result is not used).

What a principal may not see is also kept out of what it reads: a hidden child's pinned definition, its run id and
anything that names it in the caller's run, data, replay and trace records become a restricted label, and an export
leaves its definition out (`restricted` counts what was left out).
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from ..deps import AppContext
from ..errors import conflict
from ..models import WfRun
from . import library
from .native import dependencies as deps
from .native.grammar import all_nodes

RESTRICTED = "restricted"


class ScopedResolver:
    """The stored revisions a principal may call: one it may not see resolves to nothing."""

    def __init__(self, ctx: AppContext, base: Any, as_: str | None):
        self.ctx, self.base, self.as_ = ctx, base, as_
        self.max_depth = getattr(base, "max_depth", None)

    def __call__(self, wf_id: str, revision: int) -> dict[str, Any] | None:
        if not library.visible(self.ctx, wf_id, self.as_):
            return None
        return self.base(wf_id, revision)


def resolver(ctx: AppContext, as_: str | None) -> Any:
    from .routes import engine

    base = engine(ctx).resolver
    return ScopedResolver(ctx, base, as_) if library.store(ctx).index()["hidden"] else base


def blocked_sites(ctx: AppContext, as_: str | None, d: dict[str, Any], direct_too: bool = True,
                  prefix: str = "") -> list[dict[str, Any]]:
    """Each call site of `d` through which it reaches a workflow `as_` may not see (the hidden one is not named).
    `direct_too=False`: content the principal supplied or moves, validated through `resolver(ctx, as_)`, where a site
    naming a hidden workflow is already `unknown_workflow` (reporting it here as well would tell hidden from absent)."""
    idx = library.store(ctx).index()
    if not idx["hidden"] and not idx["revoked"]:
        return []
    from .routes import engine

    base = engine(ctx).resolver
    run = lambda w: library.allowed(ctx, w, as_, "execution")  # noqa: E731
    out = []
    for key, n in all_nodes(d).items():
        ref = n.get("workflow") if isinstance(n, dict) and n.get("kind") == "workflowAgent" else None
        if not isinstance(ref, dict) or not isinstance(ref.get("id"), str):
            continue
        ident = f"{ref['id']}@{ref.get('revision')}"
        direct = not library.visible(ctx, ref["id"], as_)
        if direct and not direct_too:
            continue
        direct = direct or not run(ref["id"])
        child = None if direct else base(ref["id"], ref.get("revision"))  # not stored: validation reports it
        if direct or (isinstance(child, dict) and any(not run(str(x.get("id"))) for x in deps.reachable(base, child))):
            out.append({"path": prefix + "nodes." + ".nodes.".join(key.split("/")) + ".workflow", "site": key.split("/"),
                        "code": "child_not_accessible", "severity": "error",
                        "message": f"{key} calls {ident}, which is not a workflow you may call"
                                   if direct else f"{key} calls {ident}, which reaches a workflow you may not call"})
    return out


def refuse_hidden(ctx: AppContext, as_: str | None, d: dict[str, Any], direct_too: bool = True) -> None:
    sites = blocked_sites(ctx, as_, d, direct_too)
    if sites:
        raise conflict("CHILD_NOT_ACCESSIBLE", f"{d.get('id')}: " + "; ".join(x["message"] for x in sites[:3]),
                       problems=sites)


def record_principal(ctx: AppContext, rid: str, as_: str | None) -> None:
    """Pin the principal that started the root run `rid` (before it is driven)."""
    who = library.viewer_of(as_)
    with ctx.db.write() as s:
        row = s.get(WfRun, rid)
        if row is not None:
            pins = json.loads(row.resolved_json)
            pins["_principal"] = who
            row.resolved_json = json.dumps(pins)


def may_call(ctx: AppContext) -> Any:
    """The engine's hop check: whether the principal a run was started by may still call the workflow `wf_id`."""
    return lambda who, wf_id: library.allowed(ctx, wf_id, who or "author", "execution")


# --------------------------------------------------------------------------- reduced views
def hidden_runs(ctx: AppContext, rid: str, as_: str | None) -> set[str]:
    """The invocations of the tree of `rid` the principal may not see: a hidden workflow's run and all below it."""
    if not library.store(ctx).index()["hidden"]:
        return set()
    with ctx.db.read() as s:
        r = s.get(WfRun, rid)
        if r is None:
            return set()
        root = r.root_id or r.id
        rows = list(s.execute(select(WfRun.id, WfRun.parent_id, WfRun.wf_id)
                              .where((WfRun.root_id == root) | (WfRun.id == root))).all())
    parent = {i: p for i, p, _ in rows}
    hidden = {i for i, _, w in rows if not library.visible(ctx, w, as_)}
    for i in list(parent):
        p = parent[i]
        while p is not None and i not in hidden:
            if p in hidden:
                hidden.add(i)
            p = parent.get(p)
    return hidden


def scrub(obj: Any, ids: set[str]) -> Any:
    """`obj` with every string that names one of the run ids `ids` replaced by the restricted label."""
    if not ids:
        return obj
    if isinstance(obj, str):
        return RESTRICTED if any(i in obj for i in ids) else obj
    if isinstance(obj, list):
        return [scrub(x, ids) for x in obj]
    if isinstance(obj, dict):
        return {k: scrub(v, ids) for k, v in obj.items()}
    return obj


def reduce_run(ctx: AppContext, rid: str, as_: str | None, out: dict[str, Any]) -> dict[str, Any]:
    """A run record without what the principal may not see of its hidden child invocations."""
    ids = hidden_runs(ctx, rid, as_)
    resolved = out.get("resolved")
    if isinstance(resolved, dict) and isinstance(resolved.get("_definitions"), dict):
        defs = resolved["_definitions"]
        keep = {k: v for k, v in defs.items() if library.visible(ctx, k.rsplit("@", 1)[0], as_)}
        if len(keep) != len(defs):
            out["resolved"] = {**resolved, "_definitions": keep, "_restricted": len(defs) - len(keep)}
    if not ids:
        return out
    with ctx.db.read() as s:
        keys = {k for k in s.scalars(select(WfRun.call_key).where(WfRun.id.in_(ids))) if k}
    for t in out.get("transitions") or []:
        if t.get("opId") in keys:
            t["decision"], t["note"], t["restricted"] = {"restricted": True}, None, True
    return scrub(out, ids | keys)


def reduce(ctx: AppContext, rid: str, as_: str | None, obj: Any) -> Any:
    """Any other record of a run (its data, replay, traces) with the hidden invocations' ids restricted."""
    ids = hidden_runs(ctx, rid, as_)
    if not ids:
        return obj
    with ctx.db.read() as s:
        keys = {k for k in s.scalars(select(WfRun.call_key).where(WfRun.id.in_(ids))) if k}
    return scrub(obj, ids | keys)


def reduce_project(ctx: AppContext, as_: str | None, p: dict[str, Any]) -> dict[str, Any]:
    """An export without the definitions of the workflows the principal may not see."""
    got = p.get("dependencies")
    if not isinstance(got, list):
        return p
    keep = [x for x in got if library.visible(ctx, str((x.get("workflow.json") or {}).get("id")), as_)]
    if len(keep) == len(got):
        return p
    out = {**p, "restricted": {"dependencies": len(got) - len(keep)}}
    if keep:
        out["dependencies"] = keep
    else:
        out.pop("dependencies")
    return out
