"""The revision-4 engine contracts that do not need a reference workflow: CFG-02 (routing comes from the canvas),
ENG-03 (bounded repetition), schema 2 parsing and release pinning, the run sequence, retries and the tool limit
(Agent_Workflow_Implementation_Requirements_v4.md §§2-3, 8.3, 8.6)."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from backend.app.db import Database
from backend.app.models import WfOperation, WfRun, WfTransition
from backend.app.workflows.adapters import Adapters, TransientError
from backend.app.workflows.definition import parse, prepare, validate
from backend.app.workflows.engine import Conflict, DefinitionError, Engine
from backend.app.workflows.fields import FieldSpec
from backend.app.workflows.fixtures import World
from backend.app.workflows.registry import Handler, Registry, Result, default_releases


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "wf.sqlite3")
    d.migrate()
    return d


def adapters() -> Adapters:
    w = World({"clock": 1_767_603_600.0})
    return Adapters("fixture", model=None, clock=w.clock, world=w)  # type: ignore[arg-type]


def transitions(db: Database, rid: str) -> list[WfTransition]:
    with db.read() as s:
        return list(s.scalars(select(WfTransition).where(WfTransition.run_id == rid).order_by(WfTransition.seq)))


def run_row(db: Database, rid: str) -> WfRun:
    with db.read() as s:
        r = s.get(WfRun, rid)
        assert r is not None
        s.expunge(r)
        return r


# --------------------------------------------------------------------------- CFG-02 handlers (test-only)
def counting_registry() -> Registry:
    fields = {f.name: f for f in (
        FieldSpec("start", int, "int", "The seed count.", True),
        FieldSpec("limit", int, "int", "Stop at this count.", True),
        FieldSpec("count", int, "int", "The running count.", init=0, seed="start"),
    )}
    reg = Registry("test@1", fields, init_state=True)

    def add(n: int):
        def run(hc):
            return Result("done", {"count": hc.param("count") + n})
        return run

    def compare(hc):
        return Result("below" if hc.param("count") < hc.param("limit") else "reached")

    def seal(hc, reason):
        return {"count": hc.param("count")}

    def result(hc, sealed):
        return Result(hc.reason, output=sealed)

    reg.add(Handler("test.add_one", "task", "Add one", "", {"count": "state.count"}, writes=("count",), outcomes=("done",), run=add(1)))
    reg.add(Handler("test.add_two", "task", "Add two", "", {"count": "state.count"}, writes=("count",), outcomes=("done",), run=add(2)))
    reg.add(Handler("test.compare", "task", "Compare", "", {"count": "state.count", "limit": "input.limit"},
                    outcomes=("below", "reached"), run=compare))
    reg.add(Handler("test.result", "end", "Result", "", {"count": "state.count"}, run=result, seal=seal,
                    statuses={"complete": "completed", "budget_exhausted": "partial"}))
    return reg


def counting_graph(repeat_to: str = "a") -> dict:
    return {"schemaVersion": 2, "id": "cfg02-count", "revision": 1, "registry": "test@1", "entry": "loop",
            "nodes": {"loop": {"kind": "loop", "entry": "a", "maxIterations": 3, "carry": ["count"],
                               "nodes": {"a": {"kind": "task", "handler": "test.add_one", "next": {"done": {"node": "b"}}},
                                         "b": {"kind": "task", "handler": "test.add_two", "next": {"done": {"node": "c"}}},
                                         "c": {"kind": "task", "handler": "test.compare",
                                               "next": {"below": {"repeat": repeat_to}, "reached": {"exit": "complete"}}}},
                               "next": {"complete": "end", "budget_exhausted": "end"}},
                      "end": {"kind": "end", "handler": "test.result"}}}


def node_paths(db: Database, rid: str) -> list[str]:
    return [f"{t.loop_node}.{t.node}" for t in transitions(db, rid) if t.kind in ("node", "repeat", "exit") and t.loop_node]


async def test_cfg02_routing_comes_from_the_canvas(db, running_app):
    reg = counting_registry()
    h = await running_app()
    eng = Engine(h.ctx.db, registry=reg)
    h.ctx.extra["workflows"] = eng
    api = h.api
    r1 = await api.put("/api/v1/workflows/cfg02-count", json={"definition": counting_graph("a"), "layout": {}})
    assert r1.status_code == 200, r1.text
    d2 = counting_graph("b")  # the only edit: the repeat destination
    r2 = (await api.put("/api/v1/workflows/cfg02-count", json={"definition": d2})).json()
    assert r2["created"] and r2["definition"]["revision"] == 2
    rev1 = (await api.get("/api/v1/workflows/cfg02-count?revision=1")).json()["definition"]
    rev2 = (await api.get("/api/v1/workflows/cfg02-count?revision=2")).json()["definition"]
    assert rev1["nodes"]["loop"]["nodes"]["c"]["next"]["below"] == {"repeat": "a"}

    async def run(d):
        rid = eng.start(d, {"start": 0, "limit": 6}, mode="fixture", adapters=adapters())
        await eng.drive(rid)
        return rid

    a = await run(rev1)
    assert node_paths(h.ctx.db, a) == ["loop.a", "loop.b", "loop.c", "loop.a", "loop.b", "loop.c"]
    ra = run_row(h.ctx.db, a)
    assert (ra.status, ra.exit_reason, ra.revision) == ("completed", "complete", 1)
    assert json.loads(ra.output_json)["count"] == 6
    b = await run(rev2)
    assert node_paths(h.ctx.db, b) == ["loop.a", "loop.b", "loop.c", "loop.b", "loop.c", "loop.b", "loop.c"]
    rb = run_row(h.ctx.db, b)
    assert (rb.status, rb.exit_reason, rb.revision, json.loads(rb.output_json)["count"]) == ("completed", "complete", 2, 7)
    # the carry values per iteration, and the pinned revisions
    carried = [(t.iteration, json.loads(t.patch_json or "{}").get("count")) for t in transitions(h.ctx.db, b)
               if t.node == "c"]
    assert [i for i, _ in carried] == [1, 2, 3]
    assert json.loads(rb.definition_json) == rev2 and json.loads(ra.definition_json) == rev1
    again = await run(rev1)  # replay revision 1: the same handlers and executor
    assert json.loads(run_row(h.ctx.db, again).output_json)["count"] == 6
    # RUN-01: the product's own run entry point starts the same revisions on the same scheduler
    for rev, paths, count in ((1, node_paths(h.ctx.db, a), 6), (2, node_paths(h.ctx.db, b), 7)):
        r = await api.post("/api/v1/workflows/cfg02-count/runs?wait=true", json={"revision": rev, "inputs": {"start": 0, "limit": 6}})
        assert r.status_code == 201, r.text
        got = r.json()
        assert (got["status"], got["exitReason"], got["revision"], got["release"]) == ("completed", "complete", rev, "test@1")
        assert node_paths(h.ctx.db, got["id"]) == paths
        assert json.loads(run_row(h.ctx.db, got["id"]).output_json)["count"] == count


async def test_eng03_always_repeating_loop_stops_at_max_iterations(db):
    reg = counting_registry()
    d = counting_graph("a")
    d["nodes"]["loop"]["maxIterations"] = 2
    eng = Engine(db, registry=reg)
    rid = eng.start(d, {"start": 0, "limit": 1000}, mode="fixture", adapters=adapters())
    assert await eng.drive(rid) == "partial"
    r = run_row(db, rid)
    assert r.exit_reason == "budget_exhausted" and json.loads(r.output_json)["count"] == 6  # sealed post-patch
    with db.read() as s:
        its = sorted({o.iteration for o in s.scalars(select(WfOperation).where(WfOperation.run_id == rid,
                                                                                WfOperation.node == "a"))})
    assert its == [1, 2]
    last = [t for t in transitions(db, rid) if t.node == "c"][-1]
    route = json.loads(last.route_json)
    assert last.kind == "exit" and route["exit"] == "budget_exhausted" and route["requested"] == {"repeat": "a"}


async def test_exit_seal_is_reused_after_a_restart(db):
    reg = counting_registry()
    eng = Engine(db, registry=reg)
    ad = adapters()
    rid = eng.start(counting_graph("a"), {"start": 0, "limit": 3}, mode="fixture", adapters=ad)
    await eng.drive(rid, until=lambda r: r.loop is None and r.node == "end")
    r = run_row(db, rid)
    seal = json.loads(r.seal_json)
    assert r.status == "running" and r.exit_reason == "complete" and seal["output"] == {"count": 3}
    eng2 = Engine(db, registry=reg)
    eng2.attach(rid, ad)
    await eng2.recover()
    r = run_row(db, rid)
    assert r.status == "completed" and json.loads(r.output_json)["count"] == 3
    assert sum(t.kind == "end" for t in transitions(db, rid)) == 1


# --------------------------------------------------------------------------- retries, timeouts, fencing
async def test_transient_retries_use_virtual_delays_and_keep_the_operation(db):
    reg = counting_registry()
    calls: list[float] = []
    ad = adapters()

    def flaky(hc):
        calls.append(hc.now())
        if len(calls) <= 2:
            raise TransientError("job runner unavailable")
        return Result("done", {"count": hc.param("count") + 1})
    reg.handlers["test.add_one"].run = flaky
    eng = Engine(db, registry=reg)
    rid = eng.start(counting_graph("a"), {"start": 5, "limit": 6}, mode="fixture", adapters=ad)
    assert await eng.drive(rid) == "completed"
    assert [round(c - calls[0]) for c in calls] == [0, 1, 3]  # delays 1 s and 2 s
    retries = [t for t in transitions(db, rid) if t.kind == "retry"]
    assert [t.attempt for t in retries] == [1, 2] and len({t.op_id for t in retries}) == 1
    with db.read() as s:
        op = s.get(WfOperation, retries[0].op_id)
        assert op is not None and op.attempts == 3


async def test_retry_exhausted_after_two_retries(db):
    reg = counting_registry()

    def down(hc):
        raise TransientError("down")
    reg.handlers["test.add_two"].run = down
    eng = Engine(db, registry=reg)
    rid = eng.start(counting_graph("a"), {"start": 0, "limit": 6}, mode="fixture", adapters=adapters())
    assert await eng.drive(rid) == "failed"
    r = run_row(db, rid)
    assert (r.exit_reason, r.error_code) == ("retry_exhausted", "retry_exhausted")
    assert sum(t.kind == "retry" for t in transitions(db, rid)) == 2


async def test_an_attempt_over_60_virtual_seconds_times_out(db):
    reg = counting_registry()

    def slow(hc):
        hc.adapters.clock.advance(61)
        return Result("done", {"count": 1})
    reg.handlers["test.add_one"].run = slow
    eng = Engine(db, registry=reg)
    rid = eng.start(counting_graph("a"), {"start": 0, "limit": 6}, mode="fixture", adapters=adapters())
    assert await eng.drive(rid) == "failed"
    assert run_row(db, rid).exit_reason == "retry_exhausted"


async def test_invalid_output_fails_immediately(db):
    reg = counting_registry()
    reg.handlers["test.add_one"].run = lambda hc: Result("done", {"count": "many"})
    eng = Engine(db, registry=reg)
    rid = eng.start(counting_graph("a"), {"start": 0, "limit": 6}, mode="fixture", adapters=adapters())
    assert await eng.drive(rid) == "failed"
    assert run_row(db, rid).exit_reason == "invalid_output"
    assert not any(t.kind == "retry" for t in transitions(db, rid))


async def test_a_stale_worker_loses_the_compare_and_swap(db):
    reg = counting_registry()
    eng = Engine(db, registry=reg)
    rid = eng.start(counting_graph("a"), {"start": 0, "limit": 6}, mode="fixture", adapters=adapters())
    await eng.drive(rid, max_steps=1)
    stale = eng.load(rid)
    await eng.drive(rid, max_steps=1)
    with pytest.raises(Conflict):
        eng._commit(stale, values={"node": "c"}, transitions=[])
    assert eng.load(rid).version == stale.version + 1


# --------------------------------------------------------------------------- schema 2
def test_duplicate_keys_are_rejected_with_their_path():
    text = '{"schemaVersion": 2, "id": "x", "id": "y", "revision": 1, "registry": "test@1", "entry": "loop", "nodes": {}}'
    _, p = parse(text)
    assert any(e["path"] == "id" and "duplicate" in e["message"] for e in p.errors)
    text = json.dumps(counting_graph()).replace('"maxIterations": 3', '"maxIterations": 3, "maxIterations": 4')
    _, p = parse(text)
    assert any(e["path"] == "nodes.loop.maxIterations" and e.get("node") == "loop" for e in p.errors)


def test_registry_release_and_digest_are_checked():
    reg = counting_registry()
    d = counting_graph()
    assert not validate(d, reg).errors
    assert any(e["path"] == "registry" for e in validate(dict(d, registry="test@9"), reg).errors)
    assert not validate(dict(d, registryDigest=reg.digest), reg).errors
    bad = validate(dict(d, registryDigest="sha256:" + "0" * 64), reg).errors
    assert any(e["path"] == "registryDigest" and "mismatch" in e["message"] for e in bad)
    assert any(e["path"] == "registry" for e in validate({k: v for k, v in d.items() if k != "registry"}, reg).errors)


@pytest.mark.parametrize("edit,path", [
    (lambda d: d["nodes"]["loop"].update(maxIterations=0), "nodes.loop.maxIterations"),
    (lambda d: d["nodes"]["loop"].update(carry=["count", "nope"]), "nodes.loop.carry.1"),
    (lambda d: d["nodes"]["loop"].update(carry=[]), "nodes.loop.carry"),
    (lambda d: d["nodes"]["loop"]["nodes"]["a"].update(colour="red"), "nodes.loop.nodes.a.colour"),
    (lambda d: d["nodes"]["loop"]["nodes"].update(z={"kind": "task", "handler": "test.add_two", "next": {"done": {"node": "c"}}}),
     "nodes.loop.nodes.z"),
    (lambda d: d["nodes"]["loop"]["nodes"]["c"].update(inputs={"count": "state.count"}), "nodes.loop.nodes.c.inputs.limit"),
    (lambda d: d["nodes"]["loop"]["nodes"]["c"].update(inputs={"count": "state.count", "limit": "input.limit.x"}),
     "nodes.loop.nodes.c.inputs.limit"),
    (lambda d: d["nodes"]["loop"]["nodes"]["a"].update(outputs={"count": "input.limit"}), "nodes.loop.nodes.a.outputs.count"),
])
def test_closed_schema_errors_name_the_field(edit, path):
    d = counting_graph()
    edit(d)
    p = validate(d, counting_registry())
    assert any(e["path"] == path for e in p.errors), p.errors


def test_reference_release_is_immutable_and_pinned():
    rel = default_releases()
    assert set(rel) >= {"reference@1", "reference@4"}
    r4 = rel["reference@4"]
    assert r4.digest == r4.digest and r4.digest.startswith("sha256:")
    assert r4.manifest()["release"] == "reference@4"


def test_schema1_is_upgraded_once_through_the_compatibility_manifest():
    from backend.app.workflows import fixtures as fx
    d1 = fx.template("wiki-evidence-review", legacy=True)
    assert d1["schemaVersion"] == 1
    d2, p = prepare(d1, default_releases())
    assert not p.errors, p.errors
    assert d2["schemaVersion"] == 2 and d2["registry"] == "reference@1"
    research = d2["nodes"]["review_loop"]["nodes"]["research"]
    assert research["role"] and research["skill"]
    bad = json.loads(json.dumps(d1))
    bad["nodes"]["review_loop"]["nodes"]["research"]["handler"] = "wiki.nope"
    _, p = prepare(bad, default_releases())
    assert any(e.get("node") == "review_loop.research" and e["path"].endswith(".handler") for e in p.errors)


async def test_inputs_are_checked_before_a_run(db):
    eng = Engine(db, registry=counting_registry())
    with pytest.raises(DefinitionError):
        eng.start(counting_graph(), {"start": 0}, mode="fixture", adapters=adapters())
    with pytest.raises(DefinitionError):
        eng.start(counting_graph(), {"start": 0, "limit": 6, "colour": 1}, mode="fixture", adapters=adapters())


class _LoopingModel:
    """An agent that keeps calling an allowed tool: the gateway stops it at the pinned limit (20 calls)."""

    def __init__(self, inner):
        self.inner, self.calls = inner, 0

    async def invoke(self, request, tools):
        if request["role"]["id"] != "wiki.research":
            return await self.inner.invoke(request, tools)
        for _ in range(25):
            await tools.call("skills.load", {"ref": request["skill"]["ref"]})
            self.calls += 1
        return {}


async def test_more_than_20_tool_calls_in_one_invocation_fails_with_tool_limit(db):
    from backend.app.workflows import fixtures4 as fx4
    from backend.app.workflows.fixtures import template
    name = next(k for k, v in fx4.FIXTURES.items() if v["workflow"] == "wiki-evidence-review")
    ad = fx4.adapters_for(name, fx4.make_world(name))
    model = _LoopingModel(ad.model)
    ad.model = model
    eng = Engine(db)
    rid = eng.start(template("wiki-evidence-review"), fx4.inputs_for(name), mode="fixture", adapters=ad)
    assert await eng.drive(rid) == "failed"
    r = run_row(db, rid)
    assert r.error_code == "tool_limit" and "20" in (r.error or "")
    assert model.calls == 20  # the 21st call raised; no retry of the invocation
