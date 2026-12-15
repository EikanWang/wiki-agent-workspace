"""Historical Round forks: preview a sealed outer Round boundary, confirm one branch run, read its lineage and compare
two runs Round by Round.

A boundary (`boundary`) is the checkpoint the engine sealed at the entry of a Round of the root's Loop. A preview
resolves the author's selection to exactly one boundary (or refuses it and offers the nearest explicit entry): `before`
Round N restarts at N, `after` N needs the committed repeat into N + 1, and an inner selection (a Round of a nested
invocation) only offers the enclosing outer entry. Overrides are bounded and typed: Loop slot values at the boundary,
run inputs from the boundary forward (earlier decisions keep their original value) and simulated observation rows read
by the branch alone (`observations.visible`). The branch run inherits the prefix without executing it: the data
versions visible at the boundary are imported as fresh versions of the branch (origin: the parent version), every
reached operation of the suffix is new, and nothing of the parent changes (`branch_origin`)."""

from __future__ import annotations

import copy
import json
import time
from typing import Any

from sqlalchemy import select

from ..models import WfData, WfOperation, WfRun, WfTransition
from ..workflows.native.types import check as check_value
from . import access, observations, runs, service
from .host import Host
from .release import canonical, digest_of
from .service import bad, conflict, missing, rejected

SIDES = ("before", "after")
PREVIEW_KEYS = {"side", "round", "loop", "select", "overrides", "inputs", "observations"}


def _rounds(host: Host, rid: str) -> list[int]:
    return host.session.read(lambda db: [r[0] for r in db.execute(
        "SELECT round FROM boundary WHERE run_id=? ORDER BY round", (rid,))])


def _enclosing(host: Host, rid: str, inner: str) -> int:
    """The root's Round in which the nested invocation `inner` (or its ancestor) was called."""
    with host.db.read() as s:
        r = s.get(WfRun, inner)
        if r is None or (r.root_id or r.id) != rid or r.id == rid:
            raise missing("no such invocation of this run")
        while r.parent_id and r.parent_id != rid:
            r = s.get(WfRun, r.parent_id)
        op = s.get(WfOperation, r.call_key) if r.call_key else None
        if op is None:
            raise missing("the invocation has no recorded caller")
        return op.iteration


def _repeated(host: Host, rid: str, from_round: int) -> dict[str, Any]:
    """How much recorded work a restart at `from_round` repeats: the root's Rounds and nested invocations."""
    with host.db.read() as s:
        tree = list(s.scalars(select(WfRun).where(WfRun.root_id == rid)))
        ops = {o.op_id: o.iteration for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))}
    last = max([*_rounds(host, rid), from_round])
    calls = [r.id for r in tree if r.parent_id == rid and ops.get(r.call_key or "", 0) >= from_round]
    return {"rounds": list(range(from_round, last + 1)), "invocations": len(calls)}


def _verify_snapshot(host: Host, b: Any) -> dict[str, Any]:
    """The boundary state, after checking that every data version it names is present with its recorded digest."""
    from ..workflows.native.runtime import sha

    st = json.loads(b["state"])
    if digest_of(st) != b["digest"]:
        raise conflict("the boundary snapshot does not match its digest", "missing_snapshot")
    ids = list((st["state"].get("data") or {}).values())
    with host.db.read() as s:
        rows = {r.id: r for r in s.scalars(select(WfData).where(WfData.id.in_(ids)))} if ids else {}
    for did, vid in (st["state"].get("data") or {}).items():
        r = rows.get(vid)
        if r is None or r.sha256 != sha(json.loads(r.value_json)):
            raise conflict(f"the boundary needs the version of {did}, which is missing or corrupted", "missing_snapshot")
    return st


def _input_types(d: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """run input name -> (data id, type) of the root definition."""
    return {spec["input"]: (did, spec["type"]) for did, spec in (d.get("data") or {}).items() if spec.get("input")}


def _check_overrides(host: Host, d: dict[str, Any], st: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    reg = host.engine.reg(d)
    loop = d["nodes"][st["loop"]]
    slots = body.get("overrides") or {}
    if not isinstance(slots, dict):
        raise bad("overrides maps slot names to values", location="overrides")
    for name, v in slots.items():
        if name not in loop["slots"]:
            raise rejected(f"{name} is not a slot of {st['loop']}", "unknown_slot", location=f"overrides.{name}")
        cur = loop["slots"][name]["current"]
        t = (loop.get("data") or {}).get(cur, {}).get("type") or d["data"].get(cur, {}).get("type")
        probs = check_value(v, {"ref": t}, reg.types, f"overrides.{name}") if t else []
        if probs:
            raise rejected(probs[0]["message"], probs[0]["code"], probs, location=probs[0]["path"])
    ins = body.get("inputs") or {}
    if not isinstance(ins, dict):
        raise bad("inputs maps run input names to values", location="inputs")
    known = _input_types(d)
    for name, v in ins.items():
        if name not in known:
            raise rejected(f"{name} is not a run input", "unknown_input", location=f"inputs.{name}")
        probs = check_value(v, {"ref": known[name][1]}, reg.types, f"inputs.{name}")
        if probs:
            raise rejected(probs[0]["message"], probs[0]["code"], probs, location=probs[0]["path"])
    obs = observations.check_rows(body.get("observations") or [], "observations")
    return {"slots": slots, "inputs": ins, "observations": obs}


def _boundary(host: Host, rid: str, loop: Any, round_: int):
    row = host.session.read(lambda db: db.execute(
        "SELECT * FROM boundary WHERE run_id=? AND round=? AND (? IS NULL OR loop=?)", (rid, round_, loop, loop)).fetchone())
    if row is None:
        raise missing("no recorded boundary for that Round")
    return row


def preview(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Resolve a selection to one sealed boundary and validate the overrides. Only a safe, exact entry gets a token
    (it expires; one confirmation consumes it). An inner selection or the end of a terminal Round gets
    `{available: false, reason, offer}` instead: the explicit entry the author may preview next. Writes only the
    preview record."""
    meta = runs.meta_row(host, actor, rid, "run")
    extra = set(body) - PREVIEW_KEYS - {"requestId"}
    if extra:
        raise rejected(f"a fork cannot change {', '.join(sorted(extra))}", "unsupported_override",
                       location=sorted(extra)[0])
    side = body.get("side") or "before"
    if side not in SIDES:
        raise bad("side is before or after", location="side")
    sel = body.get("select")
    if sel is not None:
        if not isinstance(sel, dict) or not isinstance(sel.get("run"), str):
            raise bad("select names a nested invocation {run, round?}", location="select")
        outer = _enclosing(host, rid, sel["run"])
        return {"available": False, "reason": "inner_selection", "selected": sel,
                "offer": {"side": "before", "round": outer, "repeats": _repeated(host, rid, outer)}}
    n = body.get("round")
    if not (type(n) is int and n > 0):
        raise bad("round is a positive integer", location="round")
    if side == "after":
        have = _rounds(host, rid)
        if n + 1 not in have:
            if n in have:
                return {"available": False, "reason": "terminal_round",
                        "offer": {"side": "before", "round": n, "repeats": _repeated(host, rid, n)}}
            raise missing("no recorded boundary for that Round")
        n = n + 1
    b = _boundary(host, rid, body.get("loop"), n)
    st = _verify_snapshot(host, b)
    d = host.engine.load(rid).definition
    ov = _check_overrides(host, d, st, body)
    entry = {"run": rid, "boundary": b["boundary_id"], "loop": st["loop"], "round": st["iteration"],
             "node": st["node"], "seq": b["transition_seq"]}
    out = {"run": rid, "boundary": b["boundary_id"], "loop": st["loop"], "round": st["iteration"], "side": side,
           "selected": body.get("round"), "entry": entry, "slots": runs._slot_values(host, st, d),
           "overrides": ov["slots"], "inputs": ov["inputs"], "observations": ov["observations"],
           "simulated": bool(ov["observations"]), "overrideDigest": digest_of(ov), "parentDigest": b["digest"],
           "pins": {"revision": meta["root_rev"], "release": meta["release"]},
           "reused": {"rounds": list(range(1, st["iteration"])), "activations": b["charged"]},
           "repeats": _repeated(host, rid, st["iteration"]),
           "budget": {"limit": meta["budget_limit"], "inherited": b["charged"]}, "available": True,
           "wholeRun": {"side": "before", "round": 1, "repeats": _repeated(host, rid, 1)}}

    def put(db):
        tok = "fp_" + service.new_id()
        db.execute("INSERT INTO fork_preview(token,run_id,actor,body,digest,expires_at,created_seq) VALUES(?,?,?,?,?,?,?)",
                   (tok, rid, actor, canonical(out), digest_of(out), time.time() + runs.FORK_TTL, service.tick(db)))
        return tok
    # what the actor may see of it now (restricted slot values, hidden child Agents: `access`)
    shown = dict(out, slots=access.slot_view(host, actor, meta, host.engine.reg(d), d, st["loop"], out["slots"]))
    return access.shown(host, actor, meta, dict(shown, token=host.session.write(put)))


def launch(host: Host, actor: str, rid: str, body: dict[str, Any]) -> dict[str, Any]:
    """Confirm a preview: one branch run per launch request id (a retry with the same body returns the same branch,
    even after the token expired; another body under that id conflicts; a consumed token conflicts). The access,
    the token, the boundary snapshot and its digest are checked again before anything is written; the receipt,
    the lineage, the consumed token and the branch's reservation commit together."""
    meta = runs.meta_row(host, actor, rid, "run")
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
            for k in ("round", "side"):
                if k in body and body[k] != pv.get("selected" if k == "round" else k):
                    raise conflict("the confirmation names another selection than its preview", "stale_preview")
            b = db.execute("SELECT * FROM boundary WHERE boundary_id=?", (pv["boundary"],)).fetchone()
            if b is None or b["digest"] != pv["parentDigest"]:
                raise conflict("the boundary changed since the preview", "stale_preview")
            _verify_snapshot(host, b)
            child = "run-" + service.new_id()
            ov = {"slots": pv["overrides"], "inputs": pv.get("inputs") or {}, "observations": pv.get("observations") or []}
            db.execute("INSERT INTO run_meta(run_id,project_id,root_rev,release,mode,actor,budget_limit,inputs,plan_id,"
                       "origin,session_id,state,created_seq,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (child, meta["project_id"], meta["root_rev"], meta["release"], "normal", actor,
                        meta["budget_limit"], meta["inputs"], None, "fork", None, "launching", service.tick(db), time.time()))
            db.execute("INSERT INTO branch_origin(child_run,parent_run,boundary_id,parent_digest,overrides,override_digest,"
                       "launch_key,created_seq) VALUES(?,?,?,?,?,?,?,?)",
                       (child, rid, b["boundary_id"], b["digest"], canonical(ov), digest_of(ov), key or tok,
                        service.tick(db)))
            db.execute("UPDATE fork_preview SET consumed_by=? WHERE token=?", (child, tok))
            return {"run": child, "parent": rid, "boundary": b["boundary_id"], "round": b["round"]}
        return service.receipt(db, actor, "fork:" + rid, key, service.strip_key(body), make)
    res = host.session.write(claim)
    start(host, res["run"])
    return dict(res, status=runs.status_of(host, res["run"]))


def _moved(host: Host, child: str) -> bool:
    with host.db.read() as s:
        return s.scalar(select(WfTransition.seq).where(WfTransition.run_id == child, WfTransition.kind == "enter",
                                                       WfTransition.note.like("branch of %"))) is not None


def start(host: Host, child: str) -> None:
    """Start a confirmed branch exactly once: the run is created like any run (same release and frozen inputs) and
    moved to the boundary checkpoint before anything executes. Recovery after an interruption between the two
    finishes the move (it never runs the prefix)."""
    o = host.session.read(lambda db: db.execute("SELECT * FROM branch_origin WHERE child_run=?", (child,)).fetchone())
    with host.db.read() as s:
        exists = s.get(WfRun, child) is not None
    if not exists:
        runs.start_reserved(host, child)
    if not _moved(host, child):
        b = host.session.read(lambda db: db.execute("SELECT * FROM boundary WHERE boundary_id=?",
                                                    (o["boundary_id"],)).fetchone())
        ov = json.loads(o["overrides"])
        if "slots" not in ov:
            ov = {"slots": ov, "inputs": {}, "observations": []}
        _move(host, child, o["parent_run"], json.loads(b["state"]), ov, b["transition_seq"])
    host.session.write(lambda db: db.execute("UPDATE run_meta SET state='started' WHERE run_id=?", (child,)))


def recover(host: Host) -> list[str]:
    """Branches whose confirmation committed but whose run was not yet moved to its boundary."""
    rids = host.session.read(lambda db: [r[0] for r in db.execute(
        "SELECT m.run_id FROM run_meta m JOIN branch_origin o ON o.child_run=m.run_id WHERE m.state='launching'")])
    for rid in rids:
        start(host, rid)
    return rids


def _move(host: Host, child: str, parent: str, st: dict[str, Any], ov: dict[str, Any], cut: int) -> None:
    from ..db import new_id
    from ..workflows.native.runtime import _dumps, sha

    eng = host.engine
    run = eng.load(child)
    d = run.definition
    loop = d["nodes"][st["loop"]]
    slot_of = {s["current"]: name for name, s in loop["slots"].items()}
    input_of = {did: name for name, (did, _t) in _input_types(d).items()}
    data = st["state"].get("data") or {}
    with host.db.write() as s:
        prow = {r.id: r for r in s.scalars(select(WfData).where(WfData.id.in_(list(data.values()))))}
        mine = {r.data_id: r for r in s.scalars(select(WfData).where(WfData.run_id == child))}
        seq = max([r.seq for r in mine.values()] or [0])
        new_data: dict[str, str] = {}
        imports: dict[str, Any] = {}
        for did, pid in data.items():
            pr = prow.get(pid)
            if pr is None:
                raise conflict(f"the boundary needs the version of {did}", "missing_snapshot")
            changed = (did in slot_of and slot_of[did] in ov["slots"]) or (did in input_of and input_of[did] in ov["inputs"])
            if pr.source == "input" and did in mine and not changed:
                new_data[did] = mine[did].id
                continue
            v = json.loads(pr.value_json)
            if did in slot_of and slot_of[did] in ov["slots"]:
                v = ov["slots"][slot_of[did]]
            elif did in input_of and input_of[did] in ov["inputs"]:
                v = ov["inputs"][input_of[did]]
            seq += 1
            nid = new_id()
            s.add(WfData(id=nid, run_id=child, seq=seq, data_id=did, scope=pr.scope, iteration=pr.iteration,
                         type_name=pr.type_name, sha256=sha(v), value_json=_dumps(v),
                         source="fork" if changed else pr.source, node=pr.node, port=pr.port, op_id=pr.op_id,
                         origin=pr.origin, value_ref=pr.value_ref))
            new_data[did] = nid
            imports[did] = {"version": nid, "changed": changed,
                            "origin": {"run": pr.run_id, "version": pid, "cut": cut, "sha256": pr.sha256}}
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
                                                          "overrides": sorted(ov["slots"]),
                                                          "inputs": sorted(ov["inputs"]),
                                                          "observations": [x["id"] for x in ov["observations"]],
                                                          "cut": cut, "imports": imports}})))


# ====================================================================== lineage and comparison
def _ops(host: Host, rid: str) -> list[dict[str, Any]]:
    """Every operation of a run tree with the root Round it belongs to."""
    with host.db.read() as s:
        tree = {r.id: r for r in s.scalars(select(WfRun).where(WfRun.root_id == rid))}
        ops = list(s.scalars(select(WfOperation).where(WfOperation.run_id.in_(list(tree)))))
    by_id = {o.op_id: o for o in ops}

    def outer(run_id: str, it: int) -> int:
        r = tree[run_id]
        while r.parent_id and r.id != rid:
            caller = by_id.get(r.call_key or "")
            it = caller.iteration if caller else it
            r = tree[r.parent_id]
        return it
    return [{"op": o.op_id, "run": o.run_id, "node": o.node, "round": outer(o.run_id, o.iteration),
             "localRound": o.iteration, "attempts": o.attempts, "status": o.status} for o in ops]


def lineage(host: Host, actor: str, rid: str) -> dict[str, Any]:
    """Where a branch came from and what it did itself: the parent, the boundary, the overrides, the inherited
    prefix (the parent's Rounds and its charged activations at the boundary, never counted again) and the fresh
    work of the branch (its own operations and attempts, by root Round)."""
    runs.meta_row(host, actor, rid)
    o = host.session.read(lambda db: db.execute("SELECT * FROM branch_origin WHERE child_run=?", (rid,)).fetchone())
    mine = _ops(host, rid)
    fresh = {"activations": runs._charged(host, rid), "operations": len(mine),
             "attempts": sum(x["attempts"] for x in mine), "rounds": sorted({x["round"] for x in mine if x["round"]})}
    if o is None:
        return {"run": rid, "parent": None, "inherited": None, "fresh": fresh}
    b = host.session.read(lambda db: db.execute("SELECT * FROM boundary WHERE boundary_id=?", (o["boundary_id"],)).fetchone())
    ov = json.loads(o["overrides"])
    prefix = [x for x in _ops(host, o["parent_run"]) if x["round"] < b["round"]]
    with host.db.read() as s:
        t = s.scalar(select(WfTransition).where(WfTransition.run_id == rid, WfTransition.kind == "enter",
                                                WfTransition.note.like("branch of %")))
    moved = (json.loads(t.decision_json) if t is not None and t.decision_json else {}).get("fork") or {}
    return {"run": rid, "parent": o["parent_run"], "boundary": o["boundary_id"], "round": b["round"],
            "overrides": ov, "overrideDigest": o["override_digest"], "simulated": bool(observations.overlay(ov)),
            "inherited": {"rounds": list(range(1, b["round"])), "activations": b["charged"],
                          "operations": len(prefix), "attempts": sum(x["attempts"] for x in prefix)},
            "cut": moved.get("cut"), "imports": moved.get("imports") or {}, "fresh": fresh}


def _steps(host: Host, actor: str, rid: str) -> dict[int, list[dict[str, Any]]]:
    """The root-level steps of a run by Round; a branch resolves its inherited Rounds from their owner (each up to
    the boundary it was forked from), marked `inherited`."""
    out: dict[int, list[dict[str, Any]]] = {}
    o = host.session.read(lambda db: db.execute(
        "SELECT o.parent_run, b.round FROM branch_origin o JOIN boundary b USING(boundary_id) WHERE o.child_run=?",
        (rid,)).fetchone())
    if o is not None:
        for n, evs in _steps(host, actor, o["parent_run"]).items():
            if n < o["round"]:
                out[n] = [dict(e, inherited=True) for e in evs]
    for e in runs.events(host, actor, rid):
        if e["run"] == rid and e["kind"] in ("node", "resume", "return", "exit", "repeat") and e["round"]:
            out.setdefault(e["round"], []).append(e)
    return out


def _inputs(host: Host, rid: str, op: str | None) -> dict[str, Any]:
    if not op:
        return {}
    with host.db.read() as s:
        t = s.scalar(select(WfTransition).where(WfTransition.run_id == rid, WfTransition.op_id == op,
                                                WfTransition.kind.in_(("node", "resume"))))
    dec = json.loads(t.decision_json) if t is not None and t.decision_json else {}
    ids = {p: (a or {}).get("version") or (a or {}).get("id") for p, a in (dec.get("inputs") or {}).items()}
    vals = runs._values(host, [v for v in ids.values() if v])
    return {p: vals.get(v) for p, v in ids.items() if v in vals}


def diff(host: Host, actor: str, child: str) -> dict[str, Any]:
    """What a branch changed against the run it was forked from, aligned by root Round and node (the branch's
    inherited Rounds resolved from their owner): the Rounds only one side reached, per Round the nodes missing on
    either side, the first node whose input operands differ (with both values), the selected outcome of each step
    and each side's requested and effective Loop exit. Comparing arbitrary runs is not a fork concern."""
    runs.meta_row(host, actor, child, "run")
    o = host.session.read(lambda db: db.execute("SELECT parent_run FROM branch_origin WHERE child_run=?",
                                                (child,)).fetchone())
    if o is None:
        raise rejected("the run is not a fork", "not_a_fork", location="run")
    source = o["parent_run"]
    runs.meta_row(host, actor, source, "run")
    sides = {"source": _steps(host, actor, source), "fork": _steps(host, actor, child)}
    ss, sf = sides["source"], sides["fork"]
    rounds = []
    first = None
    for n in sorted(set(ss) | set(sf)):
        xs = [e for e in ss.get(n, []) if e["kind"] in ("node", "resume", "return")]
        xf = [e for e in sf.get(n, []) if e["kind"] in ("node", "resume", "return")]
        ns, nf = [e["node"] for e in xs], [e["node"] for e in xf]
        row: dict[str, Any] = {"round": n, "onlySource": [x for x in ns if x not in nf],
                               "onlyFork": [x for x in nf if x not in ns],
                               "missing": "fork" if n not in sf else "source" if n not in ss else None, "steps": []}
        for es in xs:
            ef = next((e for e in xf if e["node"] == es["node"]), None)
            if ef is None:
                continue
            i_s, i_f = _inputs(host, es["run"], es["op"]), _inputs(host, ef["run"], ef["op"])
            changed = sorted(p for p in set(i_s) | set(i_f) if i_s.get(p) != i_f.get(p))
            row["steps"].append({"node": es["node"], "outcome": [es["outcome"], ef["outcome"]],
                                 "inherited": bool(ef.get("inherited")),
                                 "changed": {p: [i_s.get(p), i_f.get(p)] for p in changed}})
            if changed and first is None:
                first = {"round": n, "node": es["node"], "port": changed[0], "source": i_s.get(changed[0]),
                         "fork": i_f.get(changed[0])}
        rounds.append(row)
    ends = {}
    for k, rid in (("source", source), ("fork", child)):
        r = runs.get_run(host, actor, rid)
        last = max(sides[k], default=None)
        steps = sides[k].get(last, []) if last else []
        branch = [e for e in steps if e["kind"] == "node" and (e.get("route") or {}).get("repeat")]
        ends[k] = {"status": r["status"], "exitReason": r["exitReason"], "rounds": last,
                   "requested": "repeat" if branch else (r["exitReason"] or None),
                   "forced": bool(branch) and r["exitReason"] == "budget_exhausted",
                   "outputs": r["outputs"]}
    return {"source": source, "fork": child, "rounds": rounds, "firstChange": first, "ends": ends}
