"""The KernelBench B580 optimization pack (`catalog/kbench.json`) and its project builder (`scripts/kbench_studio.py`):
the project is built only through the authoring service, and runs end to end on fixture handoff replies. The gates
seal the design before code and the prediction before timing, fence replies that cite the wrong digest or kernel,
stamp the answering principal, keep the last accepted kernel as the best and apply the stop rules; a report on fixture
evidence is never live."""
import importlib.util
import json
from pathlib import Path

import pytest

from backend.app.studio import host as hostmod, service
from backend.app.studio.impls import IMPLS, load

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "kbench_studio.py"
CATALOG = json.loads((ROOT / "backend" / "app" / "studio" / "catalog" / "kbench.json").read_text())


def tool():
    spec = importlib.util.spec_from_file_location("kbench_studio", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kb = tool()


@pytest.fixture
def studio(tmp_path):
    path = tmp_path / "kbench.sqlite3"
    api = kb.Local(path)
    made = kb.build(api)
    yield api, made
    hostmod.forget(path)


def fixture():
    return json.loads(kb.FIXTURE.read_text())


def launch(api, made, case):
    return api.launch(made["workflow"], {"case": api.input("case", "KbCase", case)})


def report(api, rid):
    out = api.run(rid)["outputs"] or {}
    return out.get("outputs", out)["report"]


def open_wait(api, rid, node):
    ws = api.waits(rid)
    assert [w["node"] for w in ws] == [node], ws
    return ws[0]


def answer_until(api, rid, fx, node, rnd):
    """Answer from the fixture until the handoff `node` of iteration `rnd` is open; that wait."""
    names = {"Projection": "projection", "Build": "build", "Timing": "timing", "Rediagnose": "diagnosis"}
    while True:
        w = api.waits(rid)[0]
        if (w["node"], w["round"]) == (node, rnd):
            return w
        what = names[w["node"]]
        value = fx["projection"] if what == "projection" else {**fx["iterations"][w["round"] - 1][what],
                                                               **kb.cited(w["prompt"])}
        assert api.reply(rid, w, value) == "won"


# ====================================================================== the pack and the authored project
def test_the_pack_installs_and_the_project_is_authored_through_the_service(studio):
    api, made = studio
    installed = api.host.session.read(service.installed_packs)
    assert "kbench" in json.dumps(installed) and "kbench" in service.available_packs()
    assert set(CATALOG) == {"pack", "note", "types", "descriptors"}  # types and descriptors only: no graph
    assert set(made) == {"project", "live", "agents", "loop", "workflow"} and made["live"] is False
    loop = kb.loop_graph("rv_d", "rv_p")["nodes"]["Iterate"]
    assert loop["maxIterations"] == 3
    order = ["Design", "SealDesign", "Predict", "SealPrediction", "Build", "Timing", "Rediagnose", "Compare", "Decide"]
    assert list(loop["nodes"]) == order
    # the Predict Agent never sees a measurement: it reads only the case, projection, state and sealed design
    assert set(loop["nodes"]["Predict"]["in"].values()) == {"case", "projection", "cur", "sealedDesign"}


def test_live_agents_pin_the_host_cli_and_a_plain_skill(tmp_path):
    path = tmp_path / "live.sqlite3"
    api = kb.Local(path)
    made = kb.build(api, "KB live", live="opencode:some-model")
    try:
        assert made["live"] is True
        text = kb.skill_text("design", True)
        assert "outputs:" not in text and "# KernelBench design" in text
    finally:
        hostmod.forget(path)


# ====================================================================== end to end on fixture replies
def test_fixture_run_reaches_the_goal_and_is_not_live(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    r = kb.answer_all(api, rid, fx, log=lambda *_: None)
    assert r["status"] == "completed"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["live"], rep["bestKernel"], rep["bestIteration"]) == ("goal", False, "fixture-k2", 2)
    assert rep["notice"].startswith("NOT LIVE") and rep["candidateUs"] == 335
    assert rep["ratio"] == pytest.approx(296.99 / 335) and rep["speedup"] == pytest.approx(520 / 335)
    assert [a["attestedBy"] for a in rep["attempts"]] == [[service.OWNER] * 3] * 2


def test_budget_stop_keeps_the_last_accepted_kernel(studio):
    api, made = studio
    fx = fixture()
    fx["case"]["budget"] = 2
    fx["iterations"][1]["timing"]["candidateUs"] = 360  # in range, accepted, R 0.825 < 0.85
    rid = launch(api, made, fx["case"])
    assert kb.answer_all(api, rid, fx, log=lambda *_: None)["status"] == "partial"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["iterations"], rep["bestKernel"], rep["candidateUs"]) == ("budget", 2, "fixture-k2", 360)


def test_a_failed_check_stops_correctness_and_the_baseline_stays_best(studio):
    api, made = studio
    fx = fixture()
    fx["iterations"][0]["timing"]["checks"][2]["correct"] = False
    rid = launch(api, made, fx["case"])
    assert kb.answer_all(api, rid, fx, log=lambda *_: None)["status"] == "partial"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["bestKernel"], rep["bestIteration"], rep["candidateUs"]) == ("correctness", "", 0, 520)
    assert rep["attempts"][0]["accepted"] is False


@pytest.mark.parametrize("change, category", [
    (lambda it: it["diagnosis"]["designAsm"][0].update(present=False), "implementation-gap"),
    (lambda it: it["diagnosis"]["counters"].update(dram_bytes=2e8), "model-gap"),
    (lambda it: it["timing"].update(candidateUs=290), "prediction-gap"),
])
def test_mismatches_stop_with_their_category(studio, change, category):
    api, made = studio
    fx = fixture()
    change(fx["iterations"][0])
    rid = launch(api, made, fx["case"])
    kb.answer_all(api, rid, fx, log=lambda *_: None)
    rep = report(api, rid)
    assert rep["stopCategory"] == category and rep["iterations"] == 1


def test_replies_that_break_the_order_are_fenced_and_the_handoff_stays_open(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    w = answer_until(api, rid, fx, "Build", 1)
    cite = kb.cited(w["prompt"])
    assert set(cite) == {"designDigest", "predictionDigest"}
    good = {**fx["iterations"][0]["build"], **cite}
    # code that does not cite the sealed design, or the sealed prediction, is not accepted
    for bad in ({**good, "designDigest": "0" * 16}, {**good, "predictionDigest": "0" * 16}, {**good, "kernelSha": ""}):
        assert api.reply(rid, w, bad) == "fenced"
        assert open_wait(api, rid, "Build")["wait"] == w["wait"]
    assert api.reply(rid, w, {**good, "attestedBy": "someone-else"}) == "won"
    t = open_wait(api, rid, "Timing")
    assert kb.cited(t["prompt"]) == {"predictionDigest": cite["predictionDigest"], "kernelSha": "fixture-k1"}
    timing = {**fx["iterations"][0]["timing"], **kb.cited(t["prompt"])}
    # a timing of another kernel, one not bound to the sealed prediction, or beyond 3 fix attempts is fenced
    for bad in ({**timing, "kernelSha": "other"}, {**timing, "predictionDigest": "f" * 16}, {**timing, "fixAttempts": 4}):
        assert api.reply(rid, t, bad) == "fenced"
    assert api.reply(rid, t, timing) == "won"
    d = open_wait(api, rid, "Rediagnose")
    diag = {**fx["iterations"][0]["diagnosis"], **kb.cited(d["prompt"])}
    assert api.reply(rid, d, {**diag, "designAsm": []}) == "fenced"  # every design property is checked
    kb.answer_all(api, rid, fx, log=lambda *_: None)
    rep = report(api, rid)
    assert rep["stopCategory"] == "goal" and rep["attempts"][0]["attestedBy"][0] == service.OWNER


def test_a_reply_of_the_wrong_type_is_rejected(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    w = open_wait(api, rid, "Projection")
    with pytest.raises(Exception) as e:
        api.reply(rid, w, {**fx["projection"], "provenance": "simulated"})
    assert getattr(e.value, "status", None) == 422


def test_require_live_fences_fixture_evidence(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, {**fx["case"], "requireLive": True})
    w = open_wait(api, rid, "Projection")
    assert api.reply(rid, w, fx["projection"]) == "fenced"
    assert open_wait(api, rid, "Projection")["wait"] == w["wait"]


def test_an_inconsistent_projection_blocks_the_run(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    w = open_wait(api, rid, "Projection")
    assert api.reply(rid, w, {**fx["projection"], "tProjUs": 250}) == "won"
    r = api.run(rid)
    assert (r["status"], r["exitReason"]) == ("blocked", "projection_inconsistent")


def test_an_invalid_case_fails_before_any_handoff(studio):
    api, made = studio
    rid = launch(api, made, {**fixture()["case"], "budget": 4})
    r = api.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "invalid_case") and api.waits(rid) == []


# ====================================================================== the gates on their own
def gate(name, ref):
    load()
    desc = next(d for d in CATALOG["descriptors"] if d["ref"] == ref)
    return IMPLS[name](desc)


STATE = {"caseId": "c", "iteration": 0, "baselineUs": 100, "tProjUs": 90, "bestUs": 100, "bestRatio": 0.9,
         "bestKernel": "", "bestIteration": 0, "live": False, "stop": "", "stopWhy": "", "attempts": []}
CASE = {"caseId": "c", "workload": "w", "workloads": ["w"], "baselineUs": 100, "budget": 3, "goalRatio": 0.85,
        "tolerancePct": 0.5, "requireLive": False}


@pytest.mark.parametrize("verdict, ratio, best_iteration, reason", [
    ("no-lever", 0.9, 0, "goal_at_baseline"), ("no-lever", 0.5, 0, "knowledge_gap"),
    ("unremovable", 0.5, 0, "unremovable_gap"), ("unremovable", 0.9, 0, "goal_at_baseline"),
    ("no-theory", 0.9, 0, "theory_gap")])
def test_the_design_gate_stop_rules(verdict, ratio, best_iteration, reason):
    run = gate("kbench.sealDesign", "kbench.seal-design@1")
    res = run(None, {"case": CASE, "state": {**STATE, "bestRatio": ratio, "bestIteration": best_iteration},
                     "design": {"verdict": verdict, "lever": "", "theory": "t", "properties": []}, "round": 1})
    assert res.outcome == reason and res.outputs["closed"]["stop"] == reason


def test_the_design_digest_binds_case_iteration_and_design():
    run = gate("kbench.sealDesign", "kbench.seal-design@1")
    d = {"verdict": "lever", "lever": "vector loads", "theory": "t", "properties": ["block2d loads"]}
    one = run(None, {"case": CASE, "state": STATE, "design": d, "round": 1}).outputs["sealed"]["digest"]
    assert one == kb_digest("c", 1, d) and one != run(None, {"case": CASE, "state": STATE, "design": d,
                                                              "round": 2}).outputs["sealed"]["digest"]
    from backend.app.workflows.native.registry import Rejected
    with pytest.raises(Rejected):
        run(None, {"case": CASE, "state": STATE, "design": {**d, "properties": []}, "round": 1})


def kb_digest(*parts):
    from backend.app.studio.impls import kbench
    return kbench.digest(*parts)


def test_the_projection_formula():
    from backend.app.studio.impls import kbench
    p = fixture()["projection"]
    assert kbench.expected_t_proj(p) == pytest.approx(0.7 + 134217728 / 453e3)
    assert kbench.expected_t_proj({**p, "bound": "compute", "flops": 1e9, "peakGflops": 1e4}) == pytest.approx(100.7)


def test_the_script_demo_prints_a_fixture_report(tmp_path, capsys):
    path = tmp_path / "demo.sqlite3"
    try:
        assert kb.main(["--db", str(path), "--demo"]) == 0
    finally:
        hostmod.forget(path)
    out = capsys.readouterr().out
    assert '"stopCategory": "goal"' in out and '"live": false' in out and "fixture evidence" in out



def test_an_unanswered_projection_handoff_blocks_the_run():
    from backend.app.workflows.engine import Fail
    with pytest.raises(Fail) as e:
        gate("kbench.unanswered", "kbench.unanswered@1")(None, {"ask": "kbench c: project"})
    assert (e.value.code, e.value.status) == ("handoff_timeout", "blocked")
