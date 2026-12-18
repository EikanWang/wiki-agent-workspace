"""Team workflow stages of a task force: catalog validation and the structured plans `force_flow` derives."""
import copy

import pytest

from backend.app.errors import ApiError
from backend.app.studio import force_catalog as fc, force_flow as ff
from test_force_catalog import basic, force, pool, save, st  # noqa: F401 (st is a fixture)


def team(mode="workflow", stages=None, **extra):
    """A normalized force (as `force_catalog._force` passes it) with raw orchestration and stages."""
    f = {"id": "f", "maxTasks": 10, "maxAttempts": 3,
         "pools": [{"id": "dev", "max": 2}, {"id": "qa", "max": 1},
                   {"id": "ops", "max": 1, "targets": [{"id": "a"}, {"id": "b"}]},
                   {"id": "one", "max": 1, "targets": [{"id": "only"}]}], **extra}
    f["orchestration"] = mode
    f["stages"] = stages if stages is not None else [stage("build"), stage("check", "qa", ["build"])]
    return f


def stage(sid, pool_id="dev", deps=(), **extra):
    return {"id": sid, "title": sid.title(), "pool": pool_id, "dependsOn": list(deps), "criteria": "Done", **extra}


def valid(mode="workflow", stages=None, **extra):
    f = team(mode, stages, **extra)
    ff.validate(f, "forces.0")
    return f


def code_of(fn, *args):
    with pytest.raises(ApiError) as e:
        fn(*args)
    assert e.value.status == 400
    return e.value.code, e.value.location


def chain(*ids, **gate):
    out = [stage(ids[0])]
    for prev, sid in zip(ids, ids[1:]):
        out.append(stage(sid, deps=[prev]))
    out[-1].update(gate)
    return out


# ====================================================================== stages
def test_manager_mode_keeps_legacy_shape():
    f = team("manager", [{"bogus": 1}])
    ff.validate(f, "forces.0")
    assert "orchestration" not in f and "stages" not in f and not ff.structured(f)
    absent = team()
    del absent["orchestration"]
    ff.validate(absent, "forces.0")
    assert "orchestration" not in absent and "stages" not in absent
    f = {"id": "f", "maxTasks": 1, "maxAttempts": 1, "pools": []}
    ff.validate(f, "forces.0")
    assert f == {"id": "f", "maxTasks": 1, "maxAttempts": 1, "pools": []}
    assert ff.plan(f, [{"id": "x"}]) == [{"id": "x"}]


def test_stage_normalization():
    f = valid("workflow", [stage("build", title="  Build  ", criteria=" ok ", input=" spec ", output="  ",
                                 evidence="Log", approval=False, worker="dev:2"),
                           stage("ship", "one", ["build", "build"], approval=True, retries=2, criteria=None)])
    assert f["orchestration"] == "workflow" and ff.structured(f)
    build, ship = f["stages"]
    assert build == {"id": "build", "title": "Build", "pool": "dev", "dependsOn": [], "criteria": "ok",
                     "worker": "dev:2", "input": "spec", "evidence": "Log", "retries": 0}
    assert ship == {"id": "ship", "title": "Ship", "pool": "one", "dependsOn": ["build"], "criteria": "",
                    "target": "only", "approval": True, "retries": 2}
    again = copy.deepcopy(f)
    ff.validate(again, "forces.0")
    assert again == f


@pytest.mark.parametrize("change, code, where", [
    (lambda f: f.update(orchestration="free"), "invalid_orchestration", "forces.0.orchestration"),
    # an explicit null is malformed, never taken for the manager default (which would discard the stages)
    (lambda f: f.update(orchestration=None), "invalid_orchestration", "forces.0.orchestration"),
    (lambda f: f.update(orchestration=""), "invalid_orchestration", "forces.0.orchestration"),
    (lambda f: f.update(orchestration=["workflow"]), "invalid_orchestration", "forces.0.orchestration"),
    (lambda f: f.update(orchestration={"mode": "workflow"}), "invalid_orchestration", "forces.0.orchestration"),
    (lambda f: f.update(stages=[]), "invalid_stages", "forces.0.stages"),
    (lambda f: f.update(stages=None), "invalid_stages", "forces.0.stages"),
    (lambda f: f.update(maxTasks=1), "invalid_stages", "forces.0.stages"),
    (lambda f: f["stages"].append(stage("build")), "duplicate_id", "forces.0.stages"),
    (lambda f: f["stages"][0].update(id="../x"), "invalid_id", "forces.0.stages.0.id"),
    (lambda f: f["stages"][0].update(extra=1), "bad_request", "forces.0.stages.0"),
    (lambda f: f["stages"][0].update(stage="build"), "bad_request", "forces.0.stages.0"),
    (lambda f: f["stages"][0].update(title=" "), "bad_request", "forces.0.stages.0.title"),
    (lambda f: f["stages"][0].update(criteria="x" * 4001), "bad_request", "forces.0.stages.0.criteria"),
    (lambda f: f["stages"][0].update(output="x" * 1001), "bad_request", "forces.0.stages.0.output"),
    (lambda f: f["stages"][0].update(evidence=3), "bad_request", "forces.0.stages.0.evidence"),
    (lambda f: f["stages"][0].update(pool="nobody"), "unknown_pool", "forces.0.stages.0.pool"),
    (lambda f: f["stages"][0].update(worker="qa:1"), "invalid_worker", "forces.0.stages.0.worker"),
    (lambda f: f["stages"][0].update(worker="dev:3"), "invalid_worker", "forces.0.stages.0.worker"),
    (lambda f: f["stages"][0].update(worker="dev:01"), "invalid_worker", "forces.0.stages.0.worker"),
    (lambda f: f["stages"][0].update(target="a"), "invalid_target", "forces.0.stages.0.target"),
    (lambda f: f["stages"][0].update(pool="ops", target="/srv/repo"), "invalid_target", "forces.0.stages.0.target"),
    (lambda f: f["stages"][0].update(pool="ops"), "invalid_target", "forces.0.stages.0.target"),
    (lambda f: f["stages"][0].update(approval="yes"), "bad_request", "forces.0.stages.0.approval"),
    (lambda f: f["stages"][0].update(retries=3), "invalid_retries", "forces.0.stages.0.retries"),
    (lambda f: f["stages"][0].update(retries=True), "invalid_retries", "forces.0.stages.0.retries"),
    (lambda f: f["stages"][0].update(retries=-1), "invalid_retries", "forces.0.stages.0.retries"),
    (lambda f: f["stages"][0].update(dependsOn="check"), "bad_request", "forces.0.stages.0.dependsOn"),
    (lambda f: f["stages"][0].update(dependsOn=["build"]), "cycle", "forces.0.stages.0.dependsOn"),
    (lambda f: f["stages"][0].update(dependsOn=["ghost"]), "unknown_stage", "forces.0.stages.0.dependsOn"),
    (lambda f: f["stages"][0].update(dependsOn=["check"]), "cycle", "forces.0.stages"),
    (lambda f: f["stages"][0].update(rework="check"), "rework_not_ancestor", "forces.0.stages.0.rework"),
    (lambda f: f["stages"][1].update(rework="check"), "rework_not_ancestor", "forces.0.stages.1.rework"),
    (lambda f: f["stages"][1].update(rework="ghost"), "rework_not_ancestor", "forces.0.stages.1.rework"),
])
def test_invalid_stages_are_refused(change, code, where):
    f = team()
    change(f)
    assert code_of(ff.validate, f, "forces.0") == (code, where)


def test_targets_by_mode():
    # a pool with several targets: required in workflow mode, the manager's choice in hybrid mode
    assert "target" not in valid("hybrid", [stage("x", "ops")])["stages"][0]
    assert valid("workflow", [stage("x", "ops", target="b")])["stages"][0]["target"] == "b"
    assert valid("hybrid", [stage("x", "one")])["stages"][0]["target"] == "only"


def test_retries_bounded_by_attempts():
    assert valid(stages=[stage("x", retries=4)], maxAttempts=5)["stages"][0]["retries"] == 4
    assert code_of(ff.validate, team(stages=[stage("x", retries=1)], maxAttempts=1), "f")[0] == "invalid_retries"


def test_stage_limit_is_32():
    many = [stage(f"s{i}") for i in range(33)]
    assert code_of(ff.validate, team(stages=many, maxTasks=128), "f")[0] == "invalid_stages"
    assert len(valid(stages=many[:32], maxTasks=128)["stages"]) == 32


# ====================================================================== rework segments
def test_rework_on_linear_segment_with_extra_dependencies():
    # side feeds the segment from outside, the gate has a shortcut to the rework stage, and the gate fans out
    stages = [stage("side"), stage("a"), stage("b", deps=["a", "side"]), stage("c", deps=["b", "a"]),
              stage("gate", "qa", ["c", "a", "side"], rework="a"), stage("after1", deps=["gate"]),
              stage("after2", deps=["gate", "side"])]
    f = valid(stages=stages)
    assert ff.segment(f["stages"], "gate") == ["a", "b", "c", "gate"]
    assert ff.segment(f["stages"], "b") == []


@pytest.mark.parametrize("stages", [
    # parallel stages between the rework stage and the gate
    [stage("a"), stage("b", deps=["a"]), stage("c", deps=["a"]), stage("g", deps=["b", "c"], rework="a")],
    # the rework stage feeds a branch outside the segment that may already run
    [stage("a"), stage("b", deps=["a"]), stage("g", deps=["b"], rework="a"), stage("x", deps=["a"])],
    # an intermediate stage feeds a branch outside the segment
    [stage("a"), stage("b", deps=["a"]), stage("g", deps=["b"], rework="a"), stage("x", deps=["b"])],
    # a stage after the gate depending on an intermediate besides the gate is still exposed early
    [stage("a"), stage("b", deps=["a"]), stage("g", deps=["b"], rework="a"), stage("x", deps=["g", "b"])],
])
def test_unsafe_rework_is_refused(stages):
    gate = next(i for i, s in enumerate(stages) if s.get("rework"))
    assert code_of(ff.validate, team(stages=stages), "f") == ("rework_unsafe", f"f.stages.{gate}.rework")


def test_overlapping_rework_segments():
    f = valid(stages=[*chain("a", "b", "c"), stage("d", deps=["c"], rework="b")])
    f["stages"][2]["rework"] = "a"
    ff.validate(f, "f")
    assert ff.segment(f["stages"], "c") == ["a", "b", "c"] and ff.segment(f["stages"], "d") == ["b", "c", "d"]


# ====================================================================== workflow plans
def test_workflow_plan_materializes_one_task_per_stage():
    f = valid(stages=[stage("build", worker="dev:1"), stage("ship", "one", ["build"]),
                      stage("check", "ops", ["build"], target="a")])
    got = ff.plan(f)
    assert got == [
        {"id": "build", "title": "Build", "pool": "dev", "dependsOn": [], "criteria": "Done", "stage": "build",
         "worker": "dev:1"},
        {"id": "ship", "title": "Ship", "pool": "one", "dependsOn": ["build"], "criteria": "Done", "stage": "ship",
         "target": "only"},
        {"id": "check", "title": "Check", "pool": "ops", "dependsOn": ["build"], "criteria": "Done",
         "stage": "check", "target": "a"}]
    assert ff.plan(f, []) == got and ff.plan(f, got) == got
    # an equivalent plan in another order or without defaults is the same plan
    loose = [{"id": "check", "title": " Check ", "dependsOn": ["build"], "criteria": "Done"},
             {"id": "ship", "title": "Ship", "pool": "one", "dependsOn": ["build"], "criteria": "Done"},
             {"id": "build", "title": "Build", "criteria": "Done", "stage": "build"}]
    assert ff.plan(f, loose) == got
    nulls = [dict(t, target=None, worker=None, stage=None, pool=None, criteria=None, dependsOn=None)
             for t in [dict(got[0], criteria="")]]
    assert ff.plan(valid(stages=[stage("build", criteria="")]), nulls)[0]["id"] == "build"
    got[0]["dependsOn"].append("x")
    assert ff.plan(f)[0]["dependsOn"] == []


def test_workflow_plan_accepts_worker_of_longest_pool_id():
    long = "p" * 64
    f = team(stages=[stage("build", long, worker=f"{long}:1")])
    f["pools"].append({"id": long, "max": 1})
    ff.validate(f, "f")
    got = ff.plan(f)
    assert got[0]["worker"] == f"{long}:1" and ff.plan(f, got) == got
    with pytest.raises(ApiError) as e:
        ff.plan(f, [dict(got[0], worker=f"{long}:01")])
    assert e.value.code == "plan_override"


@pytest.mark.parametrize("change", [
    lambda p: p.pop(),
    lambda p: p.append(dict(p[0], id="extra")),
    lambda p: p.append(copy.deepcopy(p[0])),
    lambda p: p[0].update(title="Something else"),
    lambda p: p[0].update(criteria=""),
    lambda p: p[1].update(dependsOn=[]),
    lambda p: p[0].update(dependsOn=["check"]),
    lambda p: p[0].update(worker="dev:2"),
    lambda p: p[0].update(pool="qa"),
    lambda p: p[0].update(stage="check"),
    lambda p: p[0].update(note="x"),
    lambda p: p[1].update(target="/srv/repo"),
    lambda p: p.__setitem__(0, "build"),
    # malformed values are refused, never taken for an absent one or crashing the comparison
    lambda p: p[1].update(dependsOn=[["build"]]),
    lambda p: p[1].update(dependsOn=[{"id": "build"}]),
    lambda p: p[1].update(dependsOn=["build", 1]),
    lambda p: p[1].update(dependsOn="build"),
    lambda p: p[0].update(dependsOn=0),
    lambda p: p[0].update(dependsOn=False),
    lambda p: p[0].update(stage=0),
    lambda p: p[0].update(stage=[]),
    lambda p: p[0].update(pool=False),
    lambda p: p[0].update(worker=0),
    lambda p: p[0].update(target={}),
    lambda p: p[0].update(criteria=0),
    lambda p: p[0].update(criteria=["Done"]),
    lambda p: p[0].update(title=["Build"]),
    lambda p: p[0].update(id=["build"]),
    # falsy values are given values, not absent ones
    lambda p: p[0].update(stage=""),
    lambda p: p[0].update(pool=""),
    lambda p: p[0].update(pool=0),
    lambda p: p[0].update(worker=""),
    lambda p: p[0].update(worker=False),
    lambda p: p[1].update(target=""),
    lambda p: p[1].update(target=0),
    lambda p: p[0].update(title=None),
    lambda p: p[0].update(title=""),
    lambda p: p[0].update(title=0),
    lambda p: p[0].update(dependsOn={}),
    lambda p: p[1].update(dependsOn=["build", ""]),
    # oversized values are refused even when they trim to the stage's
    lambda p: p[0].update(title="Build" + " " * 4000),
    lambda p: p[0].update(criteria="Done" + " " * 4000),
    lambda p: p[1].update(dependsOn=["build"] * 50),
])
def test_workflow_plan_cannot_be_overridden(change):
    f = valid()
    p = ff.plan(f)
    change(p)
    with pytest.raises(ApiError) as e:
        ff.plan(f, p)
    assert e.value.status == 400 and e.value.code in ("plan_override", "bad_request")


# ====================================================================== hybrid plans
def hybrid(**extra):
    return valid("hybrid", [stage("design"), stage("build", deps=["design"], worker="dev:2"),
                            stage("ops", "ops", ["design"]), stage("check", "qa", ["build", "ops"])], **extra)


def spec(tid, st_id, **extra):
    return {"id": tid, "title": tid.title(), "stage": st_id, **extra}


def test_hybrid_plan_injects_stage_dependencies():
    f = hybrid()
    specs = [spec("d1", "design"), spec("d2", "design", dependsOn=["d1"], criteria="Own"),
             spec("b1", "build", pool="dev"), spec("b2", "build", dependsOn=["b1", "d1"]),
             spec("o1", "ops", target="b"), spec("c1", "check", dependsOn=["d2"])]
    got = ff.plan(f, specs)
    deps = {t["id"]: t["dependsOn"] for t in got}
    assert deps == {"d1": [], "d2": ["d1"], "b1": ["d1", "d2"], "b2": ["b1", "d1", "d2"], "o1": ["d1", "d2"],
                    "c1": ["d2", "b1", "b2", "o1"]}
    assert all(t["stage"] == s["stage"] for t, s in zip(got, specs))
    assert [t["pool"] for t in got] == ["dev", "dev", "dev", "dev", "ops", "qa"]
    assert got[1]["criteria"] == "Own" and got[0]["criteria"] == "Done"
    assert got[2]["worker"] == got[3]["worker"] == "dev:2" and got[4]["target"] == "b"
    assert ff.plan(f, got) == got
    assert specs[2] == spec("b1", "build", pool="dev")


@pytest.mark.parametrize("change, code", [
    (lambda p: p.clear(), "plan_required"),
    (lambda p: p.pop(), "stage_unplanned"),
    (lambda p: p[0].pop("stage"), "unknown_stage"),
    (lambda p: p[0].update(stage="ghost"), "unknown_stage"),
    (lambda p: p[0].update(pool="qa"), "stage_pool"),
    (lambda p: p[1].update(worker="dev:1"), "stage_worker"),
    (lambda p: p[0].update(worker="qa:1"), "invalid_worker"),
    (lambda p: p[2].update(target="c"), "invalid_target"),
    (lambda p: p[2].update(target="/srv/repo"), "invalid_target"),
    (lambda p: p[2].pop("target"), "invalid_target"),
    (lambda p: p[0].update(target="a"), "invalid_target"),
    (lambda p: p[0].update(dependsOn=["b1"]), "stage_order"),
    (lambda p: p[1].update(dependsOn=["o1"]), "stage_order"),
    (lambda p: p[0].update(dependsOn=["nope"]), "unknown_task"),
    (lambda p: p[0].update(dependsOn=["d1"]), "cycle"),
    (lambda p: p.append(spec("d2", "design", dependsOn=["d3"])) or p.append(spec("d3", "design", dependsOn=["d2"])),
     "cycle"),
    (lambda p: p.append(spec("d1", "design")), "duplicate_task"),
    (lambda p: p[0].update(id="a b"), "invalid_id"),
    (lambda p: p[0].update(note="x"), "bad_request"),
    (lambda p: p[0].update(title=""), "bad_request"),
    (lambda p: p[0].update(stage=["design"]), "unknown_stage"),
    (lambda p: p[0].update(stage={"id": "design"}), "unknown_stage"),
    (lambda p: p[0].update(stage=0), "unknown_stage"),
    (lambda p: p[0].update(pool=0), "stage_pool"),
    (lambda p: p[0].update(pool=["dev"]), "stage_pool"),
    (lambda p: p[0].update(worker=0), "invalid_worker"),
    (lambda p: p[0].update(worker=["dev:1"]), "invalid_worker"),
    (lambda p: p[2].update(target=["a"]), "invalid_target"),
    (lambda p: p[2].update(target=0), "invalid_target"),
    (lambda p: p[0].update(dependsOn=[["x"]]), "bad_request"),
    (lambda p: p[0].update(dependsOn=0), "bad_request"),
    (lambda p: p[0].update(criteria=0), "bad_request"),
    (lambda p: p[0].update(id=["d1"]), "invalid_id"),
    (lambda p: p[0].update(id=0), "invalid_id"),
    (lambda p: p.extend(spec(f"x{i}", "design") for i in range(7)), "too_many_tasks"),
])
def test_hybrid_plan_is_strict(change, code):
    f = hybrid()
    p = [spec("d1", "design"), spec("b1", "build"), spec("o1", "ops", target="a"), spec("c1", "check")]
    assert len(ff.plan(f, copy.deepcopy(p))) == 4
    change(p)
    with pytest.raises(ApiError) as e:
        ff.plan(f, p)
    assert (e.value.status, e.value.code) == (400, code), e.value.message


def test_hybrid_rework_segment_has_one_task_per_stage():
    f = valid("hybrid", [stage("pre"), *chain("a", "b"), stage("g", "qa", ["b", "pre"], rework="a"),
                         stage("post", deps=["g"])])
    base = [spec("p1", "pre"), spec("p2", "pre"), spec("a1", "a"), spec("b1", "b", dependsOn=["a1"]),
            spec("g1", "g", dependsOn=["a1"]), spec("x1", "post"), spec("x2", "post", dependsOn=["a1"])]
    got = ff.plan(f, base)
    assert {t["id"]: t["dependsOn"] for t in got}["g1"] == ["a1", "b1", "p1", "p2"]
    for extra in (spec("a2", "a"), spec("b2", "b"), spec("g2", "g")):
        with pytest.raises(ApiError) as e:
            ff.plan(f, [*base, extra])
        assert e.value.code == "rework_segment"


# ====================================================================== the catalog
def test_catalog_saves_and_versions_stages(st):  # noqa: F811
    stages = [{"id": "build", "title": " Build ", "pool": "devs", "dependsOn": [], "criteria": "Works",
               "output": "Patch"},
              {"id": "check", "title": "Check", "pool": "devs", "dependsOn": ["build"], "criteria": "",
               "evidence": "Test log", "approval": True, "retries": 1, "rework": "build"}]
    got = save(st, basic(st), [force(orchestration="workflow", stages=stages), force("f2", orchestration="manager",
                                                                                     stages=stages)])
    flow, legacy = got["forces"]
    assert flow["orchestration"] == "workflow" and flow["stages"][0]["title"] == "Build"
    assert flow["stages"][1] == {**stages[1], "approval": True, "retries": 1}
    assert "orchestration" not in legacy and "stages" not in legacy
    assert legacy == {**force("f2"), "version": 1}
    same = save(st, got["templates"], got["forces"])
    assert [f["version"] for f in same["forces"]] == [1, 1]
    changed = copy.deepcopy(same["forces"])
    changed[0]["orchestration"] = "hybrid"
    assert [f["version"] for f in save(st, same["templates"], changed)["forces"]] == [2, 1]


def test_catalog_refuses_null_orchestration(st):  # noqa: F811
    stages = [{"id": "x", "title": "X", "pool": "devs", "dependsOn": [], "criteria": ""}]
    with pytest.raises(ApiError) as e:
        save(st, basic(st), [force(orchestration=None, stages=stages)])
    assert (e.value.code, e.value.location) == ("invalid_orchestration", "forces.0.orchestration")
    assert st.r(fc.catalog, st.actor, st.project)["generation"] == 0


def test_catalog_refuses_invalid_stages(st):  # noqa: F811
    bad = [{"id": "x", "title": "X", "pool": "ghost", "dependsOn": [], "criteria": ""}]
    with pytest.raises(ApiError) as e:
        save(st, basic(st), [force(orchestration="workflow", stages=bad)])
    assert (e.value.code, e.value.location) == ("unknown_pool", "forces.0.stages.0.pool")
    pools = [pool("devs", "dev", targets=[{"id": "a", "repo": "/srv/a"}, {"id": "b", "repo": "/srv/b"}])]
    with pytest.raises(ApiError) as e:
        save(st, basic(st), [force(pools=pools, orchestration="workflow",
                                   stages=[dict(bad[0], pool="devs", target="/srv/a")])])
    assert e.value.code == "invalid_target"
    assert st.r(fc.catalog, st.actor, st.project)["generation"] == 0
