"""The KernelBench B580 optimization pack (`catalog/kbench.json`) and its project builder (`scripts/kbench_studio.py`):
the project is built only through the authoring service, and runs end to end on fixture handoff replies and on the
replay of a (synthetic) finished kbtorch run directory. The gates follow the kbtorch prompt's order (design sealed,
final build and asm, a blind prediction from that asm sealed against the kernel sha, then timing), fence replies that
cite the wrong digest or kernel, stamp the answering principal, keep the last accepted kernel as the delivered tree,
apply the stop rules with the gap review of continueGaps, and close on a verified final runner; a report on fixture,
dry-run or archive evidence is never live."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from backend.app.studio import host as hostmod, service
from backend.app.studio.impls import IMPLS, kbench, load

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "kbench_studio.py"
CATALOG = json.loads((ROOT / "backend" / "app" / "studio" / "catalog" / "kbench.json").read_text())


def tool():
    spec = importlib.util.spec_from_file_location("kbench_studio", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kb = tool()
QUIET = dict(log=lambda *_: None)


@pytest.fixture
def studio(tmp_path):
    path = tmp_path / "kbench.sqlite3"
    api = kb.Local(path)
    made = kb.build(api)
    yield api, made
    hostmod.forget(path)


@pytest.fixture
def handoff_studio(tmp_path):
    path = tmp_path / "kbench-archive.sqlite3"
    api = kb.Local(path)
    made = kb.build(api, "KB replay", handoffs="archive")
    yield api, made
    hostmod.forget(path)


def fixture():
    return json.loads(kb.FIXTURE.read_text())


def launch(api, made, case):
    return api.launch(made["workflow"], {"case": api.input("case", "KbCase", case)})


def report(api, rid):
    return kb.run_report(api, rid)[1]


def open_wait(api, rid, node):
    ws = api.waits(rid)
    assert [w["node"] for w in ws] == [node], ws
    return ws[0]


def answer_until(api, rid, fx, node, rnd):
    """Answer from the fixture until the handoff `node` of iteration `rnd` is open; that wait."""
    answer = kb.fixture_answers(fx)
    while True:
        w = api.waits(rid)[0]
        if (w["node"], w["round"]) == (node, rnd):
            return w
        assert api.reply(rid, w, answer(w)) == "won", w["node"]


def run_fixture(api, made, fx):
    rid = launch(api, made, fx["case"])
    r = kb.drive(api, rid, kb.fixture_answers(fx), **QUIET)
    return rid, r


# ====================================================================== the pack and the authored project
def test_the_pack_installs_and_the_project_is_authored_through_the_service(studio):
    api, made = studio
    installed = api.host.session.read(service.installed_packs)
    assert "kbench" in json.dumps(installed) and "kbench" in service.available_packs()
    assert set(CATALOG) == {"pack", "note", "types", "descriptors"}  # types and descriptors only: no graph
    assert made["live"] is False and made["authors"] == "dry-run" and set(made["agents"]) == {"design", "predict"}
    assert "archive" in CATALOG["types"]["KbProvenance"]["values"]


def test_the_loop_follows_the_prompt_order_design_build_predict_time():
    loop = kb.loop_graph("rv_d", "rv_p", "dry-run")["nodes"]["Iterate"]
    assert loop["maxIterations"] == 5
    order = ["Design", "SealDesign", "Build", "Predict", "SealPrediction", "Timing", "Rediagnose", "Compare", "Decide",
             "Review", "Resume"]
    assert list(loop["nodes"]) == order
    # the prediction reads the final build (its asm and kernel sha), never a timing or a re-diagnosis
    assert set(loop["nodes"]["Predict"]["in"].values()) == {"case", "projection", "baseline", "cur", "sealedDesign",
                                                           "build"}
    assert loop["nodes"]["SealPrediction"]["in"]["build"] == "build"
    # the design reads the case, the projection, the baseline diagnosis and the loop state
    assert set(loop["nodes"]["Design"]["in"].values()) == {"case", "projection", "baseline", "cur"}
    handoff = kb.loop_graph(None, None, "handoff")["nodes"]["Iterate"]
    assert list(handoff["nodes"])[:5] == ["Brief", "Design", "SealDesign", "Build", "Predict"]
    assert handoff["nodes"]["Predict"]["kind"] == "wait" and handoff["nodes"]["Design"]["kind"] == "wait"


def test_live_agents_pin_the_host_cli_and_a_plain_skill(tmp_path):
    path = tmp_path / "live.sqlite3"
    api = kb.Local(path)
    made = kb.build(api, "KB live", live="opencode:some-model")
    try:
        assert made["live"] is True and made["authors"] == "live-agent"
        text = kb.skill_text("design", True)
        assert "outputs:" not in text and "# KernelBench design" in text
        assert "0.70" not in text and "0.70" not in kb.skill_text("predict", True)  # no hardcoded device numbers
    finally:
        hostmod.forget(path)


def test_the_handoff_project_has_no_agents(handoff_studio):
    api, made = handoff_studio
    assert made["agents"] == {} and made["authors"] == "archive"


# ====================================================================== end to end on fixture replies
def test_fixture_run_reaches_the_goal_and_is_not_live(studio):
    api, made = studio
    fx = fixture()
    rid, r = run_fixture(api, made, fx)
    assert r["status"] == "completed"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["live"], rep["bestKernel"], rep["bestIteration"]) == ("goal", False, "f2" * 32, 2)
    assert "fixture evidence" in rep["notice"] and "dry-run" in rep["notice"]
    # the result is the final verified runner's pair, not the loop's judged time
    assert (rep["baselineUs"], rep["candidateUs"], rep["runner"]) == (520, 336, "fixture: runner_full_final.json")
    assert rep["speedup"] == pytest.approx(520 / 336) and rep["efficiency"] == pytest.approx(296.99 / 336)
    assert rep["ratio"] == pytest.approx(296.99 / 335)
    assert [a["attestedBy"] for a in rep["attempts"]] == [[service.OWNER] * 3] * 2
    assert {a["authors"] for a in rep["attempts"]} == {"dry-run"} and not any(a["live"] for a in rep["attempts"])


def test_budget_stop_keeps_the_last_accepted_kernel(studio):
    api, made = studio
    fx = fixture()
    fx["case"]["budget"] = 2
    fx["iterations"][1]["timing"]["runs"][0]["candidateUs"] = 360  # in range, accepted, R 0.825 < 0.85
    rid, r = run_fixture(api, made, fx)
    assert r["status"] == "partial"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["iterations"], rep["bestKernel"]) == ("budget", 2, "f2" * 32)


def test_a_failed_check_stops_correctness_and_the_baseline_is_delivered(studio):
    api, made = studio
    fx = fixture()
    fx["iterations"][0]["timing"]["checks"][2]["correct"] = False
    fx["final"].update(candidateUs=521)
    rid, r = run_fixture(api, made, fx)
    assert r["status"] == "partial"
    rep = report(api, rid)
    assert (rep["stopCategory"], rep["bestKernel"], rep["bestIteration"]) == ("correctness", "b0" * 32, 0)
    assert rep["attempts"][0]["accepted"] is False and rep["delivered"] is True


@pytest.mark.parametrize("change, category", [
    (lambda it: it["diagnosis"]["designAsm"][0].update(present=False), "implementation-gap"),
    (lambda it: it["diagnosis"]["counters"].update(dram_read_bytes=9e7), "model-gap"),
    (lambda it: it["timing"]["runs"][0].update(candidateUs=290), "prediction-gap"),
])
def test_mismatches_stop_with_their_category_without_continue_gaps(studio, change, category):
    api, made = studio
    fx = fixture()
    change(fx["iterations"][0])
    rid, _ = run_fixture(api, made, fx)
    rep = report(api, rid)
    assert rep["stopCategory"] == category and rep["iterations"] == 1


def test_a_compiler_denied_property_is_recorded_not_a_gap(studio):
    api, made = studio
    fx = fixture()
    fx["iterations"][0]["diagnosis"]["designAsm"][0].update(present=False, cause="compiler")
    rid, _ = run_fixture(api, made, fx)
    rep = report(api, rid)
    assert rep["stopCategory"] == "goal" and rep["attempts"][0]["asm"] == "compiler-limited"


def test_continue_gaps_reviews_a_model_gap_and_the_run_recovers_to_the_goal(studio):
    api, made = studio
    fx = fixture()
    fx["case"]["continueGaps"] = True
    fx["iterations"][0]["diagnosis"]["counters"]["dram_read_bytes"] = 9e7  # outside the traffic tier: model gap
    rid = launch(api, made, fx["case"])
    w = answer_until(api, rid, fx, "Review", 1)
    assert "model-gap" in w["prompt"]
    # a continuation needs a hypothesis and its evidence
    for bad in ({**fx["iterations"][0]["review"], "evidence": []}, {**fx["iterations"][0]["review"], "hypothesis": " "}):
        assert api.reply(rid, w, bad) == "fenced"
    r = kb.drive(api, rid, kb.fixture_answers(fx), **QUIET)
    assert r["status"] == "completed"
    rep = report(api, rid)
    assert [a["outcome"] for a in rep["attempts"]] == ["counter-mismatch", "match"]
    assert rep["stopCategory"] == "goal" and rep["hypotheses"] == ["fixture: the tier was mis-derived"]
    assert rep["attempts"][0]["accepted"] is True  # a model gap on a correct, faster version still delivers it


def test_a_reviewer_may_stop_on_the_gap(studio):
    api, made = studio
    fx = fixture()
    fx["case"]["continueGaps"] = True
    fx["iterations"][0]["timing"]["runs"][0]["candidateUs"] = 290  # below the range: prediction gap
    fx["iterations"][0]["review"] = {"decision": "stop", "hypothesis": "", "evidence": [], "provenance": "fixture"}
    rid, r = run_fixture(api, made, fx)
    assert r["status"] == "partial"
    assert report(api, rid)["stopCategory"] == "prediction-gap"


def test_a_version_slower_than_its_paired_baseline_is_not_accepted_and_never_the_goal(studio):
    api, made = studio
    fx = fixture()
    fx["case"]["goalRatio"] = 0.7  # R 0.78 would reach it
    fx["iterations"][0]["timing"]["runs"][0]["baselineUs"] = 370  # 380 us is slower than its paired baseline
    rid, r = run_fixture(api, made, fx)
    rep = report(api, rid)
    first = rep["attempts"][0]
    assert first["outcome"] == "match" and first["accepted"] is False
    assert first["slower"] == ["fixture: runner_iter1_nocomp.json"]
    assert (rep["stopCategory"], rep["bestIteration"], rep["iterations"]) == ("goal", 2, 2)


def test_replies_that_break_the_order_are_fenced_and_the_handoff_stays_open(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    w = answer_until(api, rid, fx, "Build", 1)
    cite = kb.cited(w["prompt"])
    assert set(cite) == {"designDigest"}  # the build comes before any prediction
    good = {**fx["iterations"][0]["build"], **cite}
    for bad in ({**good, "designDigest": "0" * 16}, {**good, "kernelSha": "fixture-k1"}, {**good, "kernelSha": "A" * 64},
                {**good, "asm": " "}, {**good, "evidence": ""}):
        assert api.reply(rid, w, bad) == "fenced"
        assert open_wait(api, rid, "Build")["wait"] == w["wait"]
    assert api.reply(rid, w, {**good, "attestedBy": "someone-else"}) == "won"
    t = open_wait(api, rid, "Timing")  # the dry-run prediction was sealed against the kernel sha in between
    cite = kb.cited(t["prompt"])
    assert set(cite) == {"predictionDigest", "kernelSha"} and cite["kernelSha"] == "f1" * 32
    timing = {**fx["iterations"][0]["timing"], **cite}
    for bad in ({**timing, "kernelSha": "f9" * 32}, {**timing, "predictionDigest": "f" * 16},
                {**timing, "fixAttempts": 4}, {**timing, "judgedBasis": "compression-on"}, {**timing, "checks": []}):
        assert api.reply(rid, t, bad) == "fenced"
    assert api.reply(rid, t, timing) == "won"
    d = open_wait(api, rid, "Rediagnose")
    diag = {**fx["iterations"][0]["diagnosis"], **kb.cited(d["prompt"])}
    assert api.reply(rid, d, {**diag, "designAsm": []}) == "fenced"
    assert api.reply(rid, d, {**diag, "counters": {"other": 1}}) == "fenced"  # every judged tier is measured
    kb.drive(api, rid, kb.fixture_answers(fx), **QUIET)
    rep = report(api, rid)
    assert rep["stopCategory"] == "goal" and rep["attempts"][0]["attestedBy"][0] == service.OWNER


def test_the_final_verification_fences_a_tree_that_is_not_the_accepted_one(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    w = answer_until(api, rid, fx, "Final", 0)
    assert kb.cited(w["prompt"]) == {"kernelSha": "f2" * 32}
    good = {**fx["final"], "kernelSha": "f2" * 32}
    bad_checks = [{**c, "correct": c["workload"] != "1x8192-bf16"} for c in good["checks"]]
    for bad in ({**good, "kernelSha": "f1" * 32}, {**good, "checks": bad_checks}, {**good, "checks": good["checks"][:2]},
                {**good, "verify": "2 problems"}, {**good, "verify": "OK"}, {**good, "verify": "OK: 3 checks skipped"},
                {**good, "verify": "notes\nOK: run deliverables consistent"}, {**good, "candidateUs": 530}, {**good, "baselineUs": None},
                {**good, "delivered": False}):
        assert api.reply(rid, w, bad) == "fenced"
    assert api.reply(rid, w, good) == "won"
    assert api.run(rid)["status"] == "completed"


def test_a_triton_baseline_with_nothing_accepted_delivers_nothing(studio):
    api, made = studio
    fx = fixture()
    fx["baseline"]["kind"] = "triton"
    fx["iterations"][0]["timing"]["checks"][0]["correct"] = False
    rid = launch(api, made, fx["case"])
    w = answer_until(api, rid, fx, "Final", 0)
    assert kb.cited(w["prompt"]) == {} and "nothing is delivered" in w["prompt"]
    assert api.reply(rid, w, {**fx["final"], "kernelSha": "b0" * 32}) == "fenced"
    nothing = {**fx["final"], "delivered": False, "kernelSha": "", "baselineUs": None, "candidateUs": None}
    assert api.reply(rid, w, nothing) == "won"
    rep = report(api, rid)
    assert (rep["delivered"], rep["bestKernel"], rep["speedup"], rep["candidateUs"]) == (False, "", None, None)
    assert rep["stopCategory"] == "correctness"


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


def test_require_live_never_seals_a_dry_run_design(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, {**fx["case"], "requireLive": True})
    assert api.reply(rid, open_wait(api, rid, "Projection"), {**fx["projection"], "provenance": "b580-run"}) == "won"
    assert api.reply(rid, open_wait(api, rid, "Baseline"), {**fx["baseline"], "provenance": "b580-run"}) == "won"
    r = api.run(rid)
    assert (r["status"], r["exitReason"]) == ("blocked", "not_live")


def test_an_inconsistent_projection_blocks_the_run(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    assert api.reply(rid, open_wait(api, rid, "Projection"), {**fx["projection"], "tProjUs": 250}) == "won"
    assert api.reply(rid, open_wait(api, rid, "Baseline"), fx["baseline"]) == "won"
    r = api.run(rid)
    assert (r["status"], r["exitReason"]) == ("blocked", "projection_inconsistent")


def test_a_baseline_without_a_real_sha_is_fenced(studio):
    api, made = studio
    fx = fixture()
    rid = launch(api, made, fx["case"])
    assert api.reply(rid, open_wait(api, rid, "Projection"), fx["projection"]) == "won"
    w = open_wait(api, rid, "Baseline")
    for bad in ({**fx["baseline"], "kernelSha": "baseline"}, {**fx["baseline"], "report": ""}):
        assert api.reply(rid, w, bad) == "fenced"


def test_an_invalid_case_fails_before_any_handoff(studio):
    api, made = studio
    with pytest.raises(Exception) as e:  # the KbCase type itself refuses a budget below 1
        launch(api, made, {**fixture()["case"], "budget": 0})
    assert getattr(e.value, "status", None) == 422
    rid = launch(api, made, {**fixture()["case"], "budget": 6})  # above the loop's 5 iterations
    r = api.run(rid)
    assert (r["status"], r["exitReason"]) == ("failed", "invalid_case") and api.waits(rid) == []


# ====================================================================== the gates on their own
def gate(name, ref):
    load()
    desc = next(d for d in CATALOG["descriptors"] if d["ref"] == ref)
    return IMPLS[name](desc)


STATE = {"caseId": "c", "iteration": 0, "baselineUs": 100, "tProjUs": 90, "bestUs": 100, "bestRatio": 0.9,
         "bestKernel": "", "bestIteration": 0, "live": False, "stop": "", "stopWhy": "", "attempts": []}
CASE = {"caseId": "c", "workload": "w", "workloads": ["w"], "budget": 3, "goalRatio": 0.85, "tolerancePct": 0.5,
        "requireLive": False, "continueGaps": False}
DESIGN = {"verdict": "lever", "lever": "vector loads", "theory": "t", "derivation": "d", "properties": ["block2d loads"],
          "undetermined": []}


SYCL = "b0" * 32


@pytest.mark.parametrize("verdict, ratio, kernel, rnd, reason", [
    ("no-lever", 0.9, SYCL, 1, "goal_at_baseline"), ("no-lever", 0.5, SYCL, 1, "knowledge_gap"),
    ("unremovable", 0.5, SYCL, 1, "unremovable_gap"), ("unremovable", 0.9, SYCL, 1, "goal_at_baseline"),
    ("no-theory", 0.9, SYCL, 1, "theory_gap"),
    # the goal at the baseline delivers the baseline: never a Triton baseline (nothing to deliver), never later
    ("no-lever", 0.9, "", 1, "knowledge_gap"), ("unremovable", 0.9, "", 1, "knowledge_gap"),
    ("no-lever", 0.9, SYCL, 2, "knowledge_gap")])
def test_the_design_gate_stop_rules(verdict, ratio, kernel, rnd, reason):
    run = gate("kbench.sealDesign", "kbench.seal-design@1")
    res = run(None, {"case": CASE, "state": {**STATE, "bestRatio": ratio, "bestKernel": kernel},
                     "design": {**DESIGN, "verdict": verdict, "lever": "", "properties": []}, "round": rnd,
                     "authors": "handoff"})
    assert res.outcome == reason and res.outputs["closed"]["stop"] == reason


@pytest.mark.parametrize("authors, live", [("handoff", True), ("live-agent", True), ("dry-run", False),
                                           ("archive", False)])
def test_a_closing_design_by_non_live_authors_makes_the_state_not_live(authors, live):
    run = gate("kbench.sealDesign", "kbench.seal-design@1")
    res = run(None, {"case": CASE, "state": {**STATE, "live": True, "bestKernel": SYCL},
                     "design": {**DESIGN, "verdict": "no-lever", "lever": "", "properties": []}, "round": 1,
                     "authors": authors})
    assert res.outcome == "goal_at_baseline" and res.outputs["closed"]["live"] is live


ATTEMPT = {"hypothesis": "", "iteration": 1}


@pytest.mark.parametrize("decision, provenance, live", [
    ("continue", "b580-run", True), ("continue", "fixture", False), ("continue", "archive", False),
    ("stop", "b580-run", True), ("stop", "fixture", False), ("stop", "archive", False)])
def test_a_gap_review_not_labelled_b580_run_makes_the_state_not_live(decision, provenance, live):
    resolve = gate("kbench.review", "kbench.review@1")
    st = {**STATE, "live": True, "stop": "model_gap", "attempts": [ATTEMPT]}
    res = resolve(None, {"case": CASE, "state": st}, {"actor": "me", "value": {
        "decision": decision, "hypothesis": "h", "evidence": ["e"], "provenance": provenance}})
    assert res.outcome == ("continue" if decision == "continue" else "stopped")
    assert res.outputs["state"]["live"] is live


def test_a_goal_without_a_delivered_tree_is_never_completed():
    run = gate("kbench.report", "kbench.report@1")
    proj = {**fixture()["projection"], "provenance": "b580-run"}
    final = {**fixture()["final"], "kernelSha": "", "delivered": False, "baselineUs": None, "candidateUs": None,
             "provenance": "b580-run"}
    res = run(None, {"case": CASE, "projection": proj, "state": {**STATE, "stop": "goal_at_baseline", "live": True},
                     "reason": "goal_at_baseline", "final": final})
    assert res.status == "partial" and res.outputs["report"]["delivered"] is False


def test_the_design_digest_binds_case_iteration_authors_and_design():
    run = gate("kbench.sealDesign", "kbench.seal-design@1")
    seal = lambda **kw: run(None, {"case": CASE, "state": STATE, "design": DESIGN, "round": 1, "authors": "handoff",  # noqa: E731
                                   **kw}).outputs["sealed"]["digest"]
    one = seal()
    assert one == kbench.digest("c", 1, "handoff", DESIGN)
    assert one != seal(round=2) and one != seal(authors="archive")
    from backend.app.workflows.native.registry import Rejected
    for bad in ({**DESIGN, "properties": []}, {**DESIGN, "theory": ""}, {**DESIGN, "derivation": " "}):
        with pytest.raises(Rejected):
            run(None, {"case": CASE, "state": STATE, "design": bad, "round": 1, "authors": "handoff"})


PRED = {"timeBasis": "compression-off", "lowUs": 90, "highUs": 110, "tiers": [
    {"counter": "dram_read_bytes", "group": "traffic", "low": 1, "high": 2}], "evidence": "asm", "rationale": "r"}


@pytest.mark.parametrize("change", [
    {"evidence": ""}, {"rationale": " "}, {"tiers": []}, {"lowUs": 120}, {"pointUs": 200},
    {"tiers": [PRED["tiers"][0], PRED["tiers"][0]]}, {"tiers": [{**PRED["tiers"][0], "low": 3}]}])
def test_a_prediction_needs_evidence_a_rationale_and_tiers(change):
    assert kbench.prediction_problem(PRED) is None
    assert kbench.prediction_problem({**PRED, **change})


def test_the_asm_verdict_follows_kbtorch():
    ok = {"property": "p", "present": True, "cause": "", "affectsPrediction": True, "noEffectEvidence": "", "evidence": ""}
    gone = {**ok, "present": False}
    assert kbench.asm_verdict([ok]) == "ok"
    assert kbench.asm_verdict([{**gone, "cause": "compiler"}]) == "compiler-limited"
    assert kbench.asm_verdict([gone]) == "implementation-gap"
    assert kbench.asm_verdict([{**gone, "affectsPrediction": False}]) == "implementation-gap"  # no evidence of no effect
    assert kbench.asm_verdict([{**gone, "affectsPrediction": False, "noEffectEvidence": "0.2 % of samples"}]) \
        == "implementation-recorded"


def test_per_kernel_counters_match_their_tier():
    counters = {"grf_mode[ns::PartialKernel<float, 4>[SIMD32]]": 128, "grf_mode[ns::CombineKernel<float>[SIMD32]]": 256,
                "spills": 0}
    assert kbench.measured_values(counters, "grf_mode") == [256, 128]
    assert kbench.measured_values(counters, "grf_mode[PartialKernel]") == [128]
    assert kbench.measured_values(counters, "spills") == [0]


def test_the_projection_formula():
    p = fixture()["projection"]
    assert kbench.expected_t_proj(p) == pytest.approx(0.7 + 134217728 / 453e3)
    assert kbench.expected_t_proj({**p, "bound": "compute", "flops": 1e9, "peakGflops": 1e4}) == pytest.approx(100.7)


def test_the_open_ask_has_no_hardcoded_device_numbers():
    ask = gate("kbench.open", "kbench.open@1")(None, {"case": CASE}).outputs["ask"]
    assert "0.70" not in ask and "measured on this device" in ask


def test_the_script_demo_prints_a_fixture_report(tmp_path, capsys):
    path = tmp_path / "demo.sqlite3"
    try:
        assert kb.main(["--db", str(path), "--demo"]) == 0
    finally:
        hostmod.forget(path)
    out = capsys.readouterr().out
    assert '"stopCategory": "goal"' in out and '"live": false' in out and "fixture evidence" in out


def test_an_unanswered_handoff_blocks_the_run():
    from backend.app.workflows.engine import Fail
    with pytest.raises(Fail) as e:
        gate("kbench.unanswered", "kbench.unanswered@1")(None, {"ask": "kbench c: project"})
    assert (e.value.code, e.value.status) == ("handoff_timeout", "blocked")
    with pytest.raises(Fail) as e:
        gate("kbench.close", "kbench.close@1")(None, {"case": CASE, "state": STATE, "reason": "handoff_timeout"})
    assert (e.value.code, e.value.status) == ("handoff_timeout", "blocked")


# ====================================================================== replaying a (synthetic) kbtorch run directory
def write(path: Path, value) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    return path


def runner(cand, base):
    def side(m):
        return {"median": m, "batches": [m * 0.999, m, m * 1.001]}
    return {"workloads": [{"name": "big", "candidate": side(cand), "baseline": side(base)}]}


def synthetic_archive(tmp_path: Path, verified: bool = True) -> tuple[Path, Path]:
    """A run directory in kbtorch's layout, made up for the test: iteration 1 measures two kernels where one was
    predicted (a model gap the log continues with a hypothesis), iteration 2 matches at R 0.904. Its log claims a
    `goal` at iteration 1 to show the replay never reads the archive's own verdicts."""
    run, public = tmp_path / "run" / "loop", tmp_path / "kbtorch"
    write(public / "cases" / "syn-case-001" / "public" / "baseline" / "kernel.h", "// baseline\n")
    write(public / "cases" / "syn-case-001" / "public" / "case.md", "# synthetic case\n")
    write(run / "00_device.json", {"device": "Intel(R) Arc(TM) B580 Graphics"})
    write(run / "04_projection.json", {"workload": "big", "target_workload": "big", "bound": "memory (DRAM read)",
                                       "min_read_bytes": 100e6, "min_write_bytes": 1e6, "flops": 0, "bw_gbps": 400,
                                       "latency_us": 0.7, "t_proj_us": 253.2, "bw_source": "synthetic"})
    write(run / "runner_baseline.json", runner(500, 500))
    write(run / "iter0" / "step_metrics.json", {"memory": {"dram_read_bw_gbps": 146.0}, "instructions": {}})
    write(run / "iter0" / "12_final_report.md", "synthetic baseline report")
    times = {1: (280, 320, 300, 298), 2: (270, 290, 280, 275)}  # lo, hi, nocomp candidate, default candidate
    log = []
    for it, (lo, hi, off, on) in times.items():
        d = run / f"iter{it}"
        write(d / "kernel.h", f"// version {it}\n")
        write(d / "13_design.json", {"theory": f"theory {it}", "design": f"design {it}", "derivation": ["d"],
                                     "family": {"chosen": f"F{it}"}, "design_properties": [{"property": "p1"}],
                                     "undetermined": []})
        write(d / "13_prediction.json", {"asm_facts": f"asm facts {it}", "derivation": ["from the asm"], "predicted": {
            "time_us": {"big": {"lo": lo, "hi": hi, "point": (lo + hi) / 2, "basis": "compression off (logical bytes)"}},
            "hard": {"kernels_per_call": 1}, "spill": {"spills": False},
            "traffic": {"dram_read_bytes": {"lo": 100e6, "hi": 102e6}, "dram_write_bytes": {"lo": 1e6, "hi": 1.05e6}}}})
        write(d / "11_asm_source_mapping.json", {"design_asm_check": [{"property": "p1", "present": True,
                                                                       "evidence": "lines 1-9"}]})
        write(run / f"runner_iter{it}.json", runner(on, 499))
        write(run / f"runner_iter{it}_nocomp.json", runner(off, 500))
        write(run / f"check_full_iter{it}.json", {"checked_sets": 4, "correct": True, "checked": [
            {"name": "big", "correct": True}, {"name": "small", "correct": True}]})
        log.append({"iter": it, "budget": 5, "continue_gaps": True, "blind": True, "attempts": [], "design_revisions": [],
                    "asm_gate": {"build": f"iter{it}/scratch/build.json", "final": {"simd": 16}, "variants": []},
                    "measured": {"hard": {"kernels_per_call": 2 if it == 1 else 1}, "spill": {"spills": False},
                                 "traffic": {"dram_read_bytes": 101e6, "dram_write_bytes": 1.01e6}},
                    "hypothesis": {"text": "the combine kernel was not predicted", "evidence": ["iter1/07"]}
                    if it == 1 else None,
                    "outcome": "match", "stop": "goal" if it == 1 else None})
    write(run / "13_optimization_log.json", log)
    write(run / "runner_full_final.json", runner(260, 520))  # not the scored runner
    sha = hashlib.sha256(b"// version 2\n").hexdigest()
    write(run / "best" / "kernel.h", "// version 2\n")
    write(run / "candidate" / "kernel.h", "// version 2\n")
    write(run / "result.json", {"case": "syn-case-001", "target_workload": "big",
                                "device": "Intel(R) Arc(TM) B580 Graphics",
                                "checked_workloads": [{"name": "big"}, {"name": "small"}],
                                "candidate": {"sha256": sha},
                                "sources": {"runner": "runner_iter2.json", "full_check": "check_full_iter2.json"}})
    if verified:
        write(run / "agent_report.md", "`steps verify` prints `OK: run deliverables consistent`.")
    return run, public


def test_the_replay_answers_from_the_archive_and_the_studio_gates_decide(handoff_studio, tmp_path):
    api, made = handoff_studio
    run, public = synthetic_archive(tmp_path)
    archive = kb.Archive(run, public)
    case = archive.case()
    assert (case["budget"], case["continueGaps"], case["workloads"]) == (5, True, ["big", "small"])
    rid = launch(api, made, case)
    seen = []
    r = kb.drive(api, rid, archive.answers(), log=seen.append)
    assert r["status"] == "completed", seen
    assert [s.split(":")[0].strip() for s in seen] == [
        "Projection (outside the loop)", "Baseline (outside the loop)",
        *[f"{n} (iteration 1)" for n in ("Design", "Build", "Predict", "Timing", "Rediagnose", "Review")],
        *[f"{n} (iteration 2)" for n in ("Design", "Build", "Predict", "Timing", "Rediagnose")],
        "Final (outside the loop)"]
    rep = report(api, rid)
    # the archive's log said goal at iteration 1; the Studio found a model gap and reviewed it
    assert [a["outcome"] for a in rep["attempts"]] == ["counter-mismatch", "match"]
    assert rep["hypotheses"] == ["the combine kernel was not predicted"]
    assert {a["authors"] for a in rep["attempts"]} == {"archive"} and rep["live"] is False
    assert rep["notice"].startswith("NOT LIVE: an archive replay")
    # the result is the scored runner of result.json's sources (compression on), R the judged basis (off)
    assert rep["bestKernel"] == hashlib.sha256(b"// version 2\n").hexdigest() and rep["bestIteration"] == 2
    assert (rep["runner"], rep["baselineUs"], rep["candidateUs"]) == ("runner_iter2.json", 499, 275)
    assert rep["speedup"] == pytest.approx(499 / 275) and rep["efficiency"] == pytest.approx(253.2 / 275)
    assert rep["ratio"] == pytest.approx(253.2 / 280) and rep["stopCategory"] == "goal"


def test_a_replay_without_a_recorded_verify_stays_at_the_final_handoff(handoff_studio, tmp_path):
    api, made = handoff_studio
    run, public = synthetic_archive(tmp_path, verified=False)
    archive = kb.Archive(run, public)
    rid = launch(api, made, archive.case())
    r = kb.drive(api, rid, archive.answers(), **QUIET)
    assert r["status"] not in kb.TERMINAL and open_wait(api, rid, "Final")


def test_the_script_replays_a_run_directory(tmp_path, capsys):
    run, public = synthetic_archive(tmp_path)
    path = tmp_path / "replay.sqlite3"
    try:
        assert kb.main(["--db", str(path), "--replay", str(run), "--public", str(public)]) == 0
    finally:
        hostmod.forget(path)
    out = capsys.readouterr().out
    assert '"stopCategory": "goal"' in out and '"live": false' in out and "archive replay" in out


def edit_json(path: Path, change) -> None:
    value = json.loads(path.read_text())
    change(value)
    path.write_text(json.dumps(value))


def log_entry(it):
    return lambda log: log[it - 1]


@pytest.mark.parametrize("tamper, node, rnd", [
    # the delivered tree on disk is re-hashed: result.json's sha and the recorded verify line are not trusted
    (lambda run: write(run / "candidate" / "kernel.h", "// edited after the run\n"), "Final", 0),
    (lambda run: write(run / "best" / "kernel.h", "// edited after the run\n"), "Final", 0),
    (lambda run: write(run / "candidate" / "extra.h", "// not in best\n"), "Final", 0),
    (lambda run: (write(run / "best" / "kernel.h", "// version 1\n"), write(run / "candidate" / "kernel.h",
                                                                         "// version 1\n")), "Final", 0),
    (lambda run: edit_json(run / "result.json", lambda r: r["candidate"].update(sha256="ab" * 32)), "Final", 0),
    # the scoring runner and full check are those of the accepted iteration when numbered
    (lambda run: edit_json(run / "result.json", lambda r: r["sources"].update(runner="runner_iter1.json")), "Final", 0),
    (lambda run: edit_json(run / "result.json", lambda r: r["sources"].update(full_check="check_full_iter1.json")),
     "Final", 0),
    # a B580 run, blind predictions, a recorded asm gate
    (lambda run: edit_json(run / "result.json", lambda r: r.update(device="Some Other GPU")), "Projection", 0),
    (lambda run: write(run / "00_device.json", {"device": "Some Other GPU"}), "Projection", 0),
    (lambda run: write(run / "00_device.json", {"Some Other GPU": {"mixes": []}}), "Projection", 0),
    (lambda run: edit_json(run / "13_optimization_log.json", lambda log: log[1].update(blind=False)), "Predict", 2),
    (lambda run: edit_json(run / "13_optimization_log.json", lambda log: log[0].pop("blind")), "Predict", 1),
    (lambda run: edit_json(run / "13_optimization_log.json", lambda log: log[0].pop("asm_gate")), "Build", 1),
    (lambda run: edit_json(run / "13_optimization_log.json", lambda log: log[0].update(asm_gate={})), "Build", 1),
    (lambda run: edit_json(run / "13_optimization_log.json",
                           lambda log: log[0].update(asm_gate={"build": "b.json", "final": {}, "variants": []})),
     "Build", 1),
])
def test_a_tampered_or_incomplete_archive_leaves_the_run_waiting(handoff_studio, tmp_path, tamper, node, rnd):
    api, made = handoff_studio
    run, public = synthetic_archive(tmp_path)
    tamper(run)
    archive = kb.Archive(run, public)
    rid = launch(api, made, archive.case())
    r = kb.drive(api, rid, archive.answers(), **QUIET)
    assert r["status"] not in kb.TERMINAL
    w = open_wait(api, rid, node)
    assert w["round"] == rnd


def test_the_replay_final_reply_carries_the_exact_verify_line(tmp_path):
    run, public = synthetic_archive(tmp_path)
    archive = kb.Archive(run, public)
    final = archive.final({"kernelSha": hashlib.sha256(b"// version 2\n").hexdigest()})
    assert final["verify"].splitlines()[0] == kbench.VERIFY_OK == kb.VERIFY_OK
    write(run / "agent_report.md", "`steps verify` prints `OK`.")
    assert kb.Archive(run, public).final({"kernelSha": final["kernelSha"]}) is None


def test_the_device_table_layout_of_00_device_names_the_b580(tmp_path):
    run, public = synthetic_archive(tmp_path)
    write(run / "00_device.json", {"Intel(R) Arc(TM) B580 Graphics": {"mixes": []}})
    assert kb.Archive(run, public).device_problem() is None


def test_a_store_of_an_older_build_takes_this_builds_pack(tmp_path, monkeypatch):
    """A store whose kbench pack came from an older build: a descriptor this build only rewords keeps its installed
    bytes (the store's releases pin them) and the new descriptors install; a changed interface is a clear 409."""
    import copy

    from backend.app.errors import ApiError
    from studio_support import Studio

    shipped = json.loads((service.CATALOG_DIR / "kbench.json").read_text())
    old = copy.deepcopy(shipped)
    next(d for d in old["descriptors"] if d["ref"] == "kbench.compare@1")["description"] = "an older wording"
    old["descriptors"] = [d for d in old["descriptors"] if d["ref"] != "kbench.m-probe@2"]
    cat = tmp_path / "catalog"
    cat.mkdir()
    s = Studio()
    try:
        monkeypatch.setattr(service, "CATALOG_DIR", cat)
        (cat / "kbench.json").write_text(json.dumps(old))
        s.w(service.install_packs, s.actor, ["kbench"])
        (cat / "kbench.json").write_text(json.dumps(shipped))
        got = s.w(service.install_packs, s.actor, ["kbench"])
        assert "kbench.m-probe@2" in got["installed"]
        desc = lambda ref: json.loads(s.w(lambda db, _a: db.execute(  # noqa: E731
            "SELECT descriptor FROM capability WHERE ref=?", (ref,)).fetchone()[0], s.actor))
        assert desc("kbench.compare@1")["description"] == "an older wording"
        assert desc("kbench.m-probe@2")["outputs"]["case"] == "KbCase"
        changed = copy.deepcopy(shipped)
        d = next(d for d in changed["descriptors"] if d["ref"] == "kbench.compare@1")
        d["inputs"] = {**d["inputs"], "extra": "Text"}
        (cat / "kbench.json").write_text(json.dumps(changed))
        with pytest.raises(ApiError) as e:
            s.w(service.install_packs, s.actor, ["kbench"])
        assert e.value.status == 409 and e.value.code == "pack_conflict" and "kbench.compare@1" in str(e.value)
    finally:
        s.close()
