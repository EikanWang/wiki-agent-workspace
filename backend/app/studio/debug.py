"""The Agent Studio debugger on the reused engine (MS1 D01–D03): gates, Step Into / Over / Out, the run-wide dispatch
hold, after-phase rules committed with their checkpoint, commit cuts (pin, compare, watch, find producer, history
stepping) and the way back to an editable draft.

Everything is persisted; nothing a command leaves behind lives in memory, so a restart or a wait never loses it:

- a gate (`gate` row) holds one run before an activation. Its `command` JSON carries the gate's facts while it is
  held (`reasons`, `scope`, `attempt`, `expiresAt`, `interrupted`, `stepFrom`) and, once released, the command that
  released it (`command`, `mode`, `origin`, `actor`, `requestId`);
- a step intent is the last released gate of the run tree whose command is `step`, as long as no gate was created
  after it (the run-wide hold aside: it pauses a step, never clears it). It holds the run tree again at the first
  activation of its lineage (`_reached`): Into the next activation of the run, or the first one of the child it
  calls; Over the next activation of the run (a call runs to its return); Out the caller once the child returned.
  Sibling Fork arms are never held by it;
- a run-wide hold is a gate of the pseudo run `<root>:*`: while it is held no run of the tree is stepped (no new
  dispatch); child returns still settle.

The engine calls `hold` before every activation (`Engine.hold`, through `runs.hold`) and `on_commit` inside every
checkpoint's transaction (`Engine.on_commit`): an after-phase assertion verdict and an after breakpoint commit with the
outputs they observe, or not at all.
"""

from __future__ import annotations

import base64
import copy
import json
import sqlite3
from typing import Any

from sqlalchemy import func, select

from ..models import WfData, WfOperation, WfRun, WfTransition, WfWait
from ..workflows.native import service as nsvc
from ..workflows.native.grammar import visibility
from ..workflows.native.runtime import fork_state
from . import checks, runs, service
from .host import Crash, Host, crash_due
from .release import canonical
from .service import bad, conflict, missing

MODES = ("into", "over", "out")
COMMANDS = ("continue", "step", "stop")
AFTER_KINDS = ("node", "return", "end", "resume")
RUN_WIDE = "hold"


# ====================================================================== the engine's commit observer
class _Raw:
    """The engine transaction's own SQLite connection, read like a Studio session: what is written through it commits
    or rolls back with the checkpoint."""

    def __init__(self, s: Any):
        s.flush()
        self.c = s.connection().connection.driver_connection

    def execute(self, sql: str, params: Any = ()) -> sqlite3.Cursor:
        cur = self.c.cursor()
        cur.row_factory = sqlite3.Row
        return cur.execute(sql, params)


def on_commit(host: Host, s: Any, run: Any, transitions: list[dict[str, Any]], rows: list[Any], seq: int):
    """`Engine.on_commit`: the after-phase rules of a debug run over the transitions this checkpoint commits (node,
    return, end and resume steps at their sites). A verdict reads the step's committed outputs; an after breakpoint
    holds the run at its next activation. Both are written in the checkpoint's transaction. Test-only crash faults
    (`Host.faults`) die before the commit (everything rolls back) or right after it."""
    phase = crash_due(host, run, transitions) if host.faults else None
    root = run.root or run.id
    db = _Raw(s)
    m = db.execute("SELECT mode, plan_id FROM run_meta WHERE run_id=?", (root,)).fetchone()
    if m is not None and m["mode"] == "debug" and m["plan_id"]:
        rules = [r for r in json.loads(db.execute("SELECT rules FROM debug_plan WHERE plan_id=?",
                                                  (m["plan_id"],)).fetchone()[0]) if runs._phase(r) == "after"]
        if rules:
            _after(host, db, run, root, rules, transitions, rows, seq)
    if phase == "before_commit":
        raise Crash(f"injected crash before the commit of {run.id}")
    if phase == "after_commit":
        def die() -> None:
            raise Crash(f"injected crash after the commit of {run.id}")
        return die
    return None


def _after(host: Host, db: _Raw, run: Any, root: str, rules: list[dict[str, Any]], transitions: list[dict[str, Any]],
           rows: list[Any], seq: int) -> None:
    status = db.execute("SELECT status FROM wf_runs WHERE id=?", (run.id,)).fetchone()["status"]
    first = seq - len(transitions) + 1
    held = False
    for i, t in enumerate(transitions):
        if t.get("kind") not in AFTER_KINDS:
            continue
        hits = sorted((r for r in rules if runs._matches(host, r, run, t.get("loop_node"), t.get("node"),
                                                          t.get("iteration") or 0)), key=lambda r: r["id"])
        if not hits:
            continue
        op = t.get("op_id")
        outs = {r.port: json.loads(r.value_json) for r in rows if isinstance(r, WfData) and r.op_id == op and r.port}
        site = runs._site(t.get("loop_node"), t.get("node"))
        brk = []
        for r in hits:
            if r["kind"] == "assert":
                v = _verdict_of(r, outs)
                runs._verdict(db, run.id, r["id"], site, first + i, v, outs)
                if checks.pauses(r, v):
                    brk.append(r["id"])
            elif not r.get("expr") or _verdict_of(r, outs) == "pass":
                brk.append(r["id"])
        if brk and not held and t.get("kind") != "end" and status not in runs.TERMINAL:
            held = _put_gate(db, host, run, root, brk[0], site, "after", t.get("iteration") or 0, first + i,
                             {"reasons": brk}) is not None


def _verdict_of(r: dict[str, Any], operands: dict[str, Any]) -> str:
    try:
        return "pass" if runs.expr.run(str(r["expr"]), operands) is True else "fail"
    except runs.expr.ExprError:
        return "unknown"


# ====================================================================== gates
def _scope(run: Any) -> dict[str, Any]:
    """What a gate holds, as the author reads it: one Fork arm, one invocation (the root or a child at its call path)."""
    fk = fork_state(copy.deepcopy(run.state))
    path = runs.author_path(run.call_path)
    if fk and fk.get("current"):
        return {"kind": "arm", "fork": fk["node"], "arm": fk["current"], "callPath": path}
    return {"kind": "invocation", "callPath": path, "depth": run.depth}


def _put_gate(db: Any, host: Host, run: Any, root: str, rule: str, site: str, phase: str, round_: int, seq: int,
              facts: dict[str, Any]) -> str | None:
    """Hold `run` at (rule, checkpoint) once: a gate released there is never held again, and a run holds one gate."""
    if db.execute("SELECT 1 FROM gate WHERE run_id=? AND rule_id=? AND transition_seq=?", (run.id, rule, seq)).fetchone():
        return None
    if db.execute("SELECT 1 FROM gate WHERE run_id=? AND state='held'", (run.id,)).fetchone():
        return None
    gid = "gt_" + service.new_id()[:16]
    meta = {"root": root, "scope": _scope(run), "attempt": run.attempt, **facts}
    if host.gate_ttl is not None:
        meta["expiresAt"] = service.now() + host.gate_ttl
    db.execute("INSERT INTO gate(gate_id,run_id,rule_id,site,phase,round,transition_seq,state,command,created_seq) "
               "VALUES(?,?,?,?,?,?,?,?,?,?)", (gid, run.id, rule, site, phase, round_ or None, seq, "held",
                                               canonical(meta), service.tick(db)))
    return gid


def hold(host: Host, run: Any, root: str) -> bool:
    """`Engine.hold` for a debug run: held while the run holds a gate
    or the run-wide hold is on; otherwise the plan's before-phase rules at this site (a breakpoint holds, an assertion
    records its verdict over the bound inputs) and the step intent. A retry attempt (`attempt` > 1) is held only by a
    rule that asks for it (`perAttempt: true`), never by a step. A conditional breakpoint (`expr`) holds only when its
    condition is true over the bound inputs (an unknown or missing operand does not match). An earlier rule interrupts a step intent; a rule and
    a step target at one activation make one gate with both reasons."""
    rules = runs._plan(host, root)
    if rules is None:
        return False
    site = runs._site(run.loop, run.node)
    retry = run.attempt > 1
    before = sorted((r for r in rules if runs._phase(r) == "before" and (r.get("perAttempt") or not retry)
                     and runs._matches(host, r, run, run.loop, run.node, run.iteration)), key=lambda r: r["id"])
    inputs = runs._node_inputs(host, run) if any(r["kind"] == "assert" or r.get("expr") for r in before) else {}
    intent = None if retry else host.session.read(_intent, root)
    reached = intent is not None and _reached(host, run, intent)

    def put(db):
        if db.execute("SELECT 1 FROM gate WHERE state='held' AND run_id IN (?,?)", (run.id, root + ":*")).fetchone():
            return True
        hits = []
        for r in before:
            if r["kind"] == "assert":
                v = _verdict_of(r, inputs)
                runs._verdict(db, run.id, r["id"], site, run.seq, v, inputs)
                if checks.pauses(r, v):  # a required observational assertion that did not pass
                    hits.append(r["id"])
            elif not r.get("expr") or _verdict_of(r, inputs) == "pass":  # an unknown operand never triggers
                hits.append(r["id"])
        if not hits and not reached:
            return False
        facts: dict[str, Any] = {"reasons": hits + (["step"] if reached else [])}
        if run.attempt > 1:
            facts["perAttempt"] = True
        if intent is not None and not reached:
            facts["interrupted"] = {"intent": intent["gate"], "mode": intent["mode"], "by": hits[0]}
        if reached:
            facts["stepFrom"] = intent["origin"] | {"mode": intent["mode"]}
        return _put_gate(db, host, run, root, hits[0] if hits else "step", site, "before" if hits else "step",
                         run.iteration, run.seq, facts) is not None
    return bool(host.session.write(put))


def _intent(db, root: str) -> dict[str, Any] | None:
    """The live step intent of a run tree: its last released step gate, unless a gate was created after it."""
    g = db.execute("SELECT * FROM gate WHERE state='released' AND json_extract(command,'$.root')=? AND "
                   "json_extract(command,'$.command')='step' ORDER BY resolved_seq DESC LIMIT 1", (root,)).fetchone()
    if g is None:
        return None
    if db.execute("SELECT 1 FROM gate WHERE json_extract(command,'$.root')=? AND created_seq>? AND rule_id!=?",
                  (root, g["resolved_seq"], RUN_WIDE)).fetchone():
        return None
    c = json.loads(g["command"])
    return {"gate": g["gate_id"], "mode": c["mode"], "origin": c["origin"], "resolved": g["resolved_seq"]}


def _arm_ok(run: Any, want: dict[str, Any] | None) -> bool:
    if not want:
        return True
    fk = fork_state(copy.deepcopy(run.state))
    if not fk or fk.get("node") != want.get("fork"):
        return True  # the Fork closed: the Join and what follows it continue every arm
    return fk.get("current") in (None, want.get("arm"))


def _returned(host: Host, parent: str, child: str) -> bool:
    with host.db.read() as s:
        return s.scalar(select(WfTransition.id).where(WfTransition.run_id == parent, WfTransition.kind == "return",
                                                      WfTransition.decision_json.contains(f'"{child}"')).limit(1)) is not None


def _reached(host: Host, run: Any, intent: dict[str, Any]) -> bool:
    """Whether `run`, about to be activated, is the boundary the step intent stops at (Workbench §3)."""
    o, mode = intent["origin"], intent["mode"]
    arms = o.get("arms") or {}
    if run.id == o["run"]:
        return mode != "out" and run.seq != o["seq"] and _arm_ok(run, arms.get(run.id))
    chain = o["chain"]
    if run.id in chain:  # a caller of the origin: reached once the child on the path returned
        child = chain[chain.index(run.id) + 1]
        return _returned(host, run.id, child) and _arm_ok(run, arms.get(run.id))
    if mode == "into" and run.parent == o["run"]:
        with host.db.read() as s:
            r = s.get(WfRun, run.id)
            return r is not None and r.call_key == o["op"]
    return False


def _origin(host: Host, run_id: str, tree: list[WfRun]) -> dict[str, Any]:
    """Where a step command starts: the held run's checkpoint, its call chain from the root and, per run of the chain
    inside an open Fork, the arm the step belongs to."""
    by = {r.id: r for r in tree}
    chain: list[str] = []
    x = by.get(run_id)
    while x is not None:
        chain.insert(0, x.id)
        x = by.get(x.parent_id) if x.parent_id else None
    arms: dict[str, Any] = {}
    for i, rid in enumerate(chain):
        fk = fork_state(copy.deepcopy(host.engine.load(rid).state))
        if not fk:
            continue
        if rid == run_id:
            arm = fk.get("current")
        else:
            arm = next((a for a, p in (fk.get("parked") or {}).items() if p.get("child") == chain[i + 1]), fk.get("current"))
        if arm:
            arms[rid] = {"fork": fk["node"], "arm": arm}
    run = host.engine.load(run_id)
    return {"run": run_id, "seq": run.seq, "op": host.engine.op_id(run), "site": runs._site(run.loop, run.node),
            "round": run.iteration, "callPath": runs.author_path(run.call_path), "chain": chain, "arms": arms}


def _head(host: Host, ids: list[str]) -> int:
    with host.db.read() as s:
        return s.scalar(select(func.max(WfTransition.id)).where(WfTransition.run_id.in_(ids))) or 0


def gate_view(host: Host, row: Any) -> dict[str, Any]:
    """A gate as the debugger shows it: where it holds, why, its scope label, the step modes it accepts and, for a
    step that completed a leaf, that leaf's committed result."""
    meta = json.loads(row["command"]) if row["command"] else {}
    out = {"gate": row["gate_id"], "run": row["run_id"], "rule": row["rule_id"], "site": row["site"],
           "phase": row["phase"], "round": row["round"], "seq": row["transition_seq"], "state": row["state"],
           "reasons": meta.get("reasons") or [row["rule_id"]], "scope": meta.get("scope"), "attempt": meta.get("attempt"),
           "expiresAt": meta.get("expiresAt"), "interrupted": meta.get("interrupted")}
    if row["rule_id"] == RUN_WIDE and row["run_id"].endswith(":*"):
        out["modes"] = {"continue": True}
        out["inFlight"] = meta.get("inFlight") or []
        return out
    run = host.engine.load(row["run_id"])
    out["callPath"] = runs.author_path(run.call_path)
    out["modes"] = {"into": True, "over": True, "out": bool(run.parent)}
    if not run.parent:
        out["outRefused"] = "step_out_at_root"
    sf = meta.get("stepFrom")
    if sf:
        out["stepFrom"] = {k: sf[k] for k in ("mode", "site", "round", "callPath") if k in sf}
        out["stepResult"] = runs._node_outputs(host, sf["run"], sf["op"])
    if row["phase"] == "before" or row["phase"] == "step":
        out["inputs"] = runs._node_inputs(host, run)
    return out


def held_gates(host: Host, rid: str) -> list[dict[str, Any]]:
    ids = [r.id for r in runs._tree(host, rid)] + [rid + ":*"]
    rows = host.session.read(lambda db: db.execute(
        f"SELECT * FROM gate WHERE state='held' AND run_id IN ({','.join('?' * len(ids))}) ORDER BY created_seq", ids).fetchall())
    return [gate_view(host, r) for r in rows]


def _stop(host: Host, rid: str, why: str) -> None:
    for r in sorted(runs._tree(host, rid), key=lambda r: -r.depth):
        if r.status not in runs.TERMINAL:
            host.engine._terminal(host.engine.load(r.id), "failed", "cancelled", f"{r.node}: {why}", None)


async def command(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """A debugger command on the gate it names: `continue`, `step` (`mode` into | over | out) or `stop`. Rights are
    checked first (no debug right: nothing is said about the run). The command is recorded under its `requestId`
    in the transaction that releases the gate: a replay returns the first response, another command under that id
    is a conflict, a second command for a released gate is `gate_consumed`, an unknown gate `stale_command`, a
    `head` older than the run's newest event `stale_head`. A command at or after the gate's expiry stops the run."""
    runs.meta_row(host, actor, rid, "debug")
    cmd = body.get("command")
    if cmd not in COMMANDS:
        raise bad("command is continue, step or stop", location="command")
    mode = body.get("mode", "into") if cmd == "step" else None
    if cmd == "step" and mode not in MODES:
        raise bad("mode is into, over or out", location="mode")
    gid, key, head = body.get("gate"), body.get("requestId"), body.get("head")
    tree = runs._tree(host, rid)
    ids = [r.id for r in tree] + [rid + ":*"]
    current = _head(host, ids)
    now = service.now()

    def release(db):
        def make():
            g = db.execute("SELECT * FROM gate WHERE gate_id=?", (gid,)).fetchone() if isinstance(gid, str) else None
            if g is None or g["run_id"] not in ids:
                raise conflict("no such gate is held (stale command)", "stale_command")
            if g["state"] != "held":
                raise conflict("the gate was released by another command", "gate_consumed")
            if head is not None and head != current:
                raise conflict("the run moved on since this view (newer events exist)", "stale_head", head=current)
            meta = json.loads(g["command"] or "{}")
            done = {"command": cmd, "mode": mode, "actor": actor, "requestId": key}
            if meta.get("expiresAt") is not None and now >= meta["expiresAt"]:
                db.execute("UPDATE gate SET state='fenced', command=?, resolved_seq=? WHERE gate_id=?",
                           (canonical(meta | done | {"expired": True}), service.tick(db), gid))
                return {"run": rid, "gate": gid, "command": cmd, "expired": True}
            if cmd == "step":
                if g["run_id"] == rid and mode == "out":
                    raise conflict("Step Out needs a caller: the root has none", "step_out_at_root")
                if g["run_id"].endswith(":*"):
                    raise conflict("the run-wide hold is released by continue", "bad_command")
                done["origin"] = _origin(host, g["run_id"], tree)
            db.execute("UPDATE gate SET state='released', command=?, resolved_seq=? WHERE gate_id=?",
                       (canonical(meta | done), service.tick(db), gid))
            return {"run": rid, "gate": gid, "command": cmd, **({"mode": mode} if mode else {})}
        return service.receipt(db, actor, "debug:" + rid, key, service.strip_key(body), make)
    res = host.session.write(release)
    if res.get("expired"):
        _stop(host, rid, "the gate expired")
        raise conflict("the gate expired: the run was stopped", "gate_expired")
    if cmd == "stop":
        _stop(host, rid, f"stopped by {actor}")
    else:
        await runs.drive(host, rid)
    gates = held_gates(host, rid)
    return dict(res, status=runs.status_of(host, rid), gate=gates[0] if gates else None, gates=gates,
                step=step_status(host, actor, rid, checked=True))


def step_status(host: Host, actor: str, rid: str, checked: bool = False) -> dict[str, Any] | None:
    """Where the last step command of a run stands, for a client that reconnects: `held` (at its boundary),
    `interrupted` (an earlier rule held first), `waiting` (suspended by a wait, whose original deadline it keeps),
    `released` (the gate it reached was released since), `pending` or `ended` (the run ended: its terminal status
    and reason, with the gate the step reached if any; no successor is invented)."""
    if not checked:
        runs.meta_row(host, actor, rid)

    def get(db):
        g = db.execute("SELECT * FROM gate WHERE json_extract(command,'$.root')=? AND json_extract(command,'$.command')"
                       "='step' AND state='released' ORDER BY resolved_seq DESC LIMIT 1", (rid,)).fetchone()
        if g is None:
            return None, None
        nxt = db.execute("SELECT * FROM gate WHERE json_extract(command,'$.root')=? AND created_seq>? AND rule_id!=? "
                         "ORDER BY created_seq LIMIT 1", (rid, g["resolved_seq"], RUN_WIDE)).fetchone()
        return g, nxt
    g, nxt = host.session.read(get)
    if g is None:
        return None
    c = json.loads(g["command"])
    out: dict[str, Any] = {"from": g["gate_id"], "mode": c["mode"], "origin": {k: c["origin"][k] for k in
                                                                              ("site", "round", "callPath")}}
    reached: dict[str, Any] = {}
    if nxt is not None:
        meta = json.loads(nxt["command"])
        reached = {"gate": nxt["gate_id"], "site": nxt["site"], "by": (meta.get("reasons") or [None])[0]}
        if nxt["state"] == "held":
            return out | {"state": "held" if "step" in (meta.get("reasons") or []) else "interrupted"} | reached
    tree = runs._tree(host, rid)
    root = next(r for r in tree if r.id == rid)
    if root.status in runs.TERMINAL:  # a gate the step reached, later released by stop, stays named
        return out | {"state": "ended", "status": root.status, "exitReason": root.exit_reason} | reached
    if reached:
        return out | {"state": "released"} | reached
    with host.db.read() as s:
        w = s.scalar(select(WfWait).where(WfWait.run_id.in_([r.id for r in tree]), WfWait.status == "active").limit(1))
        if w is not None:
            return out | {"state": "waiting", "wait": w.id, "node": w.node, "deadline": w.deadline}
    return out | {"state": "pending"}


# ====================================================================== the run-wide dispatch hold
def hold_run(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Hold every run of a debug run's tree before its next activation (no new dispatch). Work already running is
    not interrupted: the response (and the hold's gate) report the operations in flight; child returns still settle.
    `continue` on its gate releases it."""
    meta = runs.meta_row(host, actor, rid, "debug")
    if meta["mode"] != "debug":
        raise conflict("only a debug run can be held", "not_debug_run")
    tree = runs._tree(host, rid)
    root = next((r for r in tree if r.id == rid), None)
    if root is None or root.status in runs.TERMINAL:
        raise conflict("the run has ended", "run_ended")
    with host.db.read() as s:
        flight = [{"op": o.op_id, "run": o.run_id, "node": o.node, "round": o.iteration, "handler": o.handler,
                   "callPath": runs.author_path(next(r.call_path for r in tree if r.id == o.run_id))}
                  for o in s.scalars(select(WfOperation).where(WfOperation.run_id.in_([r.id for r in tree]),
                                                               WfOperation.status == "started")
                                     .order_by(WfOperation.created_at))]
    seq = _head(host, [r.id for r in tree])

    def put(db):
        def make():
            if db.execute("SELECT 1 FROM gate WHERE run_id=? AND state='held'", (rid + ":*",)).fetchone():
                raise conflict("the run-wide hold is already on", "hold_exists")
            gid = "gt_" + service.new_id()[:16]
            facts = {"root": rid, "scope": {"kind": "run"}, "reasons": [RUN_WIDE], "inFlight": flight, "actor": actor}
            db.execute("INSERT INTO gate(gate_id,run_id,rule_id,site,phase,round,transition_seq,state,command,created_seq) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?)", (gid, rid + ":*", RUN_WIDE, "*", "step", None, seq, "held",
                                                       canonical(facts), service.tick(db)))
            return {"run": rid, "gate": gid, "scope": {"kind": "run"}, "inFlight": flight}
        return service.receipt(db, actor, "debug-hold:" + rid, body.get("requestId"), service.strip_key(body), make)
    return host.session.write(put)


# ====================================================================== cuts
def joined(prev: WfTransition, t: WfTransition) -> bool:
    """Whether transition `t` was committed by the same checkpoint as `prev`, the transition just before it."""
    return t.id == prev.id + 1 and ((t.run_id == prev.run_id and t.at == prev.at) or (
        t.kind == "start" and prev.kind == "call" and f'"{t.run_id}"' in (prev.decision_json or "")))


def _commits(trs: list[WfTransition]) -> dict[int, int]:
    """Transition id → the last transition id of the checkpoint that committed it: one engine commit writes its
    transitions with one time (a child's start belongs to the call that created it)."""
    end: dict[int, int] = {}
    group: list[WfTransition] = []

    def close() -> None:
        for x in group:
            end[x.id] = group[-1].id
    for t in trs:
        if not (group and joined(group[-1], t)):
            close()
            group = []
        group.append(t)
    close()
    return end


def _placement(trs: list[WfTransition], rows: list[WfData]) -> dict[str, int]:
    """Data version id → the transition that committed it: the first transition of its run naming the version (a
    writer lists what it wrote); the start for run inputs and literals; else the last step of its run committed before
    the version was written. A placement never depends on later transitions, so a cut stays stable."""
    by_run: dict[str, list[WfTransition]] = {}
    for t in trs:
        by_run.setdefault(t.run_id, []).append(t)
    out: dict[str, int] = {}
    for r in rows:
        mine = by_run.get(r.run_id) or []
        if r.source in ("input", "literal"):
            hit = mine[0].id if mine else None
        else:
            hit = next((t.id for t in mine if r.id in (t.decision_json or "")), None)
        if hit is None and r.created_at is not None:
            hit = next((t.id for t in reversed(mine) if t.at is not None and t.at <= r.created_at), None)
        if hit is not None:
            out[r.id] = hit
    return out


def _load(host: Host, rid: str) -> tuple[list[WfRun], list[WfTransition], list[WfData]]:
    tree = runs._tree(host, rid)
    ids = [r.id for r in tree]
    with host.db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id.in_(ids)).order_by(WfTransition.id)))
        rows = list(s.scalars(select(WfData).where(WfData.run_id.in_(ids)).order_by(WfData.run_id, WfData.seq)))
    return tree, trs, rows


def _cursor_of(token: Any, rid: str) -> tuple[int | None, str | None]:
    """A pinned cut token → (cursor, focus version). The token is opaque to the client; rights are checked on every
    read, so a token never grants a read by itself."""
    if token is None:
        return None, None
    if isinstance(token, int) and not isinstance(token, bool):
        return token, None
    try:
        raw = json.loads(base64.urlsafe_b64decode(str(token)[4:] + "==").decode())
        assert str(token).startswith("cut_") and raw["run"] == rid
        return int(raw["cursor"]), raw.get("focus")
    except Exception:
        raise missing("no such cut") from None


def _token(rid: str, cursor: int, focus: str | None = None) -> str:
    raw = canonical({"run": rid, "cursor": cursor, **({"focus": focus} if focus else {})})
    return "cut_" + base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


class _Views:
    """Per-run registry, visibility and viewer for showing data versions."""

    def __init__(self, host: Host, tree: list[WfRun], actor: str):
        self.host, self.viewer = host, runs.viewer(actor)
        self.reg, self.vis, self.path, self.arms = {}, {}, {}, {}
        for r in tree:
            d = json.loads(r.definition_json)
            self.reg[r.id] = host.engine.reg(d)
            self.vis[r.id] = visibility(d, self.reg[r.id])
            self.path[r.id] = runs.author_path(r.call_path)
            self.arms[r.id] = arms_of(d)

    def version(self, r: WfData, derived: dict[str, Any], placed: int | None) -> dict[str, Any]:
        reg = self.reg[r.run_id]
        whole = self.vis[r.run_id].get(r.data_id) == nsvc.RESTRICTED
        v = json.loads(r.value_json)
        digest, reduced = nsvc._digest(reg, v, r.type_name, self.viewer, r.sha256, whole)
        return {"version": r.id, "run": r.run_id, "callPath": self.path[r.run_id], "data": r.data_id,
                "scope": r.scope or None, "round": r.iteration, "type": r.type_name, "node": r.node, "port": r.port,
                "source": r.source, "producer": nsvc._producer(r, derived), "sha256": digest, "reduced": reduced,
                "value": nsvc.seen(reg, v, r.type_name, self.viewer, whole), "cursor": placed}


def arms_of(d: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Node → the Fork arm it belongs to ({fork, arm}) for the top-level nodes an arm reaches before its Join."""
    nodes = d.get("nodes") or {}
    out: dict[str, dict[str, str]] = {}
    for fid, f in nodes.items():
        if f.get("kind") != "fork":
            continue
        for arm in f.get("arms") or []:
            todo = [arm.get("node")]
            while todo:
                n = todo.pop()
                if n is None or n == f.get("join") or n in out or n not in nodes:
                    continue
                out[n] = {"fork": fid, "arm": arm["id"]}
                todo += [x.get("node") for x in (nodes[n].get("next") or {}).values() if isinstance(x, dict)]
    return out


def _event(t: WfTransition, paths: dict[str, str], arms: dict[str, dict[str, dict[str, str]]] | None = None
           ) -> dict[str, Any]:
    e = {"cursor": t.id, "run": t.run_id, "callPath": paths[t.run_id], "seq": t.seq, "kind": t.kind,
         "loop": t.loop_node, "round": t.iteration, "node": t.node, "attempt": t.attempt, "op": t.op_id,
         "outcome": t.outcome, "route": json.loads(t.route_json) if t.route_json else None}
    arm = None if t.loop_node else ((arms or {}).get(t.run_id) or {}).get(t.node or "")
    if arm:
        e["arm"] = arm
    return e


def cut(host: Host, actor: str, rid: str, at: Any = None) -> dict[str, Any]:
    """The run as it was committed at one cut (`at`: an event cursor or a pinned cut token; none: the latest commit,
    follow mode): its events, each invocation's position, the data versions committed by then and the verdicts. A
    cursor inside one checkpoint shows the whole checkpoint (never part of a commit). Nothing later is substituted;
    `newer` counts the events after the cut, the only thing that changes while it stays pinned."""
    runs.meta_row(host, actor, rid)
    cursor, focus = _cursor_of(at, rid)
    tree, trs, rows = _load(host, rid)
    head = trs[-1].id if trs else 0
    ends = _commits(trs)
    if cursor is None:
        cursor = head
    elif cursor not in ends:
        raise missing("no such cut")
    upto = ends.get(cursor, cursor)
    views = _Views(host, tree, actor)
    shown = [t for t in trs if t.id <= upto]
    place = _placement(trs, rows)
    derived = nsvc._derived(shown)
    versions = [views.version(r, derived, place[r.id]) for r in rows if place.get(r.id) is not None and place[r.id] <= upto]
    positions = {}
    for t in shown:
        positions[t.run_id] = {"run": t.run_id, "callPath": views.path[t.run_id], "event": t.id, "kind": t.kind,
                               "node": (json.loads(t.route_json) or {}).get("node") if t.route_json else t.node,
                               "loop": t.loop_node, "round": t.iteration, "outcome": t.outcome}
    seq_of = {(t.run_id, t.seq): t.id for t in trs}
    verdicts = host.session.read(lambda db: db.execute(
        f"SELECT * FROM check_result WHERE run_id IN ({','.join('?' * len(tree))}) ORDER BY seq", [r.id for r in tree]).fetchall())
    checks = [{"run": v["run_id"], "rule": v["rule_id"], "site": v["site"], "verdict": v["verdict"],
               "operands": json.loads(v["operands"]), "cursor": seq_of.get((v["run_id"], v["transition_seq"]))}
              for v in verdicts
              if seq_of.get((v["run_id"], v["transition_seq"]), head + 1) <= upto]
    return {"run": rid, "cut": _token(rid, cursor, focus), "cursor": cursor, "commit": upto, "head": head,
            "live": upto == head, "newer": len([t for t in trs if t.id > upto]), "focus": focus,
            "events": [_event(t, views.path, views.arms) for t in shown], "positions": list(positions.values()),
            "versions": versions, "verdicts": checks}


def pin(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Pin a cut (an event cursor, optionally a focus version): an opaque token that later reads resolve exactly."""
    runs.meta_row(host, actor, rid)
    cursor = body.get("cursor")
    focus = body.get("focus")
    if cursor is None:
        cursor = _head(host, [r.id for r in runs._tree(host, rid)])
    if not (type(cursor) is int and cursor >= 0):
        raise bad("cursor is an event cursor", location="cursor")
    return cut(host, actor, rid, _token(rid, cursor, focus if isinstance(focus, str) else None))


def compare_cuts(host: Host, actor: str, rid: str, a: Any, b: Any) -> dict[str, Any]:
    """Two cuts of one run: the events between them, the versions committed between them and every position that
    moved."""
    x, y = cut(host, actor, rid, a), cut(host, actor, rid, b)
    if x["commit"] > y["commit"]:
        x, y = y, x
    seen = {v["version"] for v in x["versions"]}
    px = {p["run"]: p for p in x["positions"]}
    return {"run": rid, "a": x["cut"], "b": y["cut"], "events": [e for e in y["events"] if e["cursor"] > x["commit"]],
            "added": [v for v in y["versions"] if v["version"] not in seen],
            "moved": [{"run": p["run"], "callPath": p["callPath"], "a": px.get(p["run"]), "b": p}
                      for p in y["positions"] if px.get(p["run"]) != p],
            "verdicts": y["verdicts"][len(x["verdicts"]):]}


def _side(host: Host, actor: str, spec: Any, where: str) -> tuple[str, str, dict[str, Any] | None]:
    """(root run, compared run, Round selection) of one side of a comparison: a run id, or {run, callPath?, loop?,
    round?} naming one invocation of the run tree (and one local Round of it)."""
    spec = {"run": spec} if isinstance(spec, str) else spec
    if not isinstance(spec, dict) or not isinstance(spec.get("run"), str):
        raise bad("a side is a run id or {run, callPath?, loop?, round?}", location=where)
    rid = spec["run"]
    runs.meta_row(host, actor, rid)
    target = rid
    if spec.get("callPath"):
        tree = runs._tree(host, rid)
        target = next((r.id for r in tree if runs.author_path(r.call_path) == spec["callPath"]), None)
        if target is None:
            raise missing("no such invocation")
    sel = None
    if spec.get("round") is not None:
        if not (type(spec["round"]) is int and spec["round"] > 0 and isinstance(spec.get("loop"), str)):
            raise bad("a Round is {loop, round > 0}", location=f"{where}.round")
        sel = {"loop": spec["loop"], "round": spec["round"]}
    return rid, target, sel


def compare_runs(host: Host, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Any two runs of the store the actor may read (a fork and its source, two revisions, two invocations of one
    tree, or two local Rounds of one run), aligned by stable id through `workflows.native.service.compare_runs`, plus
    the verified results: each check verdict by (rule, site, occurrence) and each run's final status."""
    ra, a, sa = _side(host, actor, body.get("a"), "a")
    rb, b, sb = _side(host, actor, body.get("b"), "b")
    if (sa is None) != (sb is None):
        raise bad("select a Round on both sides or on neither", location="b.round")
    out = nsvc.compare_runs(host.engine, a, b, runs.viewer(actor), (sa, sb) if sa else None)

    def verdicts(root: str, run: str) -> dict[tuple[str, str, int], dict[str, Any]]:
        rows = host.session.read(lambda db: db.execute(
            "SELECT rule_id, site, verdict, operands FROM check_result WHERE run_id=? ORDER BY transition_seq",
            (run,)).fetchall())
        got: dict[tuple[str, str, int], dict[str, Any]] = {}
        for r in rows:
            n = sum(1 for k in got if k[:2] == (r["rule_id"], r["site"])) + 1
            got[(r["rule_id"], r["site"], n)] = {"verdict": r["verdict"], "operands": json.loads(r["operands"])}
        return got
    va, vb = verdicts(ra, a), verdicts(rb, b)
    out["verdicts"] = [{"rule": k[0], "site": k[1], "occurrence": k[2], "a": va.get(k), "b": vb.get(k),
                        "same": (va.get(k) or {}).get("verdict") == (vb.get(k) or {}).get("verdict")}
                       for k in [*va, *(k for k in vb if k not in va)]]
    out["a"], out["b"] = {"run": ra, "invocation": a, "round": sa}, {"run": rb, "invocation": b, "round": sb}
    return out


def history(host: Host, actor: str, rid: str, at: Any, direction: str) -> dict[str, Any]:
    """Step through recorded history one checkpoint at a time (prev | next) from a cut. A read: nothing is sent to
    any provider and nothing is written."""
    if direction not in ("prev", "next"):
        raise bad("direction is prev or next", location="direction")
    runs.meta_row(host, actor, rid)
    cursor, _ = _cursor_of(at, rid)
    _, trs, _ = _load(host, rid)
    ends = sorted(set(_commits(trs).values()))
    if not ends:
        raise missing("the run has no events")
    cur = ends[-1] if cursor is None else _commits(trs).get(cursor)
    if cur is None:
        raise missing("no such cut")
    i = ends.index(cur)
    j = max(0, i - 1) if direction == "prev" else min(len(ends) - 1, i + 1)
    return cut(host, actor, rid, _token(rid, ends[j]))


def watch(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Watch expressions over committed data: for each watched data id (in the root, or `invocation`), its newest
    version at the cut as the actor may see it, `pending` when nothing is committed yet. A watch reads, never runs."""
    names = body.get("data")
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise bad("data lists data ids", location="data")
    c = cut(host, actor, rid, body.get("cut"))
    target = runs._member(host, rid, body.get("invocation"))
    out = []
    for n in names:
        got = [v for v in c["versions"] if v["run"] == target and v["data"] == n]
        if not got:
            out.append({"data": n, "state": "pending"})
            continue
        v = got[-1]
        out.append({"data": n, "state": "restricted" if v["reduced"] else "committed", "version": v["version"],
                    "round": v["round"], "value": v["value"], "sha256": v["sha256"], "cursor": v["cursor"]})
    return {"run": rid, "cut": c["cut"], "cursor": c["cursor"], "watches": out}


def producer(host: Host, actor: str, rid: str, version: str, at: Any = None) -> dict[str, Any]:
    """Find the producer of a data version and trace it back: each link names the version, how it was made (a copy:
    a Loop slot from its source or feedback, a published result, a caller's projection of a child's sealed result;
    or a computation: the node and the inputs it read) and its control cause (the committed step that placed it and
    the step that routed there). The chain crosses a call into the child's End output."""
    c = cut(host, actor, rid, at)
    tree, trs, rows = _load(host, rid)
    upto = c["commit"]
    trs = [t for t in trs if t.id <= upto]
    visible = {v["version"]: v for v in c["versions"]}
    if version not in visible:
        raise missing("no such version at this cut")
    by_id = {r.id: r for r in rows}
    by_run: dict[str, list[WfTransition]] = {}
    for t in trs:
        by_run.setdefault(t.run_id, []).append(t)
    derived = nsvc._derived(trs)
    place = _placement(trs, rows)
    chain: list[dict[str, Any]] = []
    cur: str | None = version
    while cur is not None and cur in visible and len(chain) < 64:
        r = by_id[cur]
        link = dict(visible[cur])
        placed = place.get(cur)
        mine = by_run.get(r.run_id) or []
        t = next((x for x in mine if x.id == placed), None)
        before = [x for x in mine if t is not None and x.seq < t.seq]
        link["control"] = None if t is None else {
            "event": t.id, "kind": t.kind, "node": t.node, "loop": t.loop_node, "round": t.iteration, "outcome": t.outcome,
            "after": None if not before else {"event": before[-1].id, "kind": before[-1].kind, "node": before[-1].node,
                                              "round": before[-1].iteration, "outcome": before[-1].outcome}}
        nxt = None
        if cur in derived:
            link["how"] = "copy"
            nxt = derived[cur].get("version")
        elif r.source == "call" and t is not None and t.kind == "return":
            dec = json.loads(t.decision_json or "{}")
            link["how"] = "projection"
            link["child"] = {"run": dec.get("child"), "status": dec.get("status"), "seal": dec.get("seal")}
            kids = [x for x in rows if x.run_id == dec.get("child") and x.port == r.port and x.source == "output"
                    and _is_end(trs, x)]
            nxt = kids[-1].id if kids else None
        elif r.source == "output" and t is not None:
            dec = json.loads(t.decision_json or "{}")
            ins = {p: b.get("version") for p, b in (dec.get("inputs") or {}).items() if isinstance(b, dict)}
            if t.kind == "end" and r.port in ins:
                link["how"] = "result"
                nxt = ins[r.port]
            else:
                link["how"] = "computed"
                link["inputs"] = [visible[v] for v in ins.values() if v in visible]
        else:
            link["how"] = r.source
        chain.append(link)
        cur = nxt
    return {"run": rid, "cut": c["cut"], "version": version, "chain": chain}


def _is_end(trs: list[WfTransition], r: WfData) -> bool:
    return any(t.run_id == r.run_id and t.kind == "end" and t.op_id == r.op_id for t in trs)


# ====================================================================== back to the editor
def to_draft(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """An editable draft of exactly the revision a run executed (from any cut of it): the run itself is unchanged and
    a new launch is needed to run the edit."""
    meta = runs.meta_row(host, actor, rid)
    c = cut(host, actor, rid, body.get("cut")) if body.get("cut") is not None else None
    d = host.session.write(service.create_draft, actor, {"project": meta["project_id"], "fromRevision": meta["root_rev"],
                                                         "requestId": body.get("requestId")})
    return dict(d, fromRun=rid, fromRevision=meta["root_rev"], cut=c["cut"] if c else None)


__all__ = ["command", "compare_cuts", "cut", "gate_view", "held_gates", "history", "hold", "hold_run", "on_commit",
           "pin", "producer", "step_status", "to_draft", "watch"]
