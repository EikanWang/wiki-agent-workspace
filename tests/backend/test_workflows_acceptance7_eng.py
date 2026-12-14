"""Stage 4 qualification of the V7 package, engine half: the cases whose earlier evidence left a gap (contracts/
Composition.md CMP-06, CMP-10, CMP-12; contracts/Native.md CAN-04; acceptance/Engine.md CFG-02; acceptance/Skills.md
E19, E20), each against the real executor and, where the case names an import, run or replay, the app's API.
Synthetic data only: every run uses a fixture world or a test-only release."""

from __future__ import annotations

import asyncio
import json
import re

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfDefinition, WfOperation, WfRun, WfTransition
from backend.app.workflows import fixtures4 as fx4
from backend.app.workflows import oracle
from backend.app.workflows.adapters import Adapters
from backend.app.workflows.engine import Conflict, Engine
from backend.app.workflows.fixtures import SimulatedCrash, autopilot_drive
from backend.app.workflows.native import runtime, service
from test_workflows_composition import (LAT, _internal, _ms, _optimize_with, approval_child, call, copy_child, done,
                                        held, restarted, row, run_generic, runs, store, trs, values, wf, world)
from test_workflows_engine4 import counting_graph, counting_registry

W = "/api/v1/workflows"
L = "/api/v1/library"


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def _stored(h) -> list[tuple[str, int, str]]:
    with h.ctx.db.read() as s:
        return sorted((d.wf_id, d.revision, d.definition_json) for d in s.scalars(select(WfDefinition)))


def _tr(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        out = list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))
        for t in out:
            s.expunge(t)
        return out


def _run(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        s.expunge(r)
        return r


# =========================================================================== CMP-06 boundary errors at the import API
@pytest.mark.parametrize("edit, path, code", [
    (lambda d, n: n["in"].pop("outerRound"), "nodes.tune.nodes.roundAgent.in", "missing_input"),
    (_ms, "nodes.tune.nodes.roundAgent.in.baseUs", "unit_mismatch"),
    (_internal, "nodes.tune.nodes.roundAgent.out.latest", "unknown_port"),
    (lambda d, n: n["next"].pop("partial"), "nodes.tune.nodes.roundAgent.next", "missing_route"),
], ids=["missing-input", "changed-unit", "internal-value", "missing-return-route"])
async def test_cmp06_each_boundary_error_fails_the_import_at_the_call_and_stores_nothing(running_app, edit, path, code):
    h = await running_app()
    api = h.api
    assert (await api.post(f"{W}/templates/optimize")).status_code == 201  # the caller and its two children
    before = _stored(h)
    r = await api.post(f"{W}/import", json={"text": json.dumps(_optimize_with(edit))})
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["code"] == "INVALID_DEFINITION"
    at = [p for p in err["details"]["problems"] if p["path"] == path]
    assert at and at[0].get("code") == code, err["details"]["problems"]
    assert path in err["message"]  # the summary names the call port or outcome too
    # nothing was stored: no new revision of the caller, no child, no draft
    assert _stored(h) == before
    assert [x["revision"] for x in (await api.get(f"{W}/optimize")).json()["revisions"]] == [1]
    assert (await api.get(f"{W}/optimize/draft")).status_code == 404
    # the unedited project imports: only the boundary edit was refused
    ok = await api.post(f"{W}/import", json={"text": json.dumps(_optimize_with(lambda d, n: None))})
    assert ok.status_code == 201 and ok.json()["created"] is False


# =========================================================================== CMP-10 a pinned run and the adoption
async def test_cmp10_the_old_run_and_its_replay_resolve_the_original_child_bytes_after_adoption(running_app):
    from backend.app.workflows.routes import engine

    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    v1_child = copy_child(1)
    assert (await api.post(f"{W}/import", json={"text": json.dumps(v1_child)})).status_code == 201
    assert (await api.post(f"{W}/import", json={"text": json.dumps(held("copy-child"))})).status_code == 201
    # the pinned run waits before it calls its child: the child is launched only after the adoption
    old = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-1"},
                                                            "autopilot": False})).json()
    assert (old["status"], old["revision"], old["node"]) == ("waiting", 1, "hold")
    pinned = (await api.get(f"{W}/runs/{old['id']}")).json()["resolved"]["_definitions"]
    assert set(pinned) == {"copy-child@1"} and pinned["copy-child@1"]["definition"] == v1_child
    v1_sha = runtime.sha(v1_child)
    assert pinned["copy-child@1"]["sha256"] == v1_sha

    # a new child revision, adopted in a new caller revision
    v2_child = copy_child(2)
    r = await api.post(f"{W}/import", json={"text": json.dumps(v2_child)})
    assert r.status_code == 201 and r.json()["definition"]["revision"] == 2
    ref = {"id": "copy-child", "revision": 2}
    pv = (await api.post(f"{L}/workflows/held/implementation/preview", json={"site": ["call"], "workflow": ref})).json()
    assert pv["runnable"], pv["diagnostics"]
    r = await api.post(f"{L}/workflows/held/implementation", json={"site": ["call"], "workflow": ref, "revision": 1,
                                                                  "token": pv["token"]})
    assert r.status_code == 201 and (r.json()["fromRevision"], r.json()["toRevision"]) == (1, 2), r.text
    assert (await api.get(f"{W}/held")).json()["definition"]["nodes"]["call"]["workflow"] == ref

    # the old run resumes and launches its child from the bytes it pinned
    res = await eng.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, eng.load(old["id"]).channel)
    assert res["resumed"] == [old["id"]]
    od = (await api.get(f"{W}/runs/{old['id']}")).json()
    assert (od["status"], od["revision"]) == ("completed", 1)
    assert od["definition"]["nodes"]["call"]["workflow"] == {"id": "copy-child", "revision": 1}
    assert set(od["resolved"]["_definitions"]) == {"copy-child@1"}
    assert od["resolved"]["_nodes"]["call"]["sha256"] == v1_sha
    (kid,) = (await api.get(f"{W}/runs/{old['id']}/invocations")).json()["tree"]["children"]
    assert kid["workflow"] == {"id": "copy-child", "revision": 1}
    kd = (await api.get(f"{W}/runs/{kid['run']}")).json()
    assert kd["revision"] == 1 and kd["definition"] == v1_child and runtime.sha(kd["definition"]) == v1_sha
    assert kd["resolved"]["_call"]["sha256"] == v1_sha
    # the replay of the old invocation shows revision 1: its End read `copied`, which revision 2 no longer reads
    rp = (await api.get(f"{W}/runs/{kid['run']}/replay")).json()
    assert rp["revision"] == 1 and rp["status"] == "completed"
    assert rp["nodes"]["done"]["inputs"]["latency"]["data"] == "copied"
    assert rp["nodes"]["done"]["inputs"]["latency"]["state"] == "read"
    prp = (await api.get(f"{W}/runs/{old['id']}/replay")).json()
    assert prp["revision"] == 1 and prp["nodes"]["done"]["inputs"]["latency"]["data"] == "got"

    # only the new caller revision uses the new child
    new = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-2"},
                                                            "autopilot": False})).json()
    assert (new["status"], new["revision"]) == ("waiting", 2)
    await eng.deliver_event("demo.approved", {"ticket": "T-2", "by": "reviewer"}, eng.load(new["id"]).channel)
    nd = (await api.get(f"{W}/runs/{new['id']}")).json()
    assert nd["status"] == "completed" and set(nd["resolved"]["_definitions"]) == {"copy-child@2"}
    (nkid,) = (await api.get(f"{W}/runs/{new['id']}/invocations")).json()["tree"]["children"]
    assert nkid["workflow"] == ref
    nkd = (await api.get(f"{W}/runs/{nkid['run']}")).json()
    assert nkd["definition"] == v2_child and runtime.sha(nkd["definition"]) != v1_sha
    nrp = (await api.get(f"{W}/runs/{nkid['run']}/replay")).json()
    assert nrp["revision"] == 2 and nrp["nodes"]["done"]["inputs"]["latency"]["data"] == "latency"
    # and the old run's records are unchanged by the new one
    assert (await api.get(f"{W}/runs/{old['id']}")).json()["transitions"] == od["transitions"]
    assert (await api.get(f"{W}/runs/{kid['run']}/replay")).json() == rp


async def test_cmp10_the_callers_replay_shows_its_pinned_call_and_the_child_revision_it_returned_from(running_app):
    from backend.app.workflows.routes import engine

    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    for d in (copy_child(1), held("copy-child"), copy_child(2)):
        assert (await api.post(f"{W}/import", json={"text": json.dumps(d)})).status_code == 201
    run = (await api.post(f"{W}/held/runs?wait=true", json={"inputs": {"latencyUs": 5, "ticket": "T-1"},
                                                            "autopilot": False})).json()
    await eng.deliver_event("demo.approved", {"ticket": "T-1", "by": "reviewer"}, eng.load(run["id"]).channel)
    assert (await api.get(f"{W}/runs/{run['id']}")).json()["status"] == "completed"
    rp = (await api.get(f"{W}/runs/{run['id']}/replay")).json()
    assert rp["revision"] == 1 and rp["nodes"]["done"]["inputs"]["latency"]["state"] == "read"
    node = rp["nodes"]["call"]
    assert node["state"] == "ran" and node["outcome"] == "completed", node
    assert node["outputs"]["final"]["data"] == "got" and node["outputs"]["final"]["value"] == 5
    kid = (await api.get(f"{W}/runs/{node['call']['run']}")).json()
    assert node["call"]["workflow"]["revision"] == kid["revision"] == 1 and kid["workflow"] == "copy-child"
    assert all(v["state"] == "read" for v in node["inputs"].values()) and node["inputs"]


# =========================================================================== CFG-02 per-iteration carry values
async def test_cfg02_each_iteration_reads_and_commits_the_carried_count(running_app):
    from backend.app.workflows.routes import engine

    reg = counting_registry()
    reads: dict[str, list[tuple[int, str, int]]] = {}

    def recording(h):
        inner = h.run

        def run(hc):
            reads.setdefault(hc.run.id, []).append((hc.iteration, hc.node, hc.param("count")))
            return inner(hc)
        h.run = run

    for h_ in reg.handlers.values():
        if h_.kind == "task":
            recording(h_)
    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    eng.releases[reg.release] = reg
    assert (await api.put(f"{W}/cfg02-count", json={"definition": counting_graph("a"), "baseRevision": 0})).status_code == 200
    assert (await api.put(f"{W}/cfg02-count", json={"definition": counting_graph("b"), "baseRevision": 1})).json()[
        "definition"]["revision"] == 2

    async def go(rev: int) -> str:
        r = await api.post(f"{W}/cfg02-count/runs?wait=true", json={"revision": rev, "inputs": {"start": 0, "limit": 6}})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def committed(rid: str) -> list[tuple[int, str, int]]:
        return [(t.iteration, t.node, json.loads(t.patch_json)["count"]) for t in _tr(h.ctx.db, rid)
                if t.kind == "node" and t.patch_json and "count" in json.loads(t.patch_json)]

    def entries(rid: str) -> list[tuple[str, int, str]]:
        return [(t.kind, json.loads(t.route_json).get("iteration", 1), json.loads(t.route_json).get("repeat") or
                 json.loads(t.route_json).get("node")) for t in _tr(h.ctx.db, rid) if t.kind in ("enter", "repeat")]

    one = await go(1)
    # revision 1: A B C / A B C; iteration 2 starts from the carried 3 at A
    assert reads[one] == [(1, "a", 0), (1, "b", 1), (1, "c", 3), (2, "a", 3), (2, "b", 4), (2, "c", 6)]
    assert committed(one) == [(1, "a", 1), (1, "b", 3), (2, "a", 4), (2, "b", 6)]
    assert entries(one) == [("enter", 1, "a"), ("repeat", 2, "a")]
    two = await go(2)
    # revision 2: A B C / B C / B C; each repeat carries the count of the iteration it ends
    assert reads[two] == [(1, "a", 0), (1, "b", 1), (1, "c", 3), (2, "b", 3), (2, "c", 5), (3, "b", 5), (3, "c", 7)]
    assert committed(two) == [(1, "a", 1), (1, "b", 3), (2, "b", 5), (3, "b", 7)]
    assert entries(two) == [("enter", 1, "a"), ("repeat", 2, "b"), ("repeat", 3, "b")]
    for rid, count in ((one, 6), (two, 7)):
        r = _run(h.ctx.db, rid)
        assert (r.status, r.exit_reason, json.loads(r.output_json)["count"]) == ("completed", "complete", count)
    # the replay of revision 1 carries the same values with the same handlers and executor
    again = await go(1)
    assert reads[again] == reads[one] and committed(again) == committed(one)
    assert json.loads(_run(h.ctx.db, again).definition_json) == (await api.get(f"{W}/cfg02-count?revision=1")).json()["definition"]


# =========================================================================== CAN-04 two asynchronous arrivals
def two_arrivals() -> dict:
    """Each arm parks on its own approval child; the Join reads both returned values; then one task (the work)."""
    return wf("two-arrivals", "fork", {**LAT, "ticket": {"type": "Ticket", "input": "ticket"},
                                       "ticket2": {"type": "Ticket", "input": "ticket2"}, "opened": {"type": "ArmList"},
                                       "arms": {"type": "ArmList"}, "aFinal": {"type": "LatencyUs"},
                                       "bFinal": {"type": "LatencyUs"}, "copied": {"type": "LatencyUs"}}, {
        "fork": {"kind": "fork", "arms": [{"id": "a", "node": "callA"}, {"id": "b", "node": "callB"}],
                 "out": {"openedArms": "opened"}, "join": "join"},
        "callA": call("approval", {"latencyUs": "latency", "ticket": "ticket"}, {"final": "aFinal"}, "join"),
        "callB": call("approval", {"latencyUs": "latency", "ticket": "ticket2"}, {"final": "bFinal"}, "join"),
        "join": {"kind": "join", "fork": "fork", "in": {"a": "aFinal", "b": "bFinal"}, "out": {"completedArms": "arms"},
                 "next": {"done": {"node": "work"}}},
        "work": {"kind": "task", "handler": "demo.copy", "in": {"latency": "bFinal"}, "out": {"latency": "copied"},
                 "next": {"done": {"node": "done"}}},
        "done": done("copied")})


def _accepted(db: Database, rid: str) -> list[tuple]:
    return [(t.kind, t.iteration, t.node, t.outcome) for t in trs(db, rid) if t.kind not in ("start", "call", "return")]


@pytest.mark.parametrize("first", ["T-1", "T-2"], ids=["a-then-b", "b-then-a"])
async def test_can04_two_inputs_arriving_separately_in_either_order_start_no_work_early(db, first):
    second = "T-2" if first == "T-1" else "T-1"
    eng = Engine(db)
    store(eng, approval_child())
    rid = await run_generic(eng, two_arrivals(), {"latencyUs": 5, "ticket": "T-1", "ticket2": "T-2"})
    kid = {json.loads(k.inputs_json)["ticket"]: k.id for k in runs(db, "approval")}
    port = {"T-1": "aFinal", "T-2": "bFinal"}
    assert (row(db, rid).status, row(db, rid).node) == ("waiting", "join")
    assert values(db, rid, "aFinal") == values(db, rid, "bFinal") == []
    ch = eng.load(rid).channel

    # the first input arrives: its value is committed, and nothing that needs both runs
    got = await eng.deliver_event("demo.approved", {"ticket": first, "by": "reviewer"}, ch)
    assert got["resumed"] == [kid[first]]
    assert row(db, rid).status == "waiting"
    assert values(db, rid, port[first]) == [(0, 5, "call")] and values(db, rid, port[second]) == []
    steps = [(t.kind, t.node) for t in trs(db, rid)]
    assert ("node", "join") not in steps and ("node", "work") not in steps
    assert [c for c in world(db, rid)["calls"] if c[0] == "demo.copy"] == []
    with db.read() as s:
        assert s.scalar(select(WfOperation.op_id).where(WfOperation.run_id == rid, WfOperation.node == "work")) is None
    # a duplicate of the first arrival, then a restart before the second: still no early work
    assert (await eng.deliver_event("demo.approved", {"ticket": first, "by": "reviewer"}, ch))["duplicate"] is True
    eng2 = restarted(db)
    await eng2.recover()
    await eng2.drive(rid)
    assert row(db, rid).status == "waiting" and ("node", "join") not in [(t.kind, t.node) for t in trs(db, rid)]
    assert [c for c in world(db, rid)["calls"] if c[0] == "demo.copy"] == []

    # the second input arrives: the Join fires once, then the work runs once
    got = await eng2.deliver_event("demo.approved", {"ticket": second, "by": "reviewer"}, ch)
    assert got["resumed"] == [kid[second]]
    assert (row(db, rid).status, json.loads(row(db, rid).output_json)["outputs"]["final"]) == ("completed", 5)
    steps = [(t.kind, t.node) for t in trs(db, rid)]
    assert steps.count(("node", "join")) == 1 and steps.count(("node", "work")) == 1
    assert steps.index(("return", {"T-1": "callA", "T-2": "callB"}[first])) < steps.index(
        ("return", {"T-1": "callA", "T-2": "callB"}[second])) < steps.index(("node", "join"))
    assert values(db, rid, "arms") == [(0, ["a", "b"], "output")]  # declaration order, whichever arrived first
    assert [c for c in world(db, rid)["calls"] if c[0] == "demo.copy"] == [["demo.copy", 5]]
    join = json.loads(next(t for t in trs(db, rid) if t.kind == "node" and t.node == "join").decision_json)
    versions = {did: v for did, v in ((d, values(db, rid, d)) for d in ("aFinal", "bFinal"))}
    assert set(join["inputs"]) == {"a", "b"} and all(len(v) == 1 for v in versions.values())
    before = (_accepted(db, rid), world(db, rid)["calls"])

    # a duplicate notification of the second, then a restart and a replay: exactly one committed call per activation
    assert (await eng2.deliver_event("demo.approved", {"ticket": second, "by": "reviewer"}, ch))["duplicate"] is True
    eng3 = restarted(db)
    await eng3.recover()
    await asyncio.gather(eng3.drive(rid), eng3.drive(rid))
    assert (_accepted(db, rid), world(db, rid)["calls"]) == before
    with db.read() as s:
        ops = [o.op_id for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))]
    assert len(ops) == len(set(ops)) and sum(op.endswith(":work") for op in ops) == 1
    rp = service.replay(eng3, rid, "author")
    assert rp["nodes"]["join"]["state"] == "ran" and rp["nodes"]["work"]["state"] == "ran"
    assert {p: i["state"] for p, i in rp["nodes"]["join"]["inputs"].items()} == {"a": "read", "b": "read"}
    assert rp["nodes"]["work"]["outputs"]["latency"]["value"] == 5
    assert _accepted(db, rid) == [("node", 0, "fork", "opened"), ("node", 0, "join", "done"), ("node", 0, "work", "done"),
                                  ("end", 0, "done", "completed")]


# =========================================================================== CMP-12 the earlier projects run as before
def _norm(v, rid: str):
    return json.loads(json.dumps(v).replace(rid, "<run>"))


def _shape(detail: dict) -> list[tuple]:
    return [(t["kind"], t["loop"], t["iteration"], t["node"], t["handler"], t["attempt"], t["outcome"],
             _norm(t["route"], detail["id"]), t["patch"]) for t in detail["transitions"]]


def _out(detail: dict):
    """The run's output; a native run's `data` names fresh version ids per run, so only its ports are compared."""
    out = _norm(detail["output"], detail["id"])
    if isinstance(out, dict) and isinstance(out.get("data"), dict):
        out["data"] = sorted(out["data"])
    return out


async def test_cmp12_schema_2_and_3_projects_execute_as_before_after_reopen_and_restart(running_app, settings):
    from backend.app.workflows.fixtures import TEMPLATES_DIR

    h = await running_app()
    api = h.api
    tpl2 = json.loads((TEMPLATES_DIR / "wiki-evidence-review.json").read_text("utf-8"))
    assert (await api.post(f"{W}/import", json={"text": json.dumps(tpl2)})).status_code == 201
    assert (await api.post(f"{W}/templates/latency-canvas")).status_code == 201
    tpl3 = (await api.get(f"{W}/latency-canvas")).json()["definition"]
    assert (tpl2["schemaVersion"], tpl3["schemaVersion"]) == (2, 3)
    projects = (("wiki-evidence-review", tpl2, {"mode": "fixture"}), ("latency-canvas", tpl3, {}))
    first: dict[str, dict] = {}
    for wid, _, body in projects:
        run = (await api.post(f"{W}/{wid}/runs?wait=true", json=body)).json()
        first[wid] = (await api.get(f"{W}/runs/{run['id']}")).json()
    exported = {wid: (await api.get(f"{W}/{wid}/export")).json()["project"] for wid, _, _ in projects}

    await h.stop()  # reopen: a restart of the host, then the exported projects imported again
    h = await running_app(settings)
    api = h.api
    for wid, tpl, body in projects:
        again = (await api.post(f"{W}/import", json={"bundle": exported[wid]})).json()
        assert again["created"] is False and again["definition"] == tpl
        got = (await api.get(f"{W}/{wid}")).json()
        assert got["definition"] == tpl and [x["revision"] for x in got["revisions"]] == [tpl["revision"]]
        before = first[wid]
        kept = (await api.get(f"{W}/runs/{before['id']}")).json()
        assert kept["transitions"] == before["transitions"] and kept["output"] == before["output"]
        assert kept["definition"] == tpl and kept["resolved"] == before["resolved"]
        run = (await api.post(f"{W}/{wid}/runs?wait=true", json=body)).json()
        now = (await api.get(f"{W}/runs/{run['id']}")).json()
        same = ("status", "exitReason", "revision", "release", "iteration", "mode", "fixture")
        assert {k: now[k] for k in same} == {k: before[k] for k in same}
        assert now["status"] == "completed"
        assert _shape(now) == _shape(before)  # the same transitions, in order, with the same routes
        assert _out(now) == _out(before)
        assert now["definition"] == before["definition"] == tpl
        if wid == "wiki-evidence-review":
            assert oracle.first_divergence(oracle.load("wiki4"), oracle.rows(h.ctx.db, run["id"])) is None
        else:
            assert now["output"]["outputs"] == {"final": 69, "status": "completed"}


# =========================================================================== E19 restart at each staged Wiki handoff
WIKI_CARRY = ("evidence", "sourceDecisions", "draft", "claimDecisions", "findings", "coverage", "progress")
STAGED = ("submission", "stagedAssessments", "stagedReview")
ROLES = ("wiki.research", "wiki.source_review", "wiki.write", "wiki.final_review")


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _anon(v, rid: str):
    """`v` without the run id and the generated record ids (audit records, reads), which differ between two runs."""
    return json.loads(UUID.sub("<id>", json.dumps(v).replace(rid, "<run>")))


def _restart(db: Database) -> Engine:
    def factory(r: WfRun) -> Adapters:
        return fx4.adapters_for(r.fixture or "", fx4.make_world(r.fixture or "", json.loads(r.world_json)))
    return Engine(db, adapters_factory=factory)


def _roles(db: Database, rid: str) -> dict[str, list[int]]:
    from backend.app.models import WfInvocation

    out: dict[str, list[int]] = {}
    with db.read() as s:
        for i in s.scalars(select(WfInvocation).where(WfInvocation.run_id == rid).order_by(WfInvocation.created_at)):
            out.setdefault(i.role, []).append(i.iteration)
    return out


def _gates(db: Database, rid: str, gate: str) -> list[tuple[int, str]]:
    return [(t.iteration, t.outcome) for t in _tr(db, rid) if t.node == gate and t.kind in oracle.ACCEPTED]


def _watch(eng: Engine, rid: str, repeats: list[dict], crash: tuple[str, int] | None = None) -> None:
    """Record the run state each repeat commits (the next iteration's start); optionally die before a gate commits."""
    orig = eng._commit

    def commit(run, **kw):
        trs_ = kw.get("transitions") or []
        if crash and run.id == rid and any(t.get("node") == crash[0] and t.get("iteration") == crash[1]
                                           and t.get("kind") in oracle.ACCEPTED for t in trs_):
            raise SimulatedCrash(f"the worker dies before {crash[0]} of iteration {crash[1]} commits")
        out = orig(run, **kw)
        if run.id == rid and any(t.get("kind") == "repeat" for t in trs_):
            repeats.append(_anon(json.loads(_run(eng.db, rid).state_json), rid))
        return out

    eng._commit = commit  # type: ignore[method-assign]


@pytest.mark.parametrize("gate, producer, field, iteration", [
    ("source_gate", "source_review", "stagedAssessments", 1),
    ("source_gate", "source_review", "stagedAssessments", 2),
    ("review_gate", "final_review", "stagedReview", 1),
    ("review_gate", "final_review", "stagedReview", 2),
], ids=["source-handoff-1", "source-handoff-2", "review-handoff-1", "review-handoff-2"])
async def test_e19_a_restart_at_a_staged_wiki_handoff_consumes_it_once_and_keeps_the_carry(db, gate, producer, field,
                                                                                         iteration):
    # the uninterrupted run, for comparison
    ref_eng, ref_repeats = Engine(db), []
    ref = fx4.start_fixture(ref_eng, "wiki4")
    _watch(ref_eng, ref, ref_repeats)
    assert await autopilot_drive(ref_eng, ref) == "completed"
    assert len(ref_repeats) == 1 and [i for i, _ in _gates(db, ref, gate)] == [1, 2]

    eng, repeats = Engine(db), []
    rid = fx4.start_fixture(eng, "wiki4")
    _watch(eng, rid, repeats, crash=(gate, iteration))
    with pytest.raises(SimulatedCrash):
        await autopilot_drive(eng, rid)
    # the producer's handoff is persisted, bound to its operation of this iteration, and not yet consumed
    stale = eng.load(rid)
    r = _run(db, rid)
    st = json.loads(r.state_json)
    assert (r.status, r.loop_node, r.node, r.iteration) == ("running", "review_loop", gate, iteration)
    assert st[field]["op"] == f"{rid}:review_loop:{iteration}:{producer}" and st[field]["node"] == producer
    assert _roles(db, rid)[f"wiki.{producer}"] == list(range(1, iteration + 1))
    assert [i for i, _ in _gates(db, rid, gate)] == list(range(1, iteration))

    # the restart: a new executor on the same database drives the run from its persisted checkpoint (with the fixture
    # world's scripted source changes, which `recover()` alone would drive past)
    eng2 = _restart(db)
    _watch(eng2, rid, repeats)
    assert await autopilot_drive(eng2, rid) == "completed"
    assert _run(db, rid).exit_reason == "approved"
    # consumed once: one gate commit per iteration with the uninterrupted outcome, and no producer ran again
    assert _gates(db, rid, gate) == _gates(db, ref, gate)
    assert _roles(db, rid) == _roles(db, ref) == {role: [1, 2] for role in ROLES}
    with db.read() as s:
        ops = [o.op_id for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid))]
    assert ops.count(f"{rid}:review_loop:{iteration}:{gate}") == 1
    # the repeat into iteration 2 kept exactly the authorized carry and discarded the iteration-local handoffs
    assert len(repeats) == 1
    assert {k: repeats[0].get(k) for k in WIKI_CARRY} == {k: ref_repeats[0].get(k) for k in WIKI_CARRY}
    assert [repeats[0].get(k) for k in STAGED] == [ref_repeats[0].get(k) for k in STAGED] == [None, None, None]
    assert set(repeats[0]) == set(ref_repeats[0])
    div = oracle.first_divergence(oracle.load("wiki4"), oracle.rows(db, rid))
    assert div is None, oracle.describe(div)
    final, ref_final = (_anon(json.loads(_run(db, x).state_json), x) for x in (rid, ref))
    assert {k: final.get(k) for k in WIKI_CARRY} == {k: ref_final.get(k) for k in WIKI_CARRY}
    assert _anon(json.loads(_run(db, rid).output_json)["answer"], rid) == _anon(
        json.loads(_run(db, ref).output_json)["answer"], ref)
    # a stale worker holding the pre-crash view cannot consume the handoff a second time
    with pytest.raises(Conflict):
        eng2._commit(stale, values={"node": "write"}, transitions=[])
    assert _gates(db, rid, gate) == _gates(db, ref, gate)


# =========================================================================== E20 both reference graphs and CFG-02
async def test_e20_both_reference_graphs_and_cfg02_run_on_one_scheduler_and_deliver_their_results(running_app):
    from backend.app.workflows.routes import engine

    h = await running_app()
    api = h.api
    eng = engine(h.ctx)
    eng.releases["test@1"] = counting_registry()
    for tid in ("wiki-evidence-review", "kernel-performance-optimization"):
        assert (await api.post(f"{W}/templates/{tid}")).status_code == 201
    assert (await api.put(f"{W}/cfg02-count", json={"definition": counting_graph("a"), "baseRevision": 0})).status_code == 200

    async def go(wf_id: str, body: dict) -> dict:
        r = await api.post(f"{W}/{wf_id}/runs?wait=true", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    wiki, perf, count = await asyncio.gather(go("wiki-evidence-review", {"fixture": "wiki4"}),
                                             go("kernel-performance-optimization", {"fixture": "perf4"}),
                                             go("cfg02-count", {"inputs": {"start": 0, "limit": 6}}))
    assert engine(h.ctx) is eng
    db = h.ctx.db
    # the Wiki graph: its trace and the sealed, rendered answer
    assert (wiki["status"], wiki["exitReason"], wiki["release"]) == ("completed", "approved", "reference@4")
    div = oracle.first_divergence(oracle.load("wiki4"), oracle.rows(db, wiki["id"]))
    assert div is None, oracle.describe(div)
    wd = (await api.get(f"{W}/runs/{wiki['id']}")).json()
    ans = wd["output"]["answer"]
    assert {c["claimId"]: [x["evidence"] for x in c["citations"]] for c in ans["claims"]} == {"C7": ["E12@2"],
                                                                                             "C9": ["E14@1"]}
    assert wd["seal"]["output"] == ans and wd["output"]["sealedAt"] == wd["seal"]["at"]
    # the performance graph: its trace and its final baseline
    assert (perf["status"], perf["exitReason"], perf["release"]) == ("completed", "target_met", "reference@4")
    div = oracle.first_divergence(oracle.load("perf4"), oracle.rows(db, perf["id"]))
    assert div is None, oracle.describe(div)
    pd = (await api.get(f"{W}/runs/{perf['id']}")).json()
    assert pd["output"]["baselineSequence"] == ["b0", "m1", "m2"]
    assert pd["output"]["lastVerifiedBaseline"]["commit"] == "m2"
    assert pd["output"]["lastVerifiedBaseline"]["values"]["T"] == "69"
    # the author-created CFG-02 graph
    assert (count["status"], count["exitReason"], count["release"]) == ("completed", "complete", "test@1")
    cd = (await api.get(f"{W}/runs/{count['id']}")).json()
    assert (cd["output"]["count"], cd["output"]["status"]) == (6, "completed")
    assert [t["node"] for t in cd["transitions"] if t["kind"] == "node"] == ["a", "b", "a", "b"]
    # each graph delivered its result once, through its own result handler
    for d, handler in ((wd, "wiki.result"), (pd, "perf.result"), (cd, "test.result")):
        ends = [t for t in d["transitions"] if t["kind"] == "end"]
        assert len(ends) == 1 and ends[0]["handler"] == handler, (d["workflow"], ends)
        assert ends[0]["outcome"] == d["status"] or ends[0]["outcome"] == d["exitReason"]
    with db.read() as s:
        assert {r.release for r in s.scalars(select(WfRun))} == {"reference@4", "test@1"}
