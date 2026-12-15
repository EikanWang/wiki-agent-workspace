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
import copy
import json
import time
from typing import Any

from sqlalchemy import select

from ..errors import ApiError
from ..models import WfCharge, WfData, WfOperation, WfRun, WfTransition, WfWait
from ..workflows.engine import DefinitionError
from ..workflows.native import calls
from ..workflows.native import service as nsvc
from ..workflows.native.grammar import all_nodes, inputs_of
from ..workflows.native.types import check as check_value
from . import access, compose, release, service
from . import usage as usage_mod
from .host import Host
from .impls import expr
from .release import canonical, digest_of
from .service import bad, conflict, missing, rejected

TERMINAL = ("completed", "partial", "blocked", "failed")
REPLY_EVENT = "studio.reply"
FORK_TTL = 600.0


# ====================================================================== launch
def launch(host: Host, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """Start a run of one workflow revision with frozen inputs (`inputs`: port → input version). Idempotent by
    `requestId`: a replay returns the same run, and an interrupted launch is completed under the reserved id."""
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
    host.session.read(check)
    rel, wf_id = _release(host, rev_id)
    d = host.definition(wf_id)
    budget = body.get("budget", service.DEFAULT_BUDGET)
    if not (type(budget) is int and 0 < budget <= service.MAX_BUDGET):
        raise bad(f"budget is 1..{service.MAX_BUDGET} activations", location="budget")
    probs = usage_mod.limit_problems(body.get("limits"), host.engine.releases[rel].metadata.get("providers") or {},
                                     service.MAX_BUDGET)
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
            for name, did in ports.items():
                vid = given.get(name)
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
                values[name] = vid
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
            return {"run": rid, "revision": rev_id, "release": rel, "mode": mode}
        return service.receipt(db, actor, "launch", body.get("requestId"), service.strip_key(body), make)
    res = host.session.write(reserve)
    start_reserved(host, res["run"])
    return dict(res, status=status_of(host, res["run"]))


def _release(host: Host, rev_id: str) -> tuple[str, str]:
    try:
        return host.ensure_release(rev_id)
    except release.RealiseError as exc:
        raise rejected("the revision cannot be realised", "unrealisable", exc.problems) from None


def start_reserved(host: Host, rid: str) -> None:
    """Start the engine run of a reserved launch exactly once (its id is the reservation's)."""
    meta = host.session.read(lambda db: db.execute("SELECT * FROM run_meta WHERE run_id=?", (rid,)).fetchone())
    if meta is None or meta["state"] == "started":
        return
    with host.db.read() as s:
        exists = s.get(WfRun, rid) is not None
    if not exists:
        rel, wf_id = host.ensure_release(meta["root_rev"])
        d = host.definition(wf_id)
        vals = json.loads(meta["inputs"])
        inputs = host.session.read(lambda db: {n: json.loads(db.execute("SELECT value FROM input_version WHERE ver_id=?",
                                                                       (v,)).fetchone()[0]) for n, v in vals.items()})
        try:
            host.engine.start(d, inputs, mode="fixture", adapters=host.adapters(), run_id=rid,
                              policy={"maxActivations": meta["budget_limit"]})
        except DefinitionError as exc:
            raise rejected("the run inputs do not fit the workflow", "invalid_inputs", exc.problems) from None
    host.session.write(lambda db: db.execute("UPDATE run_meta SET state='started' WHERE run_id=?", (rid,)))


async def drive(host: Host, rid: str) -> str:
    """Drive a run (and its child invocations) until it waits, is held at a gate or ends."""
    status = await host.engine.drive(rid)
    settle_checks(host, rid)
    return status


async def tick(host: Host) -> list[str]:
    """Time out the waits whose deadline passed on the store's clock and drive each run tree that moved (the
    engine leaves a timed-out native run for its driver); the root runs driven."""
    with host.db.read() as s:
        before = {w.run_id for w in s.scalars(select(WfWait).where(WfWait.status == "active"))}
        roots = {r.id: r.root_id or r.id for r in s.scalars(select(WfRun).where(WfRun.id.in_(before)))}
    await host.engine.tick()
    with host.db.read() as s:
        moved = sorted({roots[r.id] for r in s.scalars(select(WfRun).where(WfRun.id.in_(before)))
                        if r.status == "running"})
    for root in moved:
        await drive(host, root)
    return moved


def recover(host: Host) -> list[str]:
    """After a restart: complete interrupted launches. (The engine's own `recover` resumes the runs.)"""
    rids = host.session.read(lambda db: [r[0] for r in db.execute("SELECT run_id FROM run_meta WHERE state='launching'")])
    for rid in rids:
        start_reserved(host, rid)
    return rids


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
                           "inputs": json.loads(meta["inputs"]), "state": meta["state"]}
    if root is None:
        return dict(out, status="launching")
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
            "gate": host.session.read(_held_gate, [r.id for r in tree]),
            "waits": waits(host, actor, rid)}
    return access.shown(host, actor, meta, out)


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
            for port, did in (n.get("in") or {}).items():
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
    one."""
    meta = meta_row(host, actor, rid)
    tree = {r.id: r for r in _tree(host, rid)}
    for gone in access.hidden_runs(host, actor, meta, list(tree.values())):
        tree.pop(gone)
    with host.db.read() as s:
        rows = list(s.scalars(select(WfTransition).where(WfTransition.run_id.in_(list(tree)), WfTransition.id > after)
                              .order_by(WfTransition.id).limit(limit)))
    out = []
    for t in rows:
        out.append({"cursor": t.id, "run": t.run_id, "callPath": tree[t.run_id].call_path, "seq": t.seq, "kind": t.kind,
                    "loop": t.loop_node, "round": t.iteration, "node": t.node, "handler": t.handler,
                    "attempt": t.attempt, "op": t.op_id, "outcome": t.outcome, "note": t.note,
                    "route": json.loads(t.route_json) if t.route_json else None})
    return access.shown(host, actor, meta, out)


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
                    "label": h.title if h else w.node})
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


async def reply(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Answer a clarification or decide an approval. Each admitted reply is recorded once (by requestId); the first
    one delivered wins the wait, a later one is rejected without effect."""
    meta = meta_row(host, actor, rid)
    wid = body.get("wait")
    found = next((w for w in waits(host, actor, rid) if w["wait"] == wid), None)
    key = body.get("requestId")
    if not (isinstance(key, str) and service.REQUEST_KEY.fullmatch(key)):
        raise bad("a reply needs a requestId", location="requestId")

    def admit(db):
        service.require_cap(db, actor, meta["project_id"], found["grant"] if found else "answer")
        prev = db.execute("SELECT * FROM wait_admission WHERE actor=? AND request_key=?", (actor, key)).fetchone()
        dg = digest_of({"wait": wid, "value": body.get("value")})
        if prev is not None:
            if prev["digest"] != dg:
                raise conflict("requestId already used with another reply", "request_conflict")
            return {"admission": prev["adm_id"], "state": prev["state"], "replayed": True}
        if found is None:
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
    res = await host.engine.deliver_event(REPLY_EVENT, {**corr, "value": value, "replyId": adm["admission"],
                                                        "actor": actor}, channel)
    won = bool(res.get("resumed"))
    host.session.write(lambda db: db.execute("UPDATE wait_admission SET state=?, reason=? WHERE adm_id=?",
                                             ("won" if won else "fenced", None if won else "no open wait matched",
                                              adm["admission"])))
    host.session.write(_turn, rid, "answer" if found["grant"] == "answer" else "reply", None, {"wait": wid, "value": value})
    await drive(host, rid)
    return {"admission": adm["admission"], "state": "won" if won else "fenced", "status": status_of(host, rid)}


def _turn(db, rid: str, kind: str, ver: str | None, body: dict[str, Any]) -> None:
    n = db.execute("SELECT coalesce(max(turn_no),0)+1 FROM turn WHERE run_id=?", (rid,)).fetchone()[0]
    db.execute("INSERT INTO turn(run_id,turn_no,kind,ver_id,body,seq) VALUES(?,?,?,?,?,?)",
               (rid, n, kind, ver, canonical(body), service.tick(db)))


def cancel(host: Host, actor: str, rid: str) -> dict[str, Any]:
    meta_row(host, actor, rid, "run")
    for r in sorted(_tree(host, rid), key=lambda r: -r.depth):
        if r.status not in TERMINAL:
            run = host.engine.load(r.id)
            host.engine._terminal(run, "failed", "cancelled", f"{r.node}: cancelled by {actor}", None)
    return {"run": rid, "status": status_of(host, rid)}


# ====================================================================== debug plans, gates and assertions
RULE_KINDS = ("break", "assert")


def create_plan(host: Host, actor: str, body: dict[str, Any]) -> dict[str, Any]:
    """A debug plan: typed breakpoint and assertion rules at node sites ({id, kind: break | assert, site: node path
    ("Loop/A"), call?: the call path of one call site, round?: n, expr?: Boolean expression over the node's inputs})."""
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
            if r["kind"] == "assert":
                try:
                    expr.Parser(str(r.get("expr") or "")).parse()
                except expr.ExprError as exc:
                    raise rejected(str(exc), "invalid_expression", location=f"rules[{i}].expr") from None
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


def _assert(host: Host, run: Any, r: dict[str, Any], site: str, seq: int, operands: dict[str, Any]) -> None:
    try:
        verdict = "pass" if expr.run(str(r["expr"]), operands) is True else "fail"
    except expr.ExprError:
        verdict = "unknown"
    host.session.write(_verdict, run.id, r["id"], site, seq, verdict, operands)


def sweep(host: Host, run: Any, rules: list[dict[str, Any]], hold_after: bool = True) -> bool:
    """The after-phase rules over the node steps `run` committed since the last sweep: assertions get a verdict over
    the step's inputs and committed outputs; an after breakpoint holds the run at its next checkpoint."""
    after = [r for r in rules if _phase(r) == "after"]
    last = host.swept.get(run.id, 0)
    if not after or run.seq <= last:
        host.swept[run.id] = max(last, run.seq)
        return False
    with host.db.read() as s:
        trs = list(s.scalars(select(WfTransition).where(WfTransition.run_id == run.id, WfTransition.seq > last,
                                                        WfTransition.kind == "node").order_by(WfTransition.seq)))
    held = False
    for t in trs:
        hits = [r for r in after if _matches(host, r, run, t.loop_node, t.node, t.iteration)]
        if not hits:
            continue
        outs = _node_outputs(host, run.id, t.op_id)
        site = _site(t.loop_node, t.node)
        for r in hits:
            if r["kind"] == "assert":
                _assert(host, run, r, site, t.seq, outs)
            elif hold_after and not held:
                held = host.session.write(_gate, run.id, r["id"], site, "after", t.iteration, t.seq)
    host.swept[run.id] = run.seq
    return held


def hold(host: Host, run: Any) -> bool:
    """`Engine.hold` for Studio runs, called before every activation: records a Round boundary when a Loop Round
    begins, evaluates the debug plan's rules at their sites (before: over the step's bound inputs; after: over its
    committed outputs) and holds the run at a breakpoint (or after a step) until a command releases it. A rule names
    its site in its own workflow (`Loop/A`), optionally the call path of one call site (`Loop[2]/A`, so another site
    calling the same workflow never triggers it), a Round and the workflow revision. A failed assertion is a
    verdict, never a stop."""
    root = run.root or run.id
    _boundary(host, run, root)
    rules = _plan(host, root)
    if rules is None:
        return False
    if host.session.read(lambda db: db.execute("SELECT 1 FROM gate WHERE run_id=? AND state='held'", (run.id,)).fetchone()):
        return True
    held = sweep(host, run, rules)
    site = _site(run.loop, run.node)
    for r in rules:
        if held:
            break
        if _phase(r) != "before" or not _matches(host, r, run, run.loop, run.node, run.iteration):
            continue
        if r["kind"] == "assert":
            _assert(host, run, r, site, run.seq, _node_inputs(host, run))
        else:
            held = host.session.write(_gate, run.id, r["id"], site, "before", run.iteration, run.seq)
    step = host.stepping.get(root)
    if step is not None and not held and step != (run.id, run.seq):
        host.stepping.pop(root, None)
        held = host.session.write(_gate, run.id, "step", site, "step", run.iteration, run.seq)
    return held


def settle_checks(host: Host, rid: str) -> None:
    """After a drive: the after-phase assertions of steps that ended a run (no later checkpoint calls `hold`)."""
    rules = _plan(host, rid)
    if not rules:
        return
    for r in _tree(host, rid):
        sweep(host, host.engine.load(r.id), rules, hold_after=False)


def _verdict(db, rid: str, rule: str, site: str, seq: int, verdict: str, operands: dict[str, Any]) -> None:
    db.execute("INSERT OR IGNORE INTO check_result(check_id,run_id,rule_id,site,transition_seq,verdict,operands,seq) "
               "VALUES(?,?,?,?,?,?,?,?)", ("cr_" + service.new_id()[:16], rid, rule, site, seq, verdict,
                                           canonical(operands), service.tick(db)))


def _gate(db, rid: str, rule: str, site: str, phase: str, round_: int, seq: int) -> bool:
    """Hold at (run, rule, transition) once: a gate released at this checkpoint is not held again."""
    if db.execute("SELECT 1 FROM gate WHERE run_id=? AND rule_id=? AND transition_seq=?", (rid, rule, seq)).fetchone():
        return False
    db.execute("INSERT INTO gate(gate_id,run_id,rule_id,site,phase,round,transition_seq,state,created_seq) "
               "VALUES(?,?,?,?,?,?,?,?,?)", ("gt_" + service.new_id()[:16], rid, rule, site, phase, round_ or None, seq,
                                             "held", service.tick(db)))
    return True


def _held_gate(db, ids: list[str]) -> dict[str, Any] | None:
    if not ids:
        return None
    row = db.execute(f"SELECT * FROM gate WHERE state='held' AND run_id IN ({','.join('?' * len(ids))})", ids).fetchone()
    if row is None:
        return None
    return {"gate": row["gate_id"], "run": row["run_id"], "rule": row["rule_id"], "site": row["site"],
            "phase": row["phase"], "round": row["round"], "seq": row["transition_seq"]}


async def command(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """A debugger command on a held run: `continue` (release the gate), `step` (release it and hold again before
    the next activation of the run tree) or `stop` (end the run). A command names the gate it was issued for: a
    stale one (the gate was released meanwhile) changes nothing."""
    meta_row(host, actor, rid, "debug")
    cmd, gid = body.get("command"), body.get("gate")
    if cmd not in ("continue", "step", "stop"):
        raise bad("command is continue, step or stop", location="command")
    ids = [r.id for r in _tree(host, rid)]

    def release_gate(db):
        g = _held_gate(db, ids)
        if g is None or g["gate"] != gid:
            raise conflict("the gate is not held (stale command)", "stale_command")
        db.execute("UPDATE gate SET state='released', command=?, resolved_seq=? WHERE gate_id=?",
                   (canonical({"command": cmd, "actor": actor}), service.tick(db), gid))
        return g
    g = host.session.write(release_gate)
    if cmd == "stop":
        return cancel(host, actor, rid)
    if cmd == "step":
        host.stepping[rid] = (g["run"], g["seq"])
    await drive(host, rid)
    return {"run": rid, "status": status_of(host, rid), "gate": host.session.read(_held_gate, ids)}


def verdicts(host: Host, actor: str, rid: str) -> list[dict[str, Any]]:
    meta = meta_row(host, actor, rid)
    tree = _tree(host, rid)
    gone = access.hidden_runs(host, actor, meta, tree)
    ids = [r.id for r in tree if r.id not in gone]
    rows = host.session.read(lambda db: db.execute(
        f"SELECT * FROM check_result WHERE run_id IN ({','.join('?' * len(ids))}) ORDER BY seq", ids).fetchall())
    return access.shown(host, actor, meta, [{"run": r["run_id"], "rule": r["rule_id"], "site": r["site"],
                                             "seq": r["transition_seq"], "verdict": r["verdict"],
                                             "operands": json.loads(r["operands"])} for r in rows])


# ====================================================================== Rounds and historical forks
def _boundary(host: Host, run: Any, root: str) -> None:
    """A Loop Round's safe restart boundary: the checkpoint before the first activation of the Round."""
    if not run.loop or run.iteration < 1:
        return
    entry = run.definition["nodes"][run.loop].get("entry")
    if run.node != entry:
        return
    st = {"node": run.node, "loop": run.loop, "iteration": run.iteration, "state": run.state}

    def put(db):
        if db.execute("SELECT 1 FROM boundary WHERE run_id=? AND loop=? AND round=?",
                      (run.id, run.loop, run.iteration)).fetchone():
            return
        db.execute("INSERT INTO boundary(boundary_id,run_id,loop,round,transition_seq,state,digest,charged) "
                   "VALUES(?,?,?,?,?,?,?,?)", ("bd_" + service.new_id()[:16], run.id, run.loop, run.iteration, run.seq,
                                               canonical(st), digest_of(st), _charged(host, root)))
    host.session.write(put)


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
    """The exact restart boundary of a recorded Round and a validated override of its slot values (`overrides`:
    slot → value). The preview token is what a launch must present (it expires; one launch consumes it)."""
    meta = meta_row(host, actor, rid, "run")
    b = _boundary_row(host, rid, body.get("loop"), body.get("round"))
    st = json.loads(b["state"])
    d = host.engine.load(rid).definition
    loop = d["nodes"][st["loop"]]
    slots = _slot_values(host, st, d)
    overrides = body.get("overrides") or {}
    if not isinstance(overrides, dict):
        raise bad("overrides maps slot names to values", location="overrides")
    reg = host.engine.reg(d)
    for name, v in overrides.items():
        if name not in loop["slots"]:
            raise rejected(f"{name} is not a slot of {st['loop']}", "unknown_slot", location=f"overrides.{name}")
        t = d["nodes"][st["loop"]]["data"][loop["slots"][name]["current"]]["type"] \
            if loop["slots"][name]["current"] in (loop.get("data") or {}) else d["data"].get(loop["slots"][name]["current"], {}).get("type")
        probs = check_value(v, {"ref": t}, reg.types, f"overrides.{name}") if t else []
        if probs:
            raise rejected(probs[0]["message"], probs[0]["code"], probs, location=probs[0]["path"])
    preview = {"run": rid, "boundary": b["boundary_id"], "loop": st["loop"], "round": st["iteration"],
               "slots": slots, "overrides": overrides, "parentDigest": b["digest"],
               "reused": {"rounds": list(range(1, st["iteration"])), "activations": b["charged"]},
               "budget": {"limit": meta["budget_limit"], "inherited": b["charged"]}}

    def put(db):
        tok = "fp_" + service.new_id()
        db.execute("INSERT INTO fork_preview(token,run_id,actor,body,digest,expires_at,created_seq) VALUES(?,?,?,?,?,?,?)",
                   (tok, rid, actor, canonical(preview), digest_of(preview), time.time() + FORK_TTL, service.tick(db)))
        return tok
    shown = dict(preview, slots=access.slot_view(host, actor, meta, reg, d, st["loop"], slots))
    return access.shown(host, actor, meta, dict(shown, token=host.session.write(put)))


def _boundary_row(host: Host, rid: str, loop: Any, round_: Any):
    row = host.session.read(lambda db: db.execute(
        "SELECT * FROM boundary WHERE run_id=? AND round=? AND (? IS NULL OR loop=?)", (rid, round_, loop, loop)).fetchone())
    if row is None:
        raise missing("no recorded boundary for that Round")
    return row


def fork_launch(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Launch an isolated branch run from a previewed boundary: the same release and inputs, the parent's outer data
    and the Round's slots (with the overrides) copied as they were; nothing of the parent changes. Its Rounds before
    the boundary are not run again (no work is charged for them); the branch then runs on the ordinary scheduler."""
    meta = meta_row(host, actor, rid, "run")
    tok, key = body.get("token"), body.get("requestId")

    def claim(db):
        def make():
            p = db.execute("SELECT * FROM fork_preview WHERE token=? AND run_id=?", (tok, rid)).fetchone()
            if p is None or p["actor"] != actor:
                raise missing("fork preview not found")
            if p["consumed_by"] is not None:
                raise conflict("the preview was used by another launch", "preview_consumed")
            if p["expires_at"] < time.time():
                raise conflict("the preview expired", "preview_expired")
            pv = json.loads(p["body"])
            b = db.execute("SELECT * FROM boundary WHERE boundary_id=?", (pv["boundary"],)).fetchone()
            if b is None or b["digest"] != pv["parentDigest"]:
                raise conflict("the boundary changed since the preview", "stale_preview")
            child = "run-" + service.new_id()
            db.execute("INSERT INTO run_meta(run_id,project_id,root_rev,release,mode,actor,budget_limit,inputs,plan_id,"
                       "origin,session_id,state,created_seq,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (child, meta["project_id"], meta["root_rev"], meta["release"], "normal", actor,
                        meta["budget_limit"], meta["inputs"], None, "fork", None, "launching", service.tick(db), time.time()))
            db.execute("INSERT INTO branch_origin(child_run,parent_run,boundary_id,parent_digest,overrides,override_digest,"
                       "launch_key,created_seq) VALUES(?,?,?,?,?,?,?,?)",
                       (child, rid, b["boundary_id"], b["digest"], canonical(pv["overrides"]), digest_of(pv["overrides"]),
                        key or tok, service.tick(db)))
            db.execute("UPDATE fork_preview SET consumed_by=? WHERE token=?", (child, tok))
            return {"run": child, "parent": rid, "boundary": b["boundary_id"], "round": b["round"]}
        return service.receipt(db, actor, "fork:" + rid, key, service.strip_key(body), make)
    res = host.session.write(claim)
    _start_branch(host, res["run"])
    return dict(res, status=status_of(host, res["run"]))


def _start_branch(host: Host, child: str) -> None:
    """The branch run: started like any run (same release, same frozen inputs), then moved in the same engine
    transaction discipline to the boundary checkpoint: the parent's data versions visible there are copied (new
    ids, the same values and digests), the overridden slots get new versions, and the cursor is the Round's entry."""
    o = host.session.read(lambda db: db.execute("SELECT * FROM branch_origin WHERE child_run=?", (child,)).fetchone())
    with host.db.read() as s:
        exists = s.get(WfRun, child) is not None
    if not exists:
        start_reserved(host, child)
        b = host.session.read(lambda db: db.execute("SELECT * FROM boundary WHERE boundary_id=?",
                                                    (o["boundary_id"],)).fetchone())
        st = json.loads(b["state"])
        overrides = json.loads(o["overrides"])
        _move_to_boundary(host, child, o["parent_run"], st, overrides, b["charged"])
    else:
        host.session.write(lambda db: db.execute("UPDATE run_meta SET state='started' WHERE run_id=?", (child,)))


def _move_to_boundary(host: Host, child: str, parent: str, st: dict[str, Any], overrides: dict[str, Any],
                      charged: int) -> None:
    from ..db import new_id
    from ..workflows.native.runtime import _dumps, sha

    eng = host.engine
    run = eng.load(child)
    d = run.definition
    loop = d["nodes"][st["loop"]]
    slot_of = {s["current"]: name for name, s in loop["slots"].items()}
    data = st["state"].get("data") or {}
    with host.db.write() as s:
        prow = {r.id: r for r in s.scalars(select(WfData).where(WfData.id.in_(list(data.values()))))}
        mine = {r.data_id: r for r in s.scalars(select(WfData).where(WfData.run_id == child))}
        seq = max([r.seq for r in mine.values()] or [0])
        new_data: dict[str, str] = {}
        for did, pid in data.items():
            pr = prow.get(pid)
            if pr is None:
                continue
            if pr.source == "input" and did in mine:
                new_data[did] = mine[did].id
                continue
            v = json.loads(pr.value_json)
            if did in slot_of and slot_of[did] in overrides:
                v = overrides[slot_of[did]]
            seq += 1
            nid = new_id()
            s.add(WfData(id=nid, run_id=child, seq=seq, data_id=did, scope=pr.scope, iteration=pr.iteration,
                         type_name=pr.type_name, sha256=sha(v), value_json=_dumps(v),
                         source="fork" if did in slot_of and slot_of[did] in overrides else pr.source,
                         node=pr.node, port=pr.port, op_id=pr.op_id, origin=pr.origin, value_ref=pr.value_ref))
            new_data[did] = nid
        state = copy.deepcopy(st["state"])
        state["data"] = new_data
        row = s.get(WfRun, child)
        row.state_json = _dumps(state)
        row.loop_node, row.node, row.iteration, row.attempt = st["loop"], st["node"], st["iteration"], 1
        row.version = row.version + 1
        n = len(list(s.scalars(select(WfTransition.seq).where(WfTransition.run_id == child))))
        s.add(WfTransition(run_id=child, seq=n + 1, kind="enter", loop_node=st["loop"], iteration=st["iteration"],
                           node=st["node"], note=f"branch of {parent} at round {st['iteration']}",
                           route_json=_dumps({"node": st["node"]}),
                           decision_json=_dumps({"fork": {"parent": parent, "round": st["iteration"],
                                                          "overrides": sorted(overrides)}})))
    host.session.write(lambda db: db.execute("UPDATE run_meta SET state='started' WHERE run_id=?", (child,)))


# ====================================================================== usage
def usage(host: Host, actor: str, rid: str, cut: int | None = None) -> dict[str, Any]:
    """The provider usage of a run (up to the event `cut`, a dispatch sequence), read in one snapshot: every dispatch
    attempt, and per metric the projection `usage.project` (subtotal, covered, eligible, total; absent is not zero),
    with estimates kept apart; the host calls and the provider request count when it is known."""
    meta = meta_row(host, actor, rid)

    def get(db):
        atts = db.execute("SELECT * FROM dispatch_record WHERE run_id=? AND (? IS NULL OR recorded_seq<=?) "
                          "ORDER BY recorded_seq", (rid, cut, cut)).fetchall()
        obs = db.execute("SELECT * FROM usage_observation WHERE run_id=? AND (? IS NULL OR recorded_seq<=?) "
                         "ORDER BY recorded_seq", (rid, cut, cut)).fetchall()
        return atts, obs, usage_mod.scopes(db, atts)
    atts, obs, scope = host.session.read(get)
    gone = access.hidden_ops(host, actor, meta)
    atts = [a for a in atts if a["op_id"] not in gone]  # no attempt, timing or usage of a hidden invocation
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
