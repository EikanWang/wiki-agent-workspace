"""Agent Studio runs on the reused engine: launch, reads, waits and replies, debug gates and assertions, Rounds and
historical forks, and the usage of a run.

A Studio run is an ordinary native run of `workflows.engine.Engine` (`wf_runs` and the rest), started from the
realised release of one immutable workflow revision (`host.Host.ensure_release`). The Studio ledger adds only its
own facts: the launch (`run_meta`, keyed by the actor's request id so an interrupted launch is replayed under the
same run id), admitted replies (`wait_admission`), debug gates and verdicts (`gate`, `check_result`), the Round
boundaries a fork may restart from (`boundary`, `branch_origin`) and provider dispatch / usage (written by
`host.LocalModel`). Every read of a run's data, routes and Rounds is the engine's own (`native/service.py`).
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import nullcontext
from typing import Any, Callable, Coroutine

from sqlalchemy import func, select

from ..errors import ApiError
from ..models import WfCharge, WfData, WfOperation, WfRun, WfTransition, WfWait
from ..workflows.engine import DefinitionError
from ..workflows.native import calls
from ..workflows.native import service as nsvc
from ..workflows.native.grammar import all_nodes, inputs_of, optional_inputs
from ..workflows.native.types import check as check_value
from . import access, catalogview, checks, compose, release, service
from . import data as data_mod
from . import usage as usage_mod
from .host import Host
from .impls import expr
from .release import canonical, digest_of
from .service import bad, conflict, missing, rejected

TERMINAL = ("completed", "partial", "blocked", "failed")
REPLY_EVENT = "studio.reply"
FORK_TTL = 600.0


# ====================================================================== launch
RETRIES = "$retries"  # run_meta.inputs: the retry limit a launch selected (no port name starts with $)


def run_machine(meta: Any) -> dict[str, Any] | None:
    """The machine frozen into a run (a run_meta row), None: this server (or a store not yet at schema 10)."""
    raw = meta["machine"] if "machine" in meta.keys() else None
    return json.loads(raw) if raw else None


def launch(host: Host, actor: str, body: dict[str, Any], machine: dict[str, Any] | None = None, *,
           force: tuple[str, str, str] | None = None) -> dict[str, Any]:
    """Start a run of one workflow revision with frozen inputs (`inputs`: port → input version). Idempotent by
    `requestId`: a replay returns the same run, and an interrupted launch is completed under the reserved id.
    `machine`: the machine the run runs on (`machine.for_launch`, resolved by the route), frozen into the run.
    `force`: internal mission dispatch (attempt, mission, workspace), never taken from the launch body.
    A mission only reserves here; its driver starts the reservation after checking the board again."""
    project, rev_id = body.get("project"), body.get("revision")
    mode = body.get("mode", "normal")
    cap = "debug" if mode == "debug" else "run"

    def check(db):
        service.require_cap(db, actor, project, cap)
        row = service.revision_row(db, actor, rev_id)
        if row["project_id"] != project or row["kind"] != "workflow":
            raise rejected("select a workflow revision of this project", "invalid_revision", location="revision")
        if mode not in ("normal", "debug"):
            raise bad("mode is normal or debug", location="mode")
        compose.check_launch(db, rev_id)  # a call cycle or depth stored by an older build dispatches nothing
        catalogview.check_launch(db, rev_id)  # a pinned Skill whose bytes are gone: refused, nothing substituted
        _check_bindings(db, actor, project, rev_id)
    host.session.read(check)
    rel, wf_id = _release(host, rev_id)
    d = host.definition(wf_id)
    live = live_problems(host.engine.releases[rel])
    if live:
        raise rejected(live[0]["message"], live[0]["code"], live, location=live[0]["path"])
    if mode == "debug" and body.get("plan") is not None:
        _check_units(host, rel, body["plan"])
    budget = body.get("budget", service.DEFAULT_BUDGET)
    if not (type(budget) is int and 0 < budget <= service.MAX_BUDGET):
        raise bad(f"budget is 1..{service.MAX_BUDGET} activations", location="budget")
    retries = body.get("retries")
    if retries is not None and not (type(retries) is int and 0 <= retries <= service.MAX_RETRIES):
        raise bad(f"retries is 0..{service.MAX_RETRIES} per activation", location="retries")
    probs = usage_mod.limit_problems(body.get("limits"), host.engine.releases[rel].metadata.get("providers") or {},
                                     usage_mod.attempt_bounds(service.MAX_BUDGET, service.DEFAULT_RETRIES,
                                                              service.MAX_RETRIES))
    if probs:
        raise rejected(probs[0]["message"], probs[0]["code"], probs, location=probs[0]["path"])

    def reserve(db):
        def make():
            ports = inputs_of(d)
            given = body.get("inputs") or {}
            if not isinstance(given, dict):
                raise bad("inputs maps run input names to input versions", location="inputs")
            values: dict[str, Any] = {}
            for name in given:
                if name not in ports:
                    raise rejected(f"{name} is not an input of this workflow", "unknown_input", location=f"inputs.{name}")
            optional = optional_inputs(d)
            for name, did in ports.items():
                vid = given.get(name)
                if vid is None and name in optional:
                    continue  # an optional run input left out is absent
                if vid is None:
                    raise rejected(f"the run input {name} is required (freeze it first)", "missing_input",
                                   location=f"inputs.{name}")
                iv = db.execute("SELECT * FROM input_version WHERE ver_id=?", (vid,)).fetchone()
                if iv is None or iv["project_id"] != project:
                    raise rejected(f"{vid} is not a frozen input of this project", "unknown_input_version",
                                   location=f"inputs.{name}")
                if iv["type"] != d["data"][did]["type"]:
                    raise rejected(f"{name} takes {d['data'][did]['type']}, the input version is {iv['type']}",
                                   "incompatible_type", location=f"inputs.{name}")
                probs = data_mod.input_problems(db, rev_id, name, iv)
                if probs:
                    raise rejected(probs[0]["message"], probs[0]["code"], probs, location=f"inputs.{name}")
                values[name] = vid
            if retries is not None:
                values[RETRIES] = retries
            plan = body.get("plan")
            if plan is not None and not db.execute("SELECT 1 FROM debug_plan WHERE plan_id=? AND project_id=?",
                                                   (plan, project)).fetchone():
                raise missing("debug plan not found")
            if plan is not None and mode != "debug":
                raise bad("a debug plan needs mode debug", location="plan")
            rid = "run-" + service.new_id()
            db.execute("INSERT INTO run_meta(run_id,project_id,root_rev,release,mode,actor,budget_limit,inputs,plan_id,"
                       "origin,session_id,state,created_seq,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (rid, project, rev_id, rel, mode, actor, budget, canonical(values), plan,
                        body.get("origin", "launch"), body.get("session"), "launching", service.tick(db), time.time()))
            if machine:
                db.execute("UPDATE run_meta SET machine=? WHERE run_id=?", (canonical(machine), rid))
            if force is not None:
                attempt, mission, workspace = force
                db.execute("INSERT INTO force_dispatch(attempt_id,mission_id,run_id,workspace) VALUES(?,?,?,?)",
                           (attempt, mission, rid, workspace))
            return {"run": rid, "revision": rev_id, "release": rel, "mode": mode}
        # the machine is resolved from the request (or the assignment) by the route: a replay keeps the first one
        return service.receipt(db, actor, "force-launch" if force else "launch", body.get("requestId"),
                               {k: v for k, v in service.strip_key(body).items() if k != "machine"}, make)
    res = host.session.write(reserve)
    if force:
        # The mission driver checks pause and cancellation again after the reservation, then
        # calls start_reserved. Recovery follows the same path, including for paused missions.
        return dict(res, status=status_of(host, res['run']))
    start_reserved(host, res["run"])
    return dict(res, status=status_of(host, res["run"]))


def live_problems(reg: Any) -> list[dict[str, Any]]:
    """Why this release's live Agents (a Model of the host agent-CLI provider) cannot be called on this host now:
    checked at launch, and again at every call (`impls.hostcli`)."""
    from .impls import hostcli

    provs = reg.metadata.get("providers") or {}
    out: list[dict[str, Any]] = []
    for name, h in sorted(reg.handlers.items()):
        if h.role is None:
            continue
        prof = reg.model_profile(h.role.model)
        if (provs.get(prof.get("provider")) or {}).get("impl") == hostcli.IMPL:
            out += [dict(p, message=f"{h.title}: {p['message']}") for p in
                    hostcli.problems(prof.get("settings") or {}, f"agents.{h.title}.model")]
    return out


def _release(host: Host, rev_id: str) -> tuple[str, str]:
    try:
        return host.ensure_release(rev_id)
    except release.RealiseError as exc:
        raise rejected("the revision cannot be realised", "unrealisable", exc.problems) from None


def start_reserved(host: Host, rid: str, mark: bool = True, *, permitted: Callable | None = None) -> None:
    """Start the engine run of a reserved launch exactly once (its id is the reservation's). `mark=False` leaves
    the launch `launching` for a caller that finishes it later (a branch, until it was moved to its boundary)."""
    meta = host.session.read(lambda db: db.execute("SELECT * FROM run_meta WHERE run_id=?", (rid,)).fetchone())
    if meta is None or meta["state"] == "started":
        return
    with host.db.read() as s:
        exists = s.get(WfRun, rid) is not None
    if not exists:
        rel, wf_id = host.ensure_release(meta["root_rev"])
        d = host.definition(wf_id)
        vals = json.loads(meta["inputs"])
        pinned = {"maxActivations": meta["budget_limit"]}
        if RETRIES in vals:
            pinned["retries"] = vals.pop(RETRIES)
        if run_machine(meta):  # a step on a machine may run several of its commands
            from . import machine as machine_mod
            pinned["attemptTimeoutSeconds"] = int(run_machine(meta).get("timeoutSeconds")
                                                  or machine_mod.DEFAULT_TIMEOUT) * machine_mod.STEP_COMMANDS
        inputs = host.session.read(lambda db: {n: json.loads(db.execute("SELECT value FROM input_version WHERE ver_id=?",
                                                                       (v,)).fetchone()[0]) for n, v in vals.items()})
        try:
            # A mission pause/stop and the first engine commit share the reentrant store write lock.
            # Resolve the release and the inputs above without holding it.
            with host.session.lock if permitted else nullcontext():
                if permitted and not host.session.read(permitted):
                    return
                host.engine.start(d, inputs, mode="fixture", adapters=host.adapters(), run_id=rid,
                                  policy=pinned)
        except DefinitionError as exc:
            raise rejected("the run inputs do not fit the workflow", "invalid_inputs", exc.problems) from None
    if mark:
        host.session.write(lambda db: db.execute("UPDATE run_meta SET state='started' WHERE run_id=?", (rid,)))


async def drive(host: Host, rid: str) -> str:
    """Drive a run (and its child invocations) until it waits, is held at a gate or ends."""
    return await host.engine.drive(rid)


async def tick(host: Host, *, exclude_roots: set[str] | None = None) -> list[str]:
    """Time out the waits whose deadline passed on the store's clock and drive each run tree that moved (the
    engine leaves a timed-out native run for its driver); the root runs driven. The store reads run in a worker
    thread, the engine's tick and drives on its event loop."""
    def waiting():
        with host.db.read() as s:
            before = {w.run_id for w in s.scalars(select(WfWait).where(WfWait.status == "active"))}
            return {r.id: r.root_id or r.id for r in s.scalars(select(WfRun).where(WfRun.id.in_(before)))}

    def running():
        with host.db.read() as s:
            return sorted({roots[r.id] for r in s.scalars(select(WfRun).where(WfRun.id.in_(list(roots))))
                           if r.status == "running"})
    roots = await asyncio.to_thread(waiting)
    await host.engine.tick(exclude_roots=exclude_roots)
    moved = [r for r in await asyncio.to_thread(running) if not exclude_roots or r not in exclude_roots]
    for root in moved:
        await drive(host, root)
    return moved


def _check_bindings(db, actor: str, project: str, rev_id: str) -> None:
    """Every revision a launch reaches through its pins, checked against the launching principal's grants: one whose
    definition is hidden from it is an invalid binding, refused before anything is reserved or dispatched. The error
    names only the caller's own site, never what lies behind it."""
    gone = access.hidden(db, actor, project)
    if not gone:
        return
    for site, dep in release._pins(db, rev_id):
        stack, seen = [dep], set()
        while stack:
            r = stack.pop()
            row = release._rev(db, r) if r not in seen else None
            seen.add(r)
            if row is None:
                continue
            if row["def_id"] in gone:
                raise rejected("a definition this revision binds is not available to you: nothing was dispatched",
                               "binding_denied", [service.diag(site, "binding_denied", "this binding reaches a "
                                                               "definition you may not use")], location=site)
            stack.extend(d for _, d in release._pins(db, r))


def recover(host: Host) -> list[str]:
    """After a restart: complete interrupted launches. (The engine's own `recover` resumes the runs.)"""
    from .host import interrupt_dispatches
    unresolved = set()
    def fence(db):
        host.dispatch_epoch += 1
        return interrupt_dispatches(db, unresolved)
    host.deferred_roots = host.session.write(fence)
    host.unresolved_roots = unresolved & host.deferred_roots
    # The mission driver reconciles its own reservations. A cancelled attempt must be discarded
    # before an interrupted launch can start. Other Studio launches recover as usual.
    rids = host.session.read(lambda db: [r[0] for r in db.execute(
        "SELECT run_id FROM run_meta WHERE state='launching' AND run_id NOT IN (SELECT run_id FROM force_dispatch)")])
    from . import forks

    branches = set(forks.recover(host))
    for rid in rids:
        if rid not in branches:
            start_reserved(host, rid)
    return rids


RECOVERY_HOLD = ('Provider ownership is unknown. Check that the previous worker has stopped, then cancel the '
                 'mission on its board or cancel the standalone run in Studio. Review outputs before starting again.')


async def resume_deferred(ctx, host: Host, stopped: set[str]) -> None:
    """Resume only roots deferred at startup, once the previous worker has left its provider call."""
    if not host.deferred_roots:
        return
    from .host import interrupt_dispatches
    from . import force_runtime
    from ..workflows.routes import _spawn
    unresolved = set()
    held = await asyncio.to_thread(host.session.write, interrupt_dispatches, unresolved)
    host.unresolved_roots = unresolved & held & host.deferred_roots
    drivers = ctx.extra.setdefault('studio_recovery', {})

    async def resume(rid):
        status = await asyncio.to_thread(status_of, host, rid)
        if status in TERMINAL:
            host.deferred_roots.discard(rid)
            return
        if rid in await asyncio.to_thread(force_runtime.enforce_stops, host):
            return
        host.deferred_roots.discard(rid)
        try:
            await drive(host, rid)
            await force_runtime.run_changed(ctx, host, rid)
        except (Exception, asyncio.CancelledError):
            host.deferred_roots.add(rid)
            raise

    for rid in host.deferred_roots - held - stopped:
        key = (host, rid)
        if key not in drivers:
            task = drivers[key] = _spawn(ctx, resume(rid))
            task.add_done_callback(lambda _, key=key: drivers.pop(key, None))


# ====================================================================== reads
def meta_row(host: Host, actor: str, rid: str, cap: str = "read"):
    def get(db):
        row = db.execute("SELECT * FROM run_meta WHERE run_id=?", (rid,)).fetchone()
        if row is None:
            raise missing("run not found")
        service.require_cap(db, actor, row["project_id"], cap)
        if release._rev(db, row["root_rev"])["def_id"] in access.hidden(db, actor, row["project_id"]):
            raise missing("run not found")
        return row
    return host.session.read(get)


def viewer(actor: str, host: Host | None = None, project: str | None = None) -> str:
    """The view `actor` reads restricted values in: with a project, its current grants decide (`access.viewer`)."""
    if host is not None and project is not None:
        return host.session.read(access.viewer, actor, project)
    return "reviewer" if actor == service.REVIEWER else "author"


def status_of(host: Host, rid: str) -> str:
    with host.db.read() as s:
        r = s.get(WfRun, rid)
        return r.status if r is not None else "launching"


def _tree(host: Host, rid: str) -> list[WfRun]:
    with host.db.read() as s:
        return list(s.scalars(select(WfRun).where(WfRun.root_id == rid).order_by(WfRun.depth, WfRun.created_at)))


def get_run(host: Host, actor: str, rid: str) -> dict[str, Any]:
    meta = meta_row(host, actor, rid)
    tree = _tree(host, rid)
    root = next((r for r in tree if r.id == rid), None)
    out: dict[str, Any] = {"run": rid, "project": meta["project_id"], "revision": meta["root_rev"],
                           "release": meta["release"], "mode": meta["mode"], "origin": meta["origin"],
                           "budget": {"limit": meta["budget_limit"], "used": _charged(host, rid)},
                           "inputs": {k: v for k, v in json.loads(meta["inputs"]).items() if k != RETRIES},
                           "retries": json.loads(meta["inputs"]).get(RETRIES, service.DEFAULT_RETRIES),
                           "state": meta["state"],
                           "machine": run_machine(meta)}
    if root is None:
        return dict(out, status="launching")
    if actor == service.OWNER and root.status not in TERMINAL and rid in host.unresolved_roots:
        out['recoveryHold'] = RECOVERY_HOLD
    gone = access.hidden_runs(host, actor, meta, tree)
    if gone:  # an invocation of a definition hidden from the actor leaves no entry and no charge in its views
        tree = [r for r in tree if r.id not in gone]
        with host.db.read() as s:
            out["budget"]["used"] -= len(list(s.scalars(select(WfCharge.op_id).where(WfCharge.run_id.in_(list(gone))))))
    out |= {"status": root.status, "exitReason": root.exit_reason, "error": root.error_code,
            "node": root.node, "loop": root.loop_node, "round": root.iteration,
            "outputs": _seen_outputs(host, root, actor, meta["project_id"]),
            "invocations": [{"run": r.id, "parent": r.parent_id, "depth": r.depth, "callPath": r.call_path,
                             "status": r.status, "exitReason": r.exit_reason, "node": r.node, "round": r.iteration,
                             "workflow": host.session.read(_rev_of_realised, r.wf_id)} for r in tree if r.id != rid],
            **_gates(host, rid),
            "waits": waits(host, actor, rid)}
    return access.shown(host, actor, meta, out)


def _gates(host: Host, rid: str) -> dict[str, Any]:
    from . import debug

    held = debug.held_gates(host, rid)
    return {"gate": held[0] if held else None, "gates": held}


def _seen_outputs(host: Host, root: WfRun, actor: str, project: str) -> Any:
    raw = json.loads(root.output_json) if root.output_json else None
    if not isinstance(raw, dict):
        return raw
    d = json.loads(root.definition_json)
    reg = host.engine.reg(d)
    end = raw.get("outputs") if isinstance(raw.get("outputs"), dict) else None
    if end is None:
        return raw
    shown = {}
    types = _end_types(d)
    for k, v in end.items():
        shown[k] = nsvc.seen(reg, v, types.get(k, "Text"), viewer(actor, host, project)) if k in types else v
    return dict(raw, outputs=shown)


def _end_types(d: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for n in all_nodes(d).values():
        if n.get("kind") == "end":
            # A formatting End reads Text but publishes a document. Apply visibility to the output type.
            for port, did in (n.get("out") or n.get("in") or {}).items():
                rec = d["data"].get(did) or {}
                if rec.get("type"):
                    out[port] = rec["type"]
    return out


def _rev_of_realised(db, wf_id: str) -> str | None:
    row = db.execute("SELECT rev_id FROM realised_definition WHERE wf_id=?", (wf_id,)).fetchone()
    return row[0] if row else None


def _charged(host: Host, rid: str) -> int:
    with host.db.read() as s:
        return len(list(s.scalars(select(WfCharge.op_id).where(WfCharge.root_id == rid))))


def events(host: Host, actor: str, rid: str, after: int = 0, limit: int = 1000) -> list[dict[str, Any]]:
    """The committed transitions of a run and its invocations in commit order (the run's event log), after the
    cursor `after`, at most `limit` (a page). A transition is one committed engine step: a page never shows part of
    one, and its last checkpoint is never split (a page may hold more than `limit` transitions)."""
    from . import debug

    meta = meta_row(host, actor, rid)
    tree = {r.id: r for r in _tree(host, rid)}
    for gone in access.hidden_runs(host, actor, meta, list(tree.values())):
        tree.pop(gone)
    with host.db.read() as s:
        rows = list(s.scalars(select(WfTransition).where(WfTransition.run_id.in_(list(tree)), WfTransition.id > after)
                              .order_by(WfTransition.id).limit(limit)))
        while rows:  # a page ends with a whole checkpoint: the rest of a trailing commit is added, never cut
            nxt = s.scalar(select(WfTransition).where(WfTransition.run_id.in_(list(tree)), WfTransition.id > rows[-1].id)
                           .order_by(WfTransition.id).limit(1))
            if nxt is None or not debug.joined(rows[-1], nxt):
                break
            rows.append(nxt)
    out = []
    for t in rows:
        out.append({"cursor": t.id, "run": t.run_id, "callPath": tree[t.run_id].call_path, "seq": t.seq, "kind": t.kind,
                    "loop": t.loop_node, "round": t.iteration, "node": t.node, "handler": t.handler,
                    "attempt": t.attempt, "op": t.op_id, "outcome": t.outcome, "note": t.note,
                    "route": json.loads(t.route_json) if t.route_json else None})
    return access.shown(host, actor, meta, access.opaque_calls(host, actor, meta, out))


def data(host: Host, actor: str, rid: str, invocation: str | None = None) -> dict[str, Any]:
    """Every data version of the run (or one of its invocations), as the actor may see it (`native/service.run_data`)."""
    meta = meta_row(host, actor, rid)
    target = _member(host, rid, invocation, access.hidden_runs(host, actor, meta, _tree(host, rid)))
    return access.shown(host, actor, meta, nsvc.run_data(host.engine, target, viewer(actor, host, meta["project_id"])))


def round_view(host: Host, actor: str, rid: str, round_: int | None = None, loop: str | None = None,
               invocation: str | None = None) -> dict[str, Any]:
    """One Round as it was committed (`native/service.replay`): nothing newer than the Round is substituted."""
    meta = meta_row(host, actor, rid)
    gone = access.hidden_runs(host, actor, meta, _tree(host, rid))
    target = _member(host, rid, invocation, gone)
    try:
        return access.shown(host, actor, meta, access.without_calls(nsvc.replay(
            host.engine, target, viewer(actor, host, meta["project_id"]), round_, loop), gone))
    except nsvc.ServiceError as exc:
        raise ApiError(exc.status, exc.code.lower(), str(exc)) from None


def invocation_tree(host: Host, actor: str, rid: str) -> dict[str, Any]:
    """The invocation tree of a run (`native/calls.tree`), each invocation naming the authored workflow revision it
    runs ({id: definition, revision: number}) instead of its realised id."""
    meta = meta_row(host, actor, rid)
    tree = calls.tree(host.engine, rid, access.visible_wf(host, actor, meta))

    def authored(node: dict[str, Any]) -> None:
        w = node.get("workflow")
        if isinstance(w, dict) and w.get("id") in host.origins:
            o = host.origins[w["id"]]
            node["workflow"] = {"id": o["id"], "revision": o["revision"]}
        for c in node.get("children") or []:
            authored(c)
    authored(tree)
    gone = access.hidden_runs(host, actor, meta, _tree(host, rid))
    if gone:  # an invocation hidden from the actor leaves no node, count or charge in the tree

        def prune(node: dict[str, Any]) -> None:
            node["children"] = [c for c in node.get("children") or [] if not c.get("restricted")]
            for c in node["children"]:
                prune(c)
        prune(tree)
        with host.db.read() as s:
            tree["activations"] -= len(list(s.scalars(select(WfCharge.op_id).where(WfCharge.run_id.in_(list(gone))))))
    return access.shown(host, actor, meta, {"root": rid, "selected": rid, "tree": tree})


def _member(host: Host, rid: str, invocation: str | None, hidden: set[str] = frozenset()) -> str:
    if invocation is None:
        return rid
    if invocation not in {r.id for r in _tree(host, rid)} or invocation in hidden:
        raise missing("no such invocation of this run")
    return invocation


def list_runs(host: Host, actor: str, project: str) -> list[dict[str, Any]]:
    def rows(db):
        service.require_cap(db, actor, project, "read")
        gone = access.hidden(db, actor, project)
        return [r for r in db.execute("SELECT m.run_id, m.root_rev, m.mode, m.origin, m.created_seq, r.def_id "
                                      "FROM run_meta m JOIN revision r ON r.rev_id=m.root_rev WHERE m.project_id=? "
                                      "ORDER BY m.created_seq DESC", (project,)).fetchall() if r[5] not in gone]
    return [{"run": r[0], "revision": r[1], "mode": r[2], "origin": r[3], "status": status_of(host, r[0])}
            for r in host.session.read(rows)]


# ====================================================================== waits and replies
def waits(host: Host, actor: str, rid: str) -> list[dict[str, Any]]:
    tree = _tree(host, rid)
    gone = access.hidden_runs(host, actor, meta_row(host, actor, rid), tree)
    ids = [r.id for r in tree if r.id not in gone]
    with host.db.read() as s:
        ws = list(s.scalars(select(WfWait).where(WfWait.run_id.in_(ids), WfWait.status == "active")))
    out = []
    for w in ws:
        corr = json.loads(w.correlation_json)
        h = _wait_handler(host, w)
        out.append({"wait": w.id, "run": w.run_id, "node": w.node, "op": w.op_id, "handler": h.name if h else None,
                    "callPath": author_path(_call_path(host, w.run_id)), "round": w.iteration,
                    "prompt": next(iter(corr.values()), None), "grant": _grant(h), "reply": h.config.get("reply") if h else None,
                    "event": w.event_type, "label": h.title if h else w.node,
                    **({"purpose": h.config["purpose"]} if h and h.config.get("purpose") else {})})
    return out


def _wait_handler(host: Host, w: WfWait) -> Any:
    with host.db.read() as s:
        op = s.get(WfOperation, w.op_id)
    return host.engine.reg(host.engine.load(w.run_id)).handlers.get(op.handler) if op is not None else None


def _call_path(host: Host, run_id: str) -> str | None:
    with host.db.read() as s:
        r = s.get(WfRun, run_id)
        return r.call_path if r is not None else None


def _grant(h: Any) -> str:
    return (h.config.get("grant") if h is not None else None) or "answer"


async def reply(host: Host, actor: str, rid: str, body: dict[str, Any],
                spawn: Callable[[Coroutine[Any, Any, str]], Any] | None = None) -> dict[str, Any]:
    """Answer a clarification or decide an approval. Each admitted reply is recorded once (by requestId); the first
    one delivered wins the wait, a later one is rejected without effect. The store reads and writes run in a worker
    thread; only the engine's delivery and drive run on its event loop. With `spawn` the run is driven by the
    coroutine it is handed (a tracked background driver) and the reply answers once it is recorded and delivered: the steps it unblocks (a
    machine job of minutes or hours) do not hold the request."""
    adm = await asyncio.to_thread(_admit_reply, host, actor, rid, body)
    if "replayed" in adm:
        return adm
    from . import force_runtime
    if not await asyncio.to_thread(host.session.read, force_runtime.accepts_input, rid):
        await asyncio.to_thread(host.session.write, lambda db: db.execute(
            "UPDATE wait_admission SET state='fenced',reason='assignment stopped' WHERE adm_id=?", (adm['admission'],)))
        raise conflict('The assignment has stopped.', 'wait_closed')
    res = await host.engine.deliver_event(REPLY_EVENT, {**adm["corr"], "value": adm["value"],
                                                        "replyId": adm["admission"], "actor": actor}, adm["channel"],
                                          drive=spawn is None)
    won = bool(res.get("resumed"))
    await asyncio.to_thread(_settle_reply, host, rid, adm, won)
    if spawn is None:
        await drive(host, rid)
    else:
        async def go() -> str:
            await host.engine.drive_resumed(res.get("resumed") or [])
            return await drive(host, rid)
        spawn(go())
    return {"admission": adm["admission"], "state": "won" if won else "fenced",
            "status": await asyncio.to_thread(status_of, host, rid)}


def _settle_reply(host: Host, rid: str, adm: dict[str, Any], won: bool) -> None:
    host.session.write(lambda db: db.execute("UPDATE wait_admission SET state=?, reason=? WHERE adm_id=?",
                                             ("won" if won else "fenced", None if won else "no open wait matched",
                                              adm["admission"])))
    host.session.write(_turn, rid, "answer" if adm["grant"] == "answer" else "reply", None,
                       {"wait": adm["wait"], "value": adm["value"]})


def _admit_reply(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Check and admit one reply (`reply`): the replayed answer, or the admission with what its delivery needs."""
    from . import force_runtime
    meta = meta_row(host, actor, rid)
    wid = body.get("wait")
    found = next((w for w in waits(host, actor, rid) if w["wait"] == wid), None)
    key = body.get("requestId")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("a reply needs a requestId", location="requestId")
    if found is not None and found.get("purpose") == "clarification":
        raise rejected("a clarification question is answered through its answers route", "wrong_purpose",
                       location="wait")
    if found is not None and found["event"] != REPLY_EVENT:
        # resolved only by its provider's delivery (the operator's inbox), never by a person's reply
        raise rejected(f"{found['node']} waits for the external event {found['event']}; a reply cannot resolve it",
                       "external_event", location="wait")

    def admit(db):
        service.require_cap(db, actor, meta["project_id"], found["grant"] if found else "answer")
        prev = db.execute("SELECT * FROM wait_admission WHERE actor=? AND request_key=?", (actor, key)).fetchone()
        dg = digest_of({"wait": wid, "value": body.get("value")})
        if prev is not None:
            if prev["digest"] != dg:
                raise conflict("requestId already used with another reply", "request_conflict")
            return {"admission": prev["adm_id"], "state": prev["state"], "replayed": True}
        if found is None or not force_runtime.accepts_input(db, rid):
            raise conflict("the wait is not open (answered, expired or cancelled)", "wait_closed")
        aid = "wa_" + service.new_id()[:16]
        db.execute("INSERT INTO wait_admission(adm_id,run_id,op_id,actor,request_key,digest,kind,body,state,seq) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)", (aid, found["run"], found["op"], actor, key, dg,
                                                   "approval" if found["grant"] == "approve" else "answer",
                                                   canonical({"value": body.get("value")}), "admitted", service.tick(db)))
        return {"admission": aid, "state": "admitted"}
    adm = host.session.write(admit)
    if adm.get("replayed"):
        return adm
    with host.db.read() as s:
        w = s.get(WfWait, wid)
        corr = json.loads(w.correlation_json)
        channel = w.channel
    reg = host.engine.reg(host.engine.load(w.run_id))
    h = _wait_handler(host, w)
    value = body.get("value")
    problems = check_value(value, {"ref": h.config["reply"]}, reg.types, "value")
    if problems:
        host.session.write(lambda db: db.execute("UPDATE wait_admission SET state='rejected', reason=? WHERE adm_id=?",
                                                 (problems[0]["message"], adm["admission"])))
        raise rejected(problems[0]["message"], problems[0]["code"], problems, location="value")
    return {"admission": adm["admission"], "corr": corr, "channel": channel, "value": value, "wait": wid,
            "grant": found["grant"]}


PROVIDER = "external-provider"  # request_receipt.actor of the delivery records: a delivery id is the provider's own


def external_events(db) -> dict[str, tuple[str, ...]]:
    """The external events an installed Wait capability declares, with their correlation fields: every event but
    the reply event (Approval, Clarification and every other person's decision arrive only as replies)."""
    out: dict[str, tuple[str, ...]] = {}
    for r in db.execute("SELECT descriptor FROM capability WHERE kind='wait' ORDER BY ref"):
        d = json.loads(r[0])
        if d.get("event") and d["event"] != REPLY_EVENT:
            out.setdefault(d["event"], tuple(d.get("eventCorrelation") or ()))
    return out


async def deliver(host: Host, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """The project's fake-provider inbox (the operator's or test harness's side; it needs `admin`): one external
    event {event, payload, deliveryId, run, requestId, observations?} into the synthetic world of one of the
    project's runs. `event` is one an installed Wait declares (never the reply event) and `payload` holds exactly
    its correlation fields. `observations` are the rows the provider reports with it: they are recorded by
    `observations.add_observations` in the transaction that admits the delivery, so the state and its notification
    land together. The event then enters the engine inbox under its deliveryId, where it resolves the matching Wait
    now or one that registers later. A deliveryId enters a run's world once: a replay returns the first answer, the
    same id with another body is a conflict. The delivery record (who delivered what into which run, the inbox
    event and the runs it resumed) stays in `request_receipt` as the audit; an interrupted delivery is finished by
    its replay."""
    from . import force_runtime, observations

    key, did, rid = body.get("requestId"), body.get("deliveryId"), body.get("run")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("a delivery needs a requestId", location="requestId")
    if not (isinstance(did, str) and service.REQUEST_KEY.fullmatch(did)):
        raise bad("deliveryId must be 1-80 safe characters", location="deliveryId")
    event, payload, obs = body.get("event"), body.get("payload"), body.get("observations") or []
    request = digest_of({"project": project, **service.strip_key(body)})
    scope = f"delivery:{rid}"

    def admit(db):
        service.require_cap(db, actor, project, "admin")
        mine = db.execute("SELECT digest FROM request_receipt WHERE actor=? AND scope='delivery' AND request_key=?",
                          (actor, key)).fetchone()
        if mine is not None and mine["digest"] != request:
            raise conflict("requestId already used with another request", "request_conflict")
        row = db.execute("SELECT project_id FROM run_meta WHERE run_id=?", (rid,)).fetchone() \
            if isinstance(rid, str) else None
        if row is None or row["project_id"] != project:
            raise missing("run not found in this project")
        known = external_events(db)
        if event not in known:
            raise rejected(f"{event!r} is not an external event an installed Wait declares "
                           f"(external events: {', '.join(sorted(known)) or 'none'})", "unknown_event", location="event")
        fields = known[event]
        if not (isinstance(payload, dict) and set(payload) == set(fields)
                and all(isinstance(v, str) and v for v in payload.values())):
            raise rejected(f"the payload of {event} is exactly its correlation fields {', '.join(fields)} (text)",
                           "bad_payload", location="payload")
        if not isinstance(obs, list):
            raise bad("observations is a list of rows", location="observations")
        dg = digest_of({"event": event, "payload": payload, "observations": obs})
        prev = db.execute("SELECT digest, response FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
                          (PROVIDER, scope, did)).fetchone()
        if prev is not None:
            if prev["digest"] != dg:
                raise conflict(f"delivery {did} was already delivered into {rid} with another body",
                               "delivery_conflict")
            return json.loads(prev["response"])
        if not force_runtime.accepts_input(db, rid):
            raise conflict('The assignment has stopped.', 'wait_closed')
        added = observations.add_observations(db, actor, project, {"rows": obs})["added"] if obs else []
        pending = {"pending": True, "observations": [a["id"] for a in added], "deliveredBy": actor}
        db.execute("INSERT INTO request_receipt(actor,scope,request_key,digest,response,seq) VALUES(?,?,?,?,?,?)",
                   (PROVIDER, scope, did, dg, canonical(pending), service.tick(db)))
        return dict(pending, fresh=True)

    adm = await asyncio.to_thread(host.session.write, admit)  # store work in a worker thread, the engine's on its loop
    if not adm.get("pending"):
        return dict(adm, replayed=True)
    channel = await asyncio.to_thread(lambda: host.engine.load(rid).channel)
    # Replays of a pending receipt have already passed admission, possibly before a stop.
    if not await asyncio.to_thread(host.session.read, force_runtime.accepts_input, rid):
        raise conflict('The assignment has stopped.', 'wait_closed')
    res = await host.engine.deliver_event(event, {**payload, "deliveryId": did}, channel,
                                          account=payload.get("providerAccount"), delivery_id=did)
    await drive(host, rid)
    status = await asyncio.to_thread(status_of, host, rid)
    out = {"run": rid, "deliveryId": did, "event": event, "inboxEvent": res["event"], "resumed": res["resumed"],
           "inbox": res["status"], "observations": adm["observations"], "deliveredBy": adm["deliveredBy"],
           "status": status}

    def record(db):
        seq = service.tick(db)
        db.execute("UPDATE request_receipt SET response=?, seq=? WHERE actor=? AND scope=? AND request_key=? "
                   "AND json_extract(response,'$.pending') IS NOT NULL", (canonical({**out, "seq": seq}), seq,
                                                                          PROVIDER, scope, did))
        first = db.execute("SELECT response FROM request_receipt WHERE actor=? AND scope=? AND request_key=?",
                           (PROVIDER, scope, did)).fetchone()["response"]
        db.execute("INSERT OR IGNORE INTO request_receipt(actor,scope,request_key,digest,response,seq) "
                   "VALUES(?,?,?,?,?,?)", (actor, "delivery", key, request, first, seq))
        return json.loads(first)
    done = await asyncio.to_thread(host.session.write, record)
    return done if adm.get("fresh") else dict(done, replayed=True)


def _turn(db, rid: str, kind: str, ver: str | None, body: dict[str, Any]) -> None:
    n = db.execute("SELECT coalesce(max(turn_no),0)+1 FROM turn WHERE run_id=?", (rid,)).fetchone()[0]
    db.execute("INSERT INTO turn(run_id,turn_no,kind,ver_id,body,seq) VALUES(?,?,?,?,?,?)",
               (rid, n, kind, ver, canonical(body), service.tick(db)))


def cancel(host: Host, actor: str, rid: str) -> dict[str, Any]:
    meta_row(host, actor, rid, "run")
    if status_of(host, rid) == 'launching':
        raise conflict('This run has not started yet. For a mission, cancel its assignment on the board.', 'run_launching')
    return cancel_tree(host, actor, rid)


def cancel_tree(host: Host, actor: str, rid: str) -> dict[str, Any]:
    """Stop an authorized run tree, also used to enforce a previously committed mission stop."""
    for r in sorted(_tree(host, rid), key=lambda r: -r.depth):
        if r.status not in TERMINAL:
            host.engine.end(r.id, "cancelled", f"{r.node}: cancelled by {actor}")
    return {"run": rid, "status": status_of(host, rid)}


# ====================================================================== debug plans, gates and assertions
RULE_KINDS = ("break", "assert")


def create_plan(host: Host, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """A debug plan: typed breakpoint and assertion rules at node sites ({id, kind: break | assert, site: node path
    ("Loop/A"), call?: the call path of one call site, round?: n, expr?: Boolean expression over the node's inputs
    (before) or committed outputs (after), phase?: before | after (a breakpoint holds before by default, an assertion
    checks after), perAttempt?: also hold every retry attempt of the operation, severity?: required |
    warning, pause?: a required assertion that does not pass holds the run, and the assertion fields of `checks`:
    check?: threshold | evidence | recurrence, target / operator / expected / unit, evidence, hypothesis / context /
    rejected, required, applicability})."""
    project = body.get("project")
    rules = body.get("rules")

    def make(db):
        service.require_cap(db, actor, project, "debug")
        if not isinstance(rules, list) or not rules:
            raise bad("rules is a non-empty list", location="rules")
        seen: set[str] = set()
        for i, r in enumerate(rules):
            if not isinstance(r, dict) or not isinstance(r.get("id"), str) or r["id"] in seen:
                raise bad("every rule has a distinct id", location=f"rules[{i}].id")
            seen.add(r["id"])
            if r.get("kind") not in RULE_KINDS:
                raise bad("kind is break or assert", location=f"rules[{i}].kind")
            if not isinstance(r.get("site"), str) or not r["site"]:
                raise bad("site is a node path", location=f"rules[{i}].site")
            if r.get("round") is not None and not (type(r["round"]) is int and r["round"] > 0):
                raise bad("round is a positive integer", location=f"rules[{i}].round")
            if r.get("phase") not in (None, "before", "after"):
                raise bad("phase is before or after", location=f"rules[{i}].phase")
            if r.get("perAttempt") not in (None, True, False):
                raise bad("perAttempt is a Boolean", location=f"rules[{i}].perAttempt")
            if r.get("expr") is not None or (r["kind"] == "assert" and checks.check_of(r) == "threshold"
                                              and r.get("target") is None):
                try:
                    expr.Parser(str(r.get("expr") or "")).parse()
                except expr.ExprError as exc:
                    raise rejected(str(exc), "invalid_expression", location=f"rules[{i}].expr") from None
            for msg, loc in checks.problems(r, f"rules[{i}]"):
                raise bad(msg, location=loc)
        dg = digest_of(rules)
        row = db.execute("SELECT plan_id FROM debug_plan WHERE project_id=? AND digest=?", (project, dg)).fetchone()
        if row:
            return {"plan": row[0], "digest": dg}
        pid = "dp_" + service.new_id()[:16]
        db.execute("INSERT INTO debug_plan(plan_id,project_id,rules,digest,created_by,created_seq) VALUES(?,?,?,?,?,?)",
                   (pid, project, canonical(rules), dg, actor, service.tick(db)))
        return {"plan": pid, "digest": dg}
    return host.session.write(make)


def _site(loop: str | None, node: str | None) -> str:
    return f"{loop}/{node}" if loop else str(node)


def author_path(call_path: str | None) -> str:
    """A call path as the author reads it: the call sites from the root (`Loop[2]/A → Local[1]/W`), without the
    realised workflow ids."""
    if not call_path:
        return ""
    return " → ".join(seg.split("/", 1)[1] if "/" in seg else seg for seg in call_path.split(" → "))


def _matches(host: Host, r: dict[str, Any], run: Any, loop: str | None, node: str | None, it: int) -> bool:
    if r["site"] != _site(loop, node):
        return False
    if r.get("round") is not None and r["round"] != it:
        return False
    if r.get("call") is not None and r["call"] != author_path(run.call_path):
        return False
    if r.get("workflow") is not None and r["workflow"] != host.session.read(_rev_of_realised, run.definition.get("id")):
        return False
    return True


def _values(host: Host, ids: list[str]) -> dict[str, Any]:
    if not ids:
        return {}
    with host.db.read() as s:
        return {r.id: json.loads(r.value_json) for r in s.scalars(select(WfData).where(WfData.id.in_(ids)))}


def _node_inputs(host: Host, run: Any) -> dict[str, Any]:
    d = run.definition
    scope = d["nodes"][run.loop]["nodes"] if run.loop else d["nodes"]
    n = scope.get(run.node) or {}
    want = {port: (run.state.get("data") or {}).get(did) for port, did in (n.get("in") or {}).items()}
    rows = _values(host, [v for v in want.values() if v])
    return {port: rows[v] for port, v in want.items() if v in rows}


def _node_outputs(host: Host, run_id: str, op_id: str | None) -> dict[str, Any]:
    if not op_id:
        return {}
    with host.db.read() as s:
        rows = list(s.scalars(select(WfData).where(WfData.run_id == run_id, WfData.op_id == op_id).order_by(WfData.seq)))
    return {r.port: json.loads(r.value_json) for r in rows if r.port}


def _plan(host: Host, root: str) -> list[dict[str, Any]] | None:
    """The rules of a debug run's plan ([] without a plan); None for a normal run."""
    def get(db):
        m = db.execute("SELECT mode, plan_id FROM run_meta WHERE run_id=?", (root,)).fetchone()
        if m is None or m["mode"] != "debug":
            return None
        if not m["plan_id"]:
            return []
        return json.loads(db.execute("SELECT rules FROM debug_plan WHERE plan_id=?", (m["plan_id"],)).fetchone()[0])
    return host.session.read(get)


def _phase(r: dict[str, Any]) -> str:
    return r.get("phase") or ("after" if r["kind"] == "assert" else "before")


def hold(host: Host, run: Any) -> bool:
    """`Engine.hold` for Studio runs, called before every activation: the debugger's gates, rules and step intents
    (`debug.hold`; the Round boundary is written by `Engine.on_round`, `record_boundary`). A rule names its site in
    its own workflow (`Loop/A`), optionally the call path of one call site (`Loop[2]/A`, so another site calling the
    same workflow never triggers it), a Round and the workflow revision. A failed assertion is a verdict, never a
    route change; only a required one with `pause` holds the run (`checks.pauses`)."""
    from . import debug

    return debug.hold(host, run, run.root or run.id)


def settle_checks(host: Host, rid: str) -> None:
    """Kept for callers that settled after-phase assertions after a drive: they now commit with the checkpoint they
    observe (`debug.on_commit`), so there is nothing left to settle."""


def _check_units(host: Host, rel: str, plan: Any) -> None:
    """Refuse a debug launch whose plan compares operands in units their types do not carry (`checks.unit_problems`),
    before anything is reserved or dispatched."""
    row = host.session.read(lambda db: db.execute("SELECT rules FROM debug_plan WHERE plan_id=?", (plan,)).fetchone())
    if row is None:
        return
    reg = host.engine.releases[rel]
    defs = [d for d in host.definitions.values() if d.get("registry") == rel]
    probs = checks.unit_problems(json.loads(row[0]), defs, reg.types)
    if probs:
        raise rejected(probs[0]["message"], probs[0]["code"], probs, location=probs[0]["path"])


def _verdict(db, rid: str, rule: str, site: str, seq: int, verdict: str, operands: dict[str, Any]) -> None:
    """Record one check verdict: pass / fail / unknown, with its Assertion record (`checks.evaluate`) as operands."""
    db.execute("INSERT OR IGNORE INTO check_result(check_id,run_id,rule_id,site,transition_seq,verdict,operands,seq) "
               "VALUES(?,?,?,?,?,?,?,?)", ("cr_" + service.new_id()[:16], rid, rule, site, seq, verdict,
                                           canonical(operands), service.tick(db)))


async def command(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """A debugger command on a held run (`debug.command`): `continue`, `step` (Step Into unless `mode` says over or
    out) or `stop`."""
    from . import debug

    return await debug.command(host, actor, rid, body)


def check_summary(host: Host, actor: str, rid: str) -> dict[str, Any]:
    """The run's check verdict over its plan's rules (`checks.summary`)."""
    return checks.summary(_plan(host, rid) or [], verdicts(host, actor, rid))


def verdicts(host: Host, actor: str, rid: str) -> list[dict[str, Any]]:
    meta = meta_row(host, actor, rid)
    tree = _tree(host, rid)
    gone = access.hidden_runs(host, actor, meta, tree)
    ids = [r.id for r in tree if r.id not in gone]
    rows = host.session.read(lambda db: db.execute(
        f"SELECT * FROM check_result WHERE run_id IN ({','.join('?' * len(ids))}) ORDER BY seq", ids).fetchall())
    who = host.session.read(access.viewer, actor, meta["project_id"])
    by_run = {r.id: r for r in tree}
    out = []
    for r in rows:
        rec = checks.record_of(json.loads(r["operands"]))
        hidden = withheld(host, by_run[r["run_id"]], rec, who)
        out.append({"run": r["run_id"], "rule": r["rule_id"], "site": r["site"], "seq": r["transition_seq"],
                    **checks.view(r["verdict"], rec, hidden)})
    return access.shown(host, actor, meta, out)


def restricted_for(host: Host, d: dict[str, Any], who: str, refs: dict[str, dict[str, Any]],
                   values: dict[str, Any]) -> set[str]:
    """The operands (`refs`: name → {version, data, type}) that principal view `who` may not read in workflow `d`."""
    if not refs:
        return set()
    reg = host.engine.reg(d)
    vis = nsvc.visibility(d, reg)
    out = set()
    for n, ref in refs.items():
        whole = vis.get(ref.get("data") or "") == nsvc.RESTRICTED
        v = values.get(n)
        if nsvc.seen(reg, v, ref.get("type") or "", who, whole) != v:
            out.add(n)
    return out


def withheld(host: Host, run: WfRun, rec: dict[str, Any], who: str) -> set[str]:
    """The operands of a verdict record the reader (principal view `who`) may not read now."""
    return restricted_for(host, json.loads(run.definition_json), who, rec.get("refs") or {}, rec.get("operands") or {})


# ====================================================================== Rounds and historical forks
def record_boundary(s: Any, run: Any, entry: dict[str, Any]) -> None:
    """`Engine.on_round`: a Loop Round's safe restart boundary (the run's checkpoint right after the Round entry, the
    Round's slot versions and the root's charged activations), written inside the engine's Round-entry transaction,
    so a Round entry and its boundary commit or roll back together (in every invocation of a tree). Beneath flat
    callers the boundary also seals their frames (`forks.frames`)."""
    from .forks import frames

    st = {"node": entry["node"], "loop": entry["loop"], "iteration": entry["iteration"], "state": entry["state"]}
    if run.parent:
        fr = frames(s, run.id)
        if fr:
            st["frames"] = fr
    charged = s.scalar(select(func.count()).select_from(WfCharge).where(WfCharge.root_id == (run.root or run.id))) or 0
    s.connection().exec_driver_sql(
        "INSERT INTO boundary(boundary_id,run_id,loop,round,transition_seq,state,digest,charged) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(run_id,loop,round) DO NOTHING",
        ("bd_" + service.new_id()[:16], run.id, entry["loop"], entry["iteration"], entry["seq"], canonical(st),
         digest_of(st), charged))


def boundaries(host: Host, actor: str, rid: str) -> list[dict[str, Any]]:
    meta_row(host, actor, rid)
    rows = host.session.read(lambda db: db.execute("SELECT * FROM boundary WHERE run_id=? ORDER BY loop, round",
                                                   (rid,)).fetchall())
    return [{"boundary": r["boundary_id"], "loop": r["loop"], "round": r["round"], "seq": r["transition_seq"],
             "digest": r["digest"], "charged": r["charged"]} for r in rows]


def _slot_values(host: Host, st: dict[str, Any], d: dict[str, Any]) -> dict[str, Any]:
    loop = d["nodes"][st["loop"]]
    data = st["state"].get("data") or {}
    ids = [data[s["current"]] for s in loop["slots"].values() if s["current"] in data]
    with host.db.read() as s:
        rows = {r.id: json.loads(r.value_json) for r in s.scalars(select(WfData).where(WfData.id.in_(ids)))} if ids else {}
    return {name: rows.get(data.get(s["current"], "")) for name, s in loop["slots"].items()}


def fork_preview(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Preview a fork of a recorded Round (`forks.preview`)."""
    from . import forks
    return forks.preview(host, actor, rid, body)


def fork_launch(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Confirm a previewed fork: one isolated branch run (`forks.launch`)."""
    from . import forks
    return forks.launch(host, actor, rid, body)


# ====================================================================== usage
def usage(host: Host, actor: str, rid: str, cut: int | None = None) -> dict[str, Any]:
    """The provider usage of a run (up to the event `cut`, a dispatch sequence), read in one snapshot: every dispatch
    attempt, and per metric the projection `usage.project` (subtotal, covered, eligible, total; absent is not zero),
    with estimates kept apart; the host calls and the provider request count when it is known."""
    meta = meta_row(host, actor, rid)

    def get(db):
        atts = db.execute("SELECT * FROM dispatch_record WHERE run_id=? AND (? IS NULL OR recorded_seq<=?) "
                          "ORDER BY recorded_seq", (rid, cut, cut)).fetchall()
        for row in db.execute("SELECT * FROM pending_dispatch WHERE run_id=? AND call_id GLOB 'interrupted:*'", (rid,)):
            marker = usage_mod.interrupted(row)
            if cut is None or marker['recorded_seq'] <= cut:
                atts.append(marker)
        atts.sort(key=lambda a: a['recorded_seq'])
        obs = db.execute("SELECT * FROM usage_observation WHERE run_id=? AND (? IS NULL OR recorded_seq<=?) "
                         "ORDER BY recorded_seq", (rid, cut, cut)).fetchall()
        return atts, obs, usage_mod.scopes(db, atts)
    atts, obs, scope = host.session.read(get)
    origins = [(a['invocation_id'], a['op_id']) for a in atts if 'invocation_id' in a.keys()]
    gone = access.hidden_ops(host, actor, meta, origins=origins)
    atts = [a for a in atts if a["op_id"] not in gone and
            (actor == service.OWNER or 'invocation_id' not in a.keys() or a['invocation_id'] and a['identified'])]
    obs = [o for o in obs if o["attempt_id"] in {a["attempt_id"] for a in atts}]
    out = usage_mod.project(atts, obs, scope)
    return {"run": rid, "attempts": [{"attempt": a["attempt_id"], "op": a["op_id"], "attemptNo": a["attempt_no"],
                                      "call": a["call_no"], "provider": a["provider"], "model": a["model_ref"],
                                      "state": a["state"], "error": a["error"], "durationMs": a["duration_ms"],
                                      "seq": a["recorded_seq"]} for a in atts],
            "metrics": out, "requests": usage_mod.requests(atts, scope),
            "budget": {"activations": {"limit": meta["budget_limit"], "used": _charged(host, rid)}}}


def wait_all(host: Host, rid: str) -> str:
    """Drive a run to rest from synchronous code (CLI and tests)."""
    return asyncio.run(drive(host, rid))
