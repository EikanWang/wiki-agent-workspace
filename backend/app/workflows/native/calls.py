"""Composition (schema 4): a `workflowAgent` node calls a child workflow as a separate invocation on the one scheduler.

A child invocation is a `wf_runs` row of its own (its parent, its root, its depth and its lexical call path), whose id
is derived from the caller's logical operation (`{caller}:{loop}:{iteration}:{node}`; the caller's own id is derived
the same way, so the operation carries the whole invocation ancestry). The parent's waiting state, the child row, its
input versions and its start transition commit in the caller's one conditional transaction. A caller inside a Fork
parks only its arm: the next runnable arm continues, and the caller waits at the Join when none can.

A child runs from the definition its root pinned (`_definitions` of the root's snapshot: exact bytes and SHA-256),
against the root's adapters (one world, one clock). A caller waiting on child invocations drives them (a single worker
drives the whole tree); a child that ends seals its result (`output_json`) and delivers it to its caller: under the
caller's lock, the result is validated (a declared return, exactly the public outputs, each of its type) and the
mapped output versions, the selected route and the once-only consumption record (`wf_returns`) commit together. A
second delivery is recorded as a duplicate and changes nothing. A child that ends `failed` or `blocked` puts its
caller in the same state with a sanitized cause (the child, its call path and its code, never its error text) and
fences the caller's other pending children.

Every executable activation (control nodes, leaves, waits, calls and End; not Loop containers) of a root and all its
descendants is charged once, by operation id, against the root's work budget (`maxActivations`); the next activation
past it stops `blocked / root_budget_exhausted` with the last verified state kept.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from typing import Any

from sqlalchemy import func, select

from ...db import utcnow
from ...models import WfCharge, WfData, WfOperation, WfReturn, WfRun, WfTransition, WfWait
from . import runtime as rt
from .grammar import MAX_DEPTH, call_contract, visibility
from .types import check

NAMESPACE = uuid.UUID("5d1f1d9e-3c55-4f0e-9a43-7f0c2b9a6e41")
BUDGET_CODE = "root_budget_exhausted"
DENIED = "access_denied"  # the principal that started the run may not (or no longer) call a child
TERMINAL = ("completed", "partial", "blocked", "failed")


def child_id(op_id: str) -> str:
    """The durable invocation id of the call at `op_id` (unique on the parent invocation and its logical operation)."""
    return str(uuid.uuid5(NAMESPACE, op_id))


def lexical(run: Any, node: str | None = None) -> str:
    """`optimize/tune[1]/roundAgent`: the definition, the Loop and its iteration, and the node."""
    wf = run.definition.get("id")
    node = node or run.node
    return f"{wf}/{run.loop}[{run.iteration}]/{node}" if run.loop else f"{wf}/{node}"


def trace_path(run: Any, node: str | None = None) -> str:
    """The full lexical path of a node of `run`, through every caller (`a/x[1]/call → b/y[2]/call → c/leaf`)."""
    here = lexical(run, node)
    return f"{run.call_path} → {here}" if run.call_path else here


# --------------------------------------------------------------------------- the root work budget
def charge(a: Any) -> bool:
    """Charge this activation against its root's budget (once per operation); False when the run was stopped."""
    engine, run = a.engine, a.run
    root = run.root or run.id
    limit = int(engine._policy(run).get("maxActivations") or 0)
    with engine.db.write() as s:
        if s.get(WfCharge, a.op_id) is not None:
            return True
        used = s.scalar(select(func.count()).select_from(WfCharge).where(WfCharge.root_id == root)) or 0
        over = bool(limit) and used >= limit
        if not over:
            s.add(WfCharge(op_id=a.op_id, root_id=root, run_id=run.id, node=a.path[:64]))
    if over:
        engine._terminal(run, "blocked", BUDGET_CODE,
                         f"{trace_path(run)}: the root invocation used all of its {limit} node activations",
                         None, extra={"limit": limit, "used": used, "root": root, "path": trace_path(run)})
        fence(engine, run.id)
        return False
    return True


def charges(engine: Any, root: str) -> int:
    with engine.db.read() as s:
        return s.scalar(select(func.count()).select_from(WfCharge).where(WfCharge.root_id == root)) or 0


# --------------------------------------------------------------------------- enter
def launch(a: Any) -> None:
    """Start the child invocation of the call at the cursor, atomically with the caller's waiting state."""
    engine, run, n = a.engine, a.run, a.node
    ref = n["workflow"]
    ident = f"{ref['id']}@{ref['revision']}"
    here = trace_path(run)
    pinned = (run.resolved.get("_definitions") or {}).get(ident)
    if not isinstance(pinned, dict):
        raise rt._Halt("unknown_workflow", f"{here}: {ident} is not among the definitions this run pinned", path=here)
    who = run.resolved.get("_principal")
    if not _may(engine, who, ref["id"]):  # each hop: the current host policy, for the principal that started the run
        raise rt._Halt(DENIED, f"{here}: the principal {who or 'author'} may not call this child workflow", path=here)
    child = pinned["definition"]
    if rt.sha(child) != pinned.get("sha256"):
        raise rt._Halt("definition_changed", f"{here}: the pinned bytes of {ident} do not match their digest", path=here)
    limit = int(engine._policy(run).get("maxCallDepth") or MAX_DEPTH)
    if run.depth + 1 > limit:
        raise rt._Halt("depth_exceeded", f"{here}: calling {ident} makes the call depth {run.depth + 1}, above the limit "
                                         f"{limit} (the root counts as 1)", path=f"{here} → {ident}")
    h = call_contract(child, a.reg)
    if h is None:
        raise rt._Halt("child_invalid", f"{here}: {ident} has no single End with typed outputs", path=here)
    refs = {port: r for port, did in n["in"].items()
            if (r := a.ref(did, port, required=port not in h.inputs or h.inputs[port].required)) is not None}
    rt._authorize(a, h, refs)  # a child receives only mapped, authorized inputs
    clean, problems = rt.check_inputs(a.reg, child, {port: r.value for port, r in refs.items()})
    literals: dict[str, Any] = {}
    for did, rec in child["data"].items():
        if "literal" in rec:
            literals[did], dd = rt.bind_artifacts(a.reg, rec["literal"], {"ref": rec["type"]}, f"data.{did}.literal")
            problems += dd
    if problems:
        raise rt._Halt("invalid_input", f"{here}: the inputs of {ident} do not satisfy its contract", path=here,
                       diagnostics=problems)
    cid = child_id(a.op_id)
    with engine.db.read() as s:
        existing = s.scalar(select(WfRun.id).where(WfRun.call_key == a.op_id))
    policy = engine._policy(run)
    defs = run.resolved.get("_definitions") or {}
    resolved = rt.resolve_pins(engine, child, definitions=defs)
    resolved["_policy"] = dict(policy)
    if who:
        resolved["_principal"] = who
    root = run.root or run.id
    resolved["_call"] = {"parent": run.id, "root": root, "operation": a.op_id, "path": here, "depth": run.depth + 1,
                         "workflow": dict(ref), "sha256": pinned["sha256"]}
    vis = visibility(child, a.reg)
    rows: list[WfData] = []
    state: dict[str, str] = {}
    for did, rec in child["data"].items():
        if "input" in rec and rec["input"] in clean:
            v, src = clean[rec["input"]], "input"
        elif "literal" in rec:
            v, src = literals[did], "literal"
        else:
            continue
        r = WfData(id=rt.new_id(), run_id=cid, seq=len(rows) + 1, data_id=did, scope="", iteration=0, type_name=rec["type"],
                   sha256=rt.sha(v), value_json=rt._dumps(v), source=src, node=None, port=rec.get("input"), op_id=None,
                   origin=a.origin)
        rows.append(r)
        state[did] = r.id
    with engine.db.read() as s:
        prow = s.get(WfRun, run.id)
        assert prow is not None
        mode, fixture, adapter_json = prow.mode, prow.fixture, prow.adapter_json
    bound = {port: r.audit for port, r in refs.items()}

    def hook(s: Any) -> None:
        if existing is not None:
            return  # the invocation was created already: it is reused, never started twice
        s.add(WfRun(id=cid, wf_id=child["id"], revision=child["revision"], definition_json=rt._dumps(child),
                    resolved_json=rt._dumps(resolved), mode=mode, fixture=fixture, adapter_json=adapter_json,
                    inputs_json=rt._dumps(clean), state_json=rt._dumps({"data": state, "origin": a.origin}),
                    world_json=None, status="running", node=child["entry"], iteration=0, attempt=1, version=0,
                    autopilot=False, release=a.reg.release, ledger_json="{}", parent_id=run.id, root_id=root,
                    call_key=a.op_id, depth=run.depth + 1, call_path=here))
        s.flush()
        for r in rows:
            s.add(r)
        s.add(WfTransition(run_id=cid, seq=1, kind="start", node=child["entry"], iteration=0,
                           decision_json=rt._dumps({**resolved["_identity"], "mode": mode,
                                                    "digest": resolved["_release"]["digest"], "caller": run.id,
                                                    "operation": a.op_id, "path": here, "depth": run.depth + 1,
                                                    "inputs": {r.port: rt._audit(r, a.reg, vis) for r in rows
                                                               if r.source == "input"}})))
        if s.get(WfOperation, a.op_id) is None:
            s.add(WfOperation(op_id=a.op_id, run_id=run.id, node=a.path, iteration=run.iteration, handler=h.name[:64],
                              status="started", attempts=1))

    decision: dict[str, Any] = {"child": existing or cid, "workflow": dict(ref), "sha256": pinned["sha256"], "path": here,
                                "depth": run.depth + 1, "inputs": bound, **({"reused": True} if existing else {})}
    values: dict[str, Any] = dict(attempt=1, status="waiting")
    fk = rt.fork_state(a.state)
    if fk and fk["current"] is not None:  # only this arm waits: the next runnable arm continues
        arm = fk["current"]
        fk["parked"][arm] = {"node": run.node, "op": a.op_id, "child": existing or cid}
        fk["current"] = None
        info: dict[str, Any] = {"fork": fk["node"], "parked": arm}
        target = a.next_arm(fk, info)
        values |= dict(node=target, status="waiting" if target == fk["join"] else "running")
        decision["arm"] = info
    a.commit(values, [dict(kind="call", loop_node=run.loop, iteration=run.iteration, node=run.node, handler=h.name[:64],
                           op_id=a.op_id, outcome="started", note=f"call {ident}", decision_json=decision)], hook=hook)


# --------------------------------------------------------------------------- execute
async def settle(engine: Any, run_id: str) -> bool:
    """Drive the child invocations `run_id` waits on and deliver each sealed return it has not consumed; True when the
    caller moved (a return was consumed, or a child's failure stopped it)."""
    before = engine.load(run_id).version
    with engine.db.read() as s:
        done = set(s.scalars(select(WfReturn.child_run_id).where(WfReturn.parent_run_id == run_id)))
        kids = [k for k in s.scalars(select(WfRun.id).where(WfRun.parent_id == run_id)
                                     .order_by(WfRun.created_at, WfRun.call_key)) if k not in done]
    for kid in kids:
        if engine.load(kid).status in ("running", "waiting"):
            await engine.drive(kid)  # a child that ends delivers its return itself
        if engine.load(kid).status in TERMINAL:
            await deliver(engine, kid, notify=True)
        if engine.load(run_id).version != before:
            return True
    return False


# --------------------------------------------------------------------------- return
def _site(parent: Any, op: str) -> tuple[str, str | None] | None:
    """Where the call `op` is pending in `parent`: (its node, its Fork arm or None); None once the caller moved on."""
    try:
        _, loop, it, node = op.split(":", 3)
    except ValueError:
        return None
    if (parent.loop or "-") != loop or str(parent.iteration) != it:
        return None
    fk = (parent.state or {}).get("fork")
    for arm, p in ((fk or {}).get("parked") or {}).items():
        if p.get("op") == op:
            return p["node"], arm
    if parent.status == "waiting" and parent.node == node:
        return node, None
    return None


def _duplicate(engine: Any, parent_id: str, child: Any, note: str) -> None:
    with engine.db.write() as s:
        ret = s.get(WfReturn, child.id)
        if ret is not None:
            ret.duplicates += 1
        seq = s.scalar(select(func.max(WfTransition.seq)).where(WfTransition.run_id == parent_id)) or 0
        s.add(WfTransition(run_id=parent_id, seq=seq + 1, kind="duplicate", op_id=child.call_key, outcome=child.status,
                           note=note, decision_json=rt._dumps({"child": child.id, "path": child.call_path})))


async def deliver(engine: Any, child_id_: str, notify: bool = False) -> bool:
    """Consume the sealed result of a child invocation in its caller (once). `notify`: the scheduler's own
    notification (silent once consumed); otherwise a redelivery, which is recorded as a duplicate."""
    from ..engine import Conflict

    with engine.db.read() as s:
        row = s.get(WfRun, child_id_)
        if row is None or row.parent_id is None or row.status not in TERMINAL:
            return False
        child = _Child(row.id, row.parent_id, row.call_key or "", row.call_path, row.status, row.exit_reason,
                       json.loads(row.output_json) if row.output_json else {}, json.loads(row.definition_json))
    pid = child.parent
    async with engine._lock(pid):
        with engine.db.read() as s:
            consumed = s.get(WfReturn, child.id) is not None
        if consumed:
            if not notify:
                _duplicate(engine, pid, child, "a duplicate return of a consumed child result: not applied")
            return False
        parent = engine.load(pid)
        if parent.status in TERMINAL:
            return False  # the caller ended (and fenced its children): nothing consumes the result
        site = _site(parent, child.call_key)
        if site is None:
            _duplicate(engine, pid, child, "a return for a call the caller is no longer waiting on: not applied")
            return False
        node, arm = site
        try:
            if not _may(engine, parent.resolved.get("_principal"), str(child.definition.get("id"))):
                _deny(engine, dataclasses.replace(parent, node=node), child, parent.resolved.get("_principal"))
            elif child.status in ("failed", "blocked"):
                _propagate(engine, dataclasses.replace(parent, node=node), child)
            else:
                _consume(engine, dataclasses.replace(parent, node=node), child, arm, parent)
        except Conflict:
            return False
    if engine.load(pid).status in ("failed", "blocked"):
        fence(engine, pid)
    return True


@dataclasses.dataclass
class _Child:
    id: str
    parent: str
    call_key: str
    call_path: str | None
    status: str
    exit_reason: str | None
    output: dict[str, Any]
    definition: dict[str, Any]


def _next_seq(engine: Any, run_id: str) -> int:
    with engine.db.read() as s:
        return (s.scalar(select(func.max(WfTransition.seq)).where(WfTransition.run_id == run_id)) or 0) + 1


def _may(engine: Any, who: str | None, wf_id: str) -> bool:
    may = getattr(engine, "may_call", None)
    return may is None or bool(may(who, wf_id))


def _deny(engine: Any, view: Any, child: _Child, who: str | None) -> None:
    """The principal may no longer call the child: its result is consumed unused and the caller fails."""
    seq = _next_seq(engine, view.id)
    engine._terminal(view, "failed", DENIED, f"{child.call_path}: the principal {who or 'author'} may no longer call "
                                             f"this child workflow: its result is not used", child.call_key,
                     extra={"path": child.call_path, "code": DENIED},
                     rows=[WfReturn(child_run_id=child.id, parent_run_id=view.id, op_id=child.call_key, status=child.status,
                                    parent_seq=seq, duplicates=0, consumed_at=utcnow())])


def _propagate(engine: Any, view: Any, child: _Child) -> None:
    """A child that ended failed or blocked stops its caller in the same state with a sanitized cause."""
    code = child.exit_reason or child.status
    ident = f"{child.definition.get('id')}@{child.definition.get('revision')}"
    extra: dict[str, Any] = {"child": child.id, "path": child.call_path, "code": code, "workflow": ident}
    if child.output.get("effectKey"):
        extra["effectKey"] = child.output["effectKey"]
    seq = _next_seq(engine, view.id)
    engine._terminal(view, child.status, code, f"{child.call_path}: the child invocation {ident} ended {child.status} "
                                               f"({code})", child.call_key, extra=extra,
                     rows=[WfReturn(child_run_id=child.id, parent_run_id=view.id, op_id=child.call_key, status=child.status,
                                    parent_seq=seq, duplicates=0, consumed_at=utcnow())])


def _consume(engine: Any, view: Any, child: _Child, arm: str | None, parent: Any) -> None:
    """Validate the sealed result and commit the mapped outputs, the route and the consumption record together."""
    a = rt._Activation(engine, view)
    n = a.node
    h = call_contract(child.definition, a.reg)
    status = child.status
    outputs = child.output.get("outputs")
    problem = None
    if h is None:
        problem = "the child has no single End with typed outputs"
    elif status not in (child.definition.get("returns") or []) or status not in n["next"]:
        problem = f"the status {status!r} is not a declared return of this call"
    elif not isinstance(outputs, dict) or set(outputs) != set(h.outputs):
        problem = f"the result does not carry exactly the public outputs {sorted(h.outputs)}"
    else:
        for port, v in outputs.items():
            bad = check(v, {"ref": h.outputs[port].type}, a.reg.types, port)
            if bad:
                problem = f"{port}: {bad[0]['message']}"
                break
    seq = _next_seq(engine, view.id)
    consumed = WfReturn(child_run_id=child.id, parent_run_id=view.id, op_id=child.call_key, status=status,
                        parent_seq=seq, duplicates=0, consumed_at=utcnow())
    if problem is not None:
        engine._terminal(view, "failed", "invalid_output", f"{child.call_path}: {problem}", child.call_key,
                         extra={"child": child.id, "path": child.call_path, "code": "invalid_output"}, rows=[consumed])
        return
    assert h is not None and isinstance(outputs, dict)
    made = {port: a.write(did, outputs[port], "call", port) for port, did in n["out"].items()}
    a.rows.append(consumed)
    route = n["next"][status]
    decision = {"child": child.id, "status": status, "path": child.call_path, "seal": rt.sha(child.output),
                "outputs": made}
    fk = rt.fork_state(a.state)
    if arm is not None and fk is not None:
        fk["parked"].pop(arm, None)
        dest = route.get("node")
        if parent.status == "running" or fk["current"] is not None:
            # another arm holds the cursor (running, or waiting at its own Wait or call): this arm continues when it is
            # picked; the cursor and that arm's position are left alone
            if dest == fk["join"]:
                fk["done"].append(arm)
            else:
                fk["ready"][arm] = dest
            decision["arm"] = {"fork": fk["node"], "returned": arm}
            a.commit({}, [dict(kind="return", loop_node=view.loop, iteration=view.iteration, node=view.node,
                               handler=h.name[:64], op_id=a.op_id, outcome=status, route_json=route,
                               note=f"{status}: arm {arm} continues later", decision_json=decision)],
                     (a.op_id, "done", {"status": status}))
            return
        fk["current"] = arm
    a.advance(status, route, decision, note=status, handler=h.name[:64], op=(a.op_id, "done", {"status": status}),
              kind="return")


# --------------------------------------------------------------------------- stop
def fence(engine: Any, run_id: str) -> list[str]:
    """Stop every pending descendant of a caller that ended: its waits are cancelled and it ends `blocked / fenced`
    (it never writes again; its last verified state is kept)."""
    out: list[str] = []
    with engine.db.read() as s:
        kids = list(s.scalars(select(WfRun.id).where(WfRun.parent_id == run_id, WfRun.status.in_(("running", "waiting")))))
    for kid in kids:
        out += fence(engine, kid)
        with engine.db.write() as s:
            for w in s.scalars(select(WfWait).where(WfWait.run_id == kid, WfWait.status == "active")):
                w.status, w.resolved_at = "cancelled", utcnow()
        try:
            run = engine.load(kid)
            if run.status in ("running", "waiting"):
                engine._terminal(run, "blocked", "fenced", f"{run.call_path}: the caller ended; this invocation was fenced")
                out.append(kid)
        except Exception:  # pragma: no cover - a concurrent end
            pass
    return out


# --------------------------------------------------------------------------- inspection
def _call_iteration(key: str | None) -> int | None:
    """The caller's Loop iteration in a call key (`run:loop:iteration:node`; `-` outside a Loop)."""
    parts = (key or "").split(":")
    return int(parts[-2]) if len(parts) >= 4 and parts[-2].isdigit() else None


STEP_KINDS = ("retry", "enter", "repeat", "node", "call", "return", "wait", "resume", "timeout", "exit", "end", "duplicate",
              "late", "fail", "block")


def _step_path(wf: str, call_path: str | None, loop: str | None, it: int, node: str | None) -> str | None:
    if not node:
        return None
    here = f"{wf}/{loop}[{it}]/{node}" if loop else f"{wf}/{node}"
    return f"{call_path} → {here}" if call_path else here


def tree(engine: Any, root_id: str, visible: Any = None) -> dict[str, Any]:
    """The invocation tree of a root: each invocation's workflow, status, call path, depth, the operation that
    created it, its return (consumed, duplicates), its ordered steps (each with its full lexical path) and its
    children, in creation order. `visible(wf_id)`: an invocation of a workflow the viewer may not see is an opaque
    reference (no name, path, route or error) and so are its descendants."""
    with engine.db.read() as s:
        rows = list(s.scalars(select(WfRun).where(WfRun.root_id == root_id).order_by(WfRun.created_at, WfRun.call_key)))
        if not rows:
            r = s.get(WfRun, root_id)
            rows = [r] if r is not None else []
        ids = [r.id for r in rows]
        rets = {r.child_run_id: r for r in s.scalars(select(WfReturn).where(WfReturn.child_run_id.in_(ids)))}
        steps: dict[str, list[WfTransition]] = {}
        for t in s.scalars(select(WfTransition).where(WfTransition.run_id.in_(ids)).order_by(WfTransition.seq)):
            steps.setdefault(t.run_id, []).append(t)
        used = s.scalar(select(func.count()).select_from(WfCharge).where(WfCharge.root_id == root_id)) or 0
        bound: dict[str, list[dict[str, Any]]] = {}  # a child's run inputs / a caller's mapped outputs, by version
        returned: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for v in s.scalars(select(WfData).where(WfData.run_id.in_(ids), WfData.source.in_(("input", "call")))
                           .order_by(WfData.seq)):
            ver = {"data": v.data_id, "port": v.port, "version": v.id, "seq": v.seq, "type": v.type_name,
                   "sha256": v.sha256}
            if v.source == "input":
                bound.setdefault(v.run_id, []).append(ver)
            elif v.op_id:
                returned.setdefault((v.run_id, v.op_id), []).append(ver)
    nodes: dict[str, dict[str, Any]] = {}
    hidden: set[str] = set()
    for r in rows:
        if (r.parent_id in hidden) or (visible is not None and not visible(r.wf_id)):
            hidden.add(r.id)
    concealed = {r.call_key for r in rows if r.id in hidden and r.call_key}  # the caller's steps name no hidden child
    for r in rows:
        if r.id in hidden:
            nodes[r.id] = {"run": None, "restricted": True, "children": []}
            continue
        ret = rets.get(r.id)
        nodes[r.id] = {
            "run": r.id, "workflow": {"id": r.wf_id, "revision": r.revision}, "status": r.status,
            "exitReason": r.exit_reason, "depth": r.depth or 1, "path": r.call_path, "operation": r.call_key,
            "parent": r.parent_id, "iteration": r.iteration, "parentIteration": _call_iteration(r.call_key),
            "activeNode": r.node if r.status in ("running", "waiting") else None,
            "inputs": bound.get(r.id, []) if r.parent_id else [],
            "returned": returned.get((r.parent_id, r.call_key), []) if r.parent_id and r.call_key else [],
            "retries": sum(1 for t in steps.get(r.id, []) if t.kind == "retry"),
            "return": ({"status": ret.status, "parentSeq": ret.parent_seq, "duplicates": ret.duplicates} if ret else None),
            "steps": [{"seq": t.seq, "kind": t.kind, "loop": t.loop_node, "iteration": t.iteration, "node": t.node,
                       "path": _step_path(r.wf_id, r.call_path, t.loop_node, t.iteration, t.node), "outcome": t.outcome,
                       "note": None if t.op_id in concealed else t.note,
                       **({"restricted": True} if t.op_id in concealed else {})}
                      for t in steps.get(r.id, []) if t.kind in STEP_KINDS],
            "children": []}
    top: dict[str, Any] | None = None
    for r in rows:
        if r.parent_id and r.parent_id in nodes:
            nodes[r.parent_id]["children"].append(nodes[r.id])
        elif r.id == root_id or r.parent_id is None:
            top = nodes[r.id]
    if top is not None:
        top["activations"] = used
    return top or {}
