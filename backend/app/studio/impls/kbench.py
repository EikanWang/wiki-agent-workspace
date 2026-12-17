"""The KernelBench B580 optimization pack (`catalog/kbench.json`): the typed evidence of one kbtorch case, the
handoff Waits that collect it from the B580 host (a person, or an agent CLI they run there, answers each one) and the
trusted gates of the kbtorch-optimize-case loop.

The pack holds no graph, sample, measurement or answer. Every number reaches a run only as a handoff reply, labelled
`b580-run`, `fixture` or `archive` by whoever answers, and the answering principal is recorded as `attestedBy`. The
gates enforce the order of the kbtorch prompt by digests: the design is sealed before any code exists, the final build
(its kernel sha and asm) cites the design, the blind prediction is made from that asm and sealed against the design
digest and the kernel sha, and only then are the timing and the re-diagnosis asked for, citing both. A reply that does
not satisfy its handoff is not accepted (the Wait returns nothing, so the admission is fenced and the handoff stays
open). The Report is `live` only when every record is a b580-run and the design and prediction were made by live
Agents or answered handoffs, never a dry run or an archive replay.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ...workflows.engine import Fail
from ...workflows.native.registry import NativeResult, Rejected
from . import impl

LIVE = "b580-run"
LIVE_AUTHORS = ("live-agent", "handoff")
PROJECTION_TOLERANCE = 0.02
TRAFFIC_TOLERANCE = 0.02
TRAFFIC_SHARE = 0.10
MAX_BUDGET = 5
MAX_FIX_ATTEMPTS = 3
SHA256 = re.compile(r"[0-9a-f]{64}")
STOP_CATEGORY = {"goal_at_baseline": "goal", "budget_exhausted": "budget", "knowledge_gap_after": "knowledge_gap"}
REVIEWABLE = ("model_gap", "prediction_gap")
VERIFY_OK = "OK: run deliverables consistent"  # the line `kbtorch.steps verify` prints when every check passes


def digest(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _refuse(path: str, message: str, code: str = "invalid_evidence") -> Rejected:
    return Rejected(code, message, [{"path": path, "code": code, "message": message}])


def _text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _admitted(values: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """The reply with the answering principal stamped on it, or None when the case requires live evidence and the
    reply is not a b580-run."""
    reply = dict(payload.get("value") or {})
    if values["case"]["requireLive"] and reply.get("provenance") != LIVE:
        return None
    reply["attestedBy"] = str(payload.get("actor") or "")
    return reply


def _ask(case: dict[str, Any], iteration: int | None, what: str, reply: str, **cite: str) -> str:
    """The handoff request (also the Wait's correlation key): what to do, and the values the reply must cite."""
    where = f"iteration {iteration}" if iteration is not None else "before the loop"
    cites = "".join(f" {k}={v}" for k, v in cite.items())
    return (f"kbench {case['caseId']} [{case['workload']}] {where}: {what}. Reply with a {reply} record"
            + (f" citing{cites}." if cites else "."))


def design_problem(d: dict[str, Any]) -> str | None:
    if not _text(d["theory"]):
        return "every design verdict needs its theory"
    if d["verdict"] == "lever":
        if not _text(d["lever"]) or not _text(d["derivation"]):
            return "a lever is named and derived"
        if not [p for p in d["properties"] if _text(p)]:
            return "a lever specifies at least one property the asm must show"
    return None


def prediction_problem(p: dict[str, Any]) -> str | None:
    if not 0 < p["lowUs"] <= p["highUs"]:
        return "the predicted time range is 0 < lowUs <= highUs"
    if p.get("pointUs") is not None and not p["lowUs"] <= p["pointUs"] <= p["highUs"]:
        return "the point prediction lies in its range"
    if not _text(p["evidence"]) or not _text(p["rationale"]):
        return "a prediction cites the asm evidence it reads and derives its numbers (evidence, rationale)"
    if not p["tiers"]:
        return "a prediction has at least one counter tier"
    names = [t["counter"] for t in p["tiers"]]
    if any(not _text(n) for n in names) or len(set(names)) != len(names):
        return "each counter tier names one counter once"
    if any(not t["low"] <= t["high"] for t in p["tiers"]):
        return "each counter tier has low <= high"
    if any(t.get("point") is not None and not t["low"] <= t["point"] <= t["high"] for t in p["tiers"]):
        return "a tier's point lies in its range"
    return None


@impl("kbench.open")
def open_case(desc: dict[str, Any]):
    def run(ctx, values):
        c = values["case"]
        if not 1 <= c["budget"] <= MAX_BUDGET:
            raise _refuse("case.budget", f"the budget is 1 to {MAX_BUDGET} iterations", "invalid_case")
        if not 0 < c["goalRatio"] <= 1:
            raise _refuse("case.goalRatio", "the goal ratio R = t_proj / time is in (0, 1]", "invalid_case")
        if c["tolerancePct"] < 0.5:
            raise _refuse("case.tolerancePct", "the time tolerance is at least 0.5 %", "invalid_case")
        if c["workload"] not in c["workloads"]:
            raise _refuse("case.workload", "the target workload is one of the case's workloads", "invalid_case")
        ask = _ask(c, None, "project the target workload (Step 4: t_proj = L + bytes / BW or L + flops / peak, with "
                            "the bandwidth or peak and the launch latency L measured on this device)", "KbProjection")
        return NativeResult("done", {"ask": ask})
    return run


@impl("kbench.projection")
def projection(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, c = _admitted(values, payload), values["case"]
        if reply is None or reply["workload"] != c["workload"] or not _text(reply["evidence"]):
            return None
        ask = _ask(c, None, "report the baseline (its kind and kernel sha256, the runner's baseline time on the target, "
                            "the Steps 6-12 diagnosis report and counters, the public case notes)", "KbBaseline")
        return NativeResult("projected", {"projection": reply, "baselineAsk": ask},
                            note=f"projection by {reply['attestedBy']}")
    return resolve


@impl("kbench.baseline")
def baseline(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply = _admitted(values, payload)
        if (reply is None or not SHA256.fullmatch(reply["kernelSha"]) or reply["baselineUs"] <= 0
                or not all(_text(reply[k]) for k in ("runner", "report", "caseNotes", "evidence"))):
            return None
        return NativeResult("received", {"baseline": reply},
                            note=f"{reply['kind']} baseline {reply['baselineUs']} us")
    return resolve


def expected_t_proj(p: dict[str, Any]) -> float:
    """t_proj in µs: L + (R + W) / BW for a memory bound (GB/s = 1e3 bytes per µs), L + flops / peak for a compute
    bound (GFLOP/s = 1e3 flops per µs)."""
    if p["bound"] == "memory":
        return p["latencyUs"] + (p["bytesRead"] + p["bytesWritten"]) / (p["bandwidthGBs"] * 1e3)
    return p["latencyUs"] + p["flops"] / (p["peakGflops"] * 1e3)


@impl("kbench.project")
def project(desc: dict[str, Any]):
    def run(ctx, values):
        c, p, b = values["case"], values["projection"], values["baseline"]
        rate = p["bandwidthGBs"] if p["bound"] == "memory" else p["peakGflops"]
        if rate <= 0 or p["latencyUs"] < 0 or p["tProjUs"] <= 0:
            raise Fail("projection_inconsistent", "the projection needs a positive rate and t_proj and a launch "
                                                  "latency of at least 0", "blocked")
        want = expected_t_proj(p)
        if abs(p["tProjUs"] - want) > PROJECTION_TOLERANCE * want or p["tProjUs"] < p["latencyUs"]:
            raise Fail("projection_inconsistent", f"t_proj {p['tProjUs']} us is not the {p['bound']} bound "
                                                  f"{want:.4g} us (within 2 %, at least L = {p['latencyUs']} us)",
                       "blocked")
        # the baseline is the version delivered while nothing is accepted; a Triton kernel.py cannot be delivered
        state = {"caseId": c["caseId"], "iteration": 0, "baselineUs": b["baselineUs"], "tProjUs": p["tProjUs"],
                 "bestUs": b["baselineUs"], "bestRatio": p["tProjUs"] / b["baselineUs"],
                 "bestKernel": b["kernelSha"] if b["kind"] == "sycl" else "", "bestIteration": 0,
                 "live": p["provenance"] == LIVE and b["provenance"] == LIVE, "stop": "", "stopWhy": "",
                 "attempts": []}
        return NativeResult("done", {"state": state}, note=f"baseline R {state['bestRatio']:.3f}")
    return run


@impl("kbench.brief")
def brief(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, it = values["case"], values["state"], values["round"]
        best = (f"best accepted: iteration {st['bestIteration']}, {st['bestUs']:.4g} us, R {st['bestRatio']:.3f}"
                if st["bestIteration"] else f"best: the baseline, {st['bestUs']:.4g} us, R {st['bestRatio']:.3f}")
        ask = _ask(c, it, f"design the next version (Step 13: one lever, its theory and derivation, the asm properties "
                          f"it needs; no code); t_proj {st['tProjUs']:.4g} us, {best}, {len(st['attempts'])} earlier "
                          f"attempts", "KbDesign")
        return NativeResult("done", {"ask": ask})
    return run


@impl("kbench.resume")
def resume(desc: dict[str, Any]):
    def run(ctx, values):
        st = values["state"]
        hyp = st["attempts"][-1]["hypothesis"] if st["attempts"] else ""
        return NativeResult("done", {"note": hyp}, note=f"continue after iteration {st['iteration']}: {hyp}")
    return run


@impl("kbench.designHandoff")
def design_handoff(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        d = dict(payload.get("value") or {})
        if design_problem(d):
            return None
        return NativeResult("designed", {"design": d}, note=f"design by {payload.get('actor') or ''}")
    return resolve


@impl("kbench.sealDesign")
def seal_design(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, d, it, authors = values["case"], values["state"], values["design"], values["round"], values["authors"]
        if c["requireLive"] and authors not in LIVE_AUTHORS:
            raise Fail("not_live", f"the case requires live evidence and the design is {authors}", "blocked")
        problem = design_problem(d)
        if problem:
            raise _refuse("design", problem, "invalid_design")
        if d["verdict"] == "lever":
            sealed = {"iteration": it, "digest": digest(c["caseId"], it, authors, d), "authors": authors, **d}
            ask = _ask(c, it, f"build the sealed design ({d['lever']}) to its final version through the asm gate and "
                              f"report the kernel.h sha256 and its asm; do not predict or time it yet", "KbBuild",
                       designDigest=sealed["digest"])
            return NativeResult("sealed", {"sealed": sealed, "ask": ask}, note=f"design {sealed['digest']}: {d['lever']}")
        # the goal at the baseline delivers the baseline: only before any attempt, and only a SYCL baseline
        at_baseline_goal = (st["bestRatio"] >= c["goalRatio"] and it == 1 and st["bestIteration"] == 0
                            and not st["attempts"] and bool(st["bestKernel"]))
        if d["verdict"] == "no-theory":
            reason = "theory_gap"
        elif at_baseline_goal and d["verdict"] in ("no-lever", "unremovable"):
            reason = "goal_at_baseline"
        elif st["bestRatio"] >= c["goalRatio"] and d["verdict"] in ("no-lever", "unremovable"):
            reason = "knowledge_gap"
        elif d["verdict"] == "unremovable":
            reason = "unremovable_gap"
        else:
            reason = "knowledge_gap"
        closed = {**st, "stop": reason, "stopWhy": d["theory"], "live": st["live"] and authors in LIVE_AUTHORS}
        return NativeResult(reason, {"closed": closed}, note=f"{d['verdict']} at iteration {it}")
    return run


@impl("kbench.build")
def build(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, d = _admitted(values, payload), values["design"]
        if (reply is None or reply["designDigest"] != d["digest"] or not SHA256.fullmatch(reply["kernelSha"])
                or not _text(reply["asm"]) or not _text(reply["evidence"])):
            return None
        ask = _ask(values["case"], d["iteration"], "predict blind, from the sealed design and the asm of this final "
                                                   "build, the time range and the counter tiers; do not time it",
                   "KbPrediction", designDigest=d["digest"], kernelSha=reply["kernelSha"])
        return NativeResult("built", {"build": reply, "predictAsk": ask}, note=f"kernel {reply['kernelSha'][:16]}")
    return resolve


@impl("kbench.predictHandoff")
def predict_handoff(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        p = dict(payload.get("value") or {})
        if prediction_problem(p):
            return None
        return NativeResult("predicted", {"prediction": p}, note=f"prediction by {payload.get('actor') or ''}")
    return resolve


@impl("kbench.sealPrediction")
def seal_prediction(desc: dict[str, Any]):
    def run(ctx, values):
        c, d, b, p, authors = (values["case"], values["design"], values["build"], values["prediction"],
                               values["authors"])
        problem = prediction_problem(p)
        if problem:
            raise _refuse("prediction", problem, "invalid_prediction")
        if b["designDigest"] != d["digest"]:
            raise _refuse("build.designDigest", "the build is not of the sealed design", "invalid_prediction")
        sealed = {"iteration": d["iteration"], "digest": digest(d["digest"], b["kernelSha"], authors, p),
                  "designDigest": d["digest"], "kernelSha": b["kernelSha"], "authors": authors, **p}
        ask = _ask(c, d["iteration"], "time the built kernel with the paired runner (candidate and baseline of one "
                                      "runner file per compression basis) and run the full correctness check of every "
                                      "workload", "KbTiming", predictionDigest=sealed["digest"], kernelSha=b["kernelSha"])
        return NativeResult("sealed", {"sealed": sealed, "ask": ask},
                            note=f"prediction {sealed['digest']}: {p['lowUs']}-{p['highUs']} us")
    return run


@impl("kbench.timing")
def timing(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, sp, b = _admitted(values, payload), values["prediction"], values["build"]
        if (reply is None or reply["predictionDigest"] != sp["digest"] or reply["kernelSha"] != b["kernelSha"]
                or not reply["runs"] or not reply["checks"] or not 0 <= reply["fixAttempts"] <= MAX_FIX_ATTEMPTS
                or not _text(reply["fullCheck"]) or not _text(reply["evidence"])):
            return None
        if any(r["candidateUs"] <= 0 or r["baselineUs"] <= 0 or r["spreadPct"] < 0 or not _text(r["source"])
               for r in reply["runs"]):
            return None
        if reply["judgedBasis"] not in {r["basis"] for r in reply["runs"]}:
            return None
        ask = _ask(values["case"], sp["iteration"], "re-diagnose the timed kernel (Steps 6-11 counters and the "
                                                    "design_asm_check of the design properties)", "KbDiagnosis",
                   predictionDigest=sp["digest"], kernelSha=b["kernelSha"])
        judged = next(r for r in reply["runs"] if r["basis"] == reply["judgedBasis"])
        return NativeResult("timed", {"timing": reply, "diagnosisAsk": ask}, note=f"{judged['candidateUs']} us")
    return resolve


def measured_values(counters: dict[str, float], name: str) -> list[float]:
    """Every measured value of a counter: `name` or `name[<kernel>]` per kernel; for a tier `name[part]` the values
    of the kernels whose name contains `part`."""
    tier = re.fullmatch(r"([^\[]+)\[(.+)\]", name)
    if tier:
        base, part = tier.groups()
        return [v for k, v in sorted(counters.items()) if k.startswith(base + "[") and part in k[len(base) + 1:]]
    return [v for k, v in sorted(counters.items()) if k == name or k.startswith(name + "[")]


@impl("kbench.diagnosis")
def diagnosis(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, sp, b = _admitted(values, payload), values["prediction"], values["build"]
        if reply is None or reply["predictionDigest"] != sp["digest"] or reply["kernelSha"] != b["kernelSha"]:
            return None
        if not reply["designAsm"] or not _text(reply["evidence"]):
            return None
        if any(not _text(a["property"]) for a in reply["designAsm"]):
            return None
        if any(t["group"] != "instruction" and not measured_values(reply["counters"], t["counter"])
               for t in sp["tiers"]):
            return None  # every judged tier of the sealed prediction is measured
        return NativeResult("diagnosed", {"diagnosis": reply}, note=f"{len(reply['counters'])} counters")
    return resolve


def asm_verdict(design_asm: list[dict[str, Any]]) -> str:
    """kbtorch's design_asm verdict: a property missing for a cause other than the compiler is an implementation gap
    unless nothing predicted depends on it (affectsPrediction false, with the evidence of no effect)."""
    missing = [a for a in design_asm if not a["present"]]
    impl_all = [a for a in missing if a["cause"] != "compiler"]
    impl = [a for a in impl_all if a["affectsPrediction"] or not _text(a["noEffectEvidence"])]
    return ("implementation-gap" if impl else "implementation-recorded" if impl_all
            else "compiler-limited" if missing else "ok")


def tier_result(t: dict[str, Any], counters: dict[str, float], call_bytes: float) -> dict[str, Any]:
    """One tier against its measured values. A traffic direction under 10 % of the call's DRAM bytes is recorded, not
    judged; instruction tiers are recorded."""
    vals = measured_values(counters, t["counter"])
    judged = t["group"] != "instruction"
    if t["group"] == "traffic":
        ok = all(t["low"] * (1 - TRAFFIC_TOLERANCE) <= v <= t["high"] * (1 + TRAFFIC_TOLERANCE) for v in vals)
        judged = not call_bytes or max([t["high"], *vals]) >= TRAFFIC_SHARE * call_bytes
    else:
        ok = all(t["low"] <= v <= t["high"] for v in vals)
    # a tier without a measured value is not judged a match: the machine did not measure it
    verdict = ("not-measured" if not vals else ("match" if ok else "mismatch") if judged else "recorded")
    return {"counter": t["counter"], "group": t["group"], "low": t["low"], "high": t["high"], "measured": vals,
            "judged": judged, "verdict": verdict}


@impl("kbench.compare")
def compare(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, d = values["case"], values["state"], values["design"]
        sp, b, t, g = values["prediction"], values["build"], values["timing"], values["diagnosis"]
        tol = lambda r: max(r["spreadPct"], c["tolerancePct"], 0.5) / 100  # noqa: E731
        judged = next(r for r in t["runs"] if r["basis"] == t["judgedBasis"])
        us, jt = judged["candidateUs"], tol(judged)
        time = ("below-range" if us < sp["lowUs"] * (1 - jt) else "above-range" if us > sp["highUs"] * (1 + jt)
                else "in-range")
        slower = [r["source"] for r in t["runs"] if r["candidateUs"] > r["baselineUs"] * (1 + tol(r))]
        checked = {k["workload"] for k in t["checks"]}
        correct = set(c["workloads"]) <= checked and all(k["correct"] for k in t["checks"])
        call_bytes = sum(v for x in sp["tiers"] if x["group"] == "traffic" for v in measured_values(g["counters"], x["counter"]))
        tiers = [tier_result(x, g["counters"], call_bytes) for x in sp["tiers"]]
        counters = ("mismatch" if any(x["verdict"] == "mismatch" for x in tiers)
                    else "not-measured" if any(x["judged"] and x["verdict"] == "not-measured" for x in tiers)
                    else "match")
        asm = asm_verdict(g["designAsm"])
        outcome = ("incorrect" if not correct else "counter-mismatch" if counters == "mismatch"
                   else "asm-mismatch" if asm == "implementation-gap" else "time-mismatch" if time != "in-range"
                   else "match")
        live = all(x["provenance"] == LIVE for x in (b, t, g)) and sp["authors"] in LIVE_AUTHORS
        attempt = {"iteration": d["iteration"], "lever": d["lever"], "designDigest": d["digest"],
                   "predictionDigest": sp["digest"], "kernelSha": b["kernelSha"], "lowUs": sp["lowUs"],
                   "highUs": sp["highUs"], "timeBasis": t["judgedBasis"], "candidateUs": us,
                   "baselineUs": judged["baselineUs"], "ratio": st["tProjUs"] / us, "tolerancePct": jt * 100,
                   "correct": correct, "slower": slower, "accepted": correct and not slower, "timeOutcome": time,
                   "counterOutcome": counters, "tiers": tiers, "asm": asm, "outcome": outcome,
                   "undetermined": [u for u in d["undetermined"] if _text(u)], "hypothesis": "",
                   "authors": sp["authors"], "live": live, "attestedBy": [x["attestedBy"] for x in (b, t, g)]}
        return NativeResult("done", {"attempt": attempt},
                            note=f"R {attempt['ratio']:.3f} {outcome}{' accepted' if attempt['accepted'] else ''}")
    return run


def unmeasured_goal(a: dict[str, Any], c: dict[str, Any]) -> str:
    """Why an attempt past the goal ratio did not reach the goal: a judged counter tier was not measured (as kbtorch's
    `steps compare`, a missing measurement never confirms the design)."""
    if not (a["accepted"] and a["ratio"] >= c["goalRatio"] and a["counterOutcome"] == "not-measured"):
        return ""
    gone = [t["counter"] for t in a["tiers"] if t["judged"] and t["verdict"] == "not-measured"]
    return (f"; R {a['ratio']:.3f} >= {c['goalRatio']} but not the goal: the predicted counters {', '.join(gone)} "
            "were not measured")


@impl("kbench.decide")
def decide(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, a = values["case"], values["state"], values["attempt"]
        nxt = {**st, "iteration": a["iteration"], "attempts": [*st["attempts"], a], "live": st["live"] and a["live"]}
        if a["accepted"]:  # the delivered tree is the last accepted kernel
            nxt.update(bestUs=a["candidateUs"], bestRatio=a["ratio"], bestKernel=a["kernelSha"],
                       bestIteration=a["iteration"])
        o = a["outcome"]
        if o == "incorrect":
            reason, why = "correctness", "a workload failed the full check after the fix attempts"
        elif o == "counter-mismatch" and a["asm"] == "implementation-gap":
            reason, why = "implementation_gap", "a counter is outside its tier and the asm lacks a design property"
        elif o == "counter-mismatch":
            reason, why = "model_gap", "the asm implements the design but a counter is outside its predicted tier"
        elif o == "asm-mismatch":
            reason, why = "implementation_gap", "the asm lacks a design property the prediction depends on"
        elif o == "time-mismatch":
            reason, why = "prediction_gap", f"the time {a['candidateUs']} us is {a['timeOutcome']} of the sealed range"
        elif a["accepted"] and a["ratio"] >= c["goalRatio"] and a["counterOutcome"] != "not-measured":
            reason, why = "goal", f"R {a['ratio']:.3f} >= {c['goalRatio']} on an accepted version"
        elif a["undetermined"]:
            reason, why = "knowledge_gap_after", "the design left a parameter undetermined: " + "; ".join(a["undetermined"])
        elif a["iteration"] >= c["budget"]:
            reason, why = "budget", f"{c['budget']} iterations used" + unmeasured_goal(a, c)
        else:
            reason, why = "repeat", ""
        if reason == "repeat":
            return NativeResult("repeat", {"state": nxt}, note=f"iteration {a['iteration']} {o}"
                                                               f"{'' if a['accepted'] else ' (not accepted)'}"
                                                               + unmeasured_goal(a, c))
        nxt.update(stop=STOP_CATEGORY.get(reason, reason), stopWhy=why)
        if reason in REVIEWABLE and c["continueGaps"] and a["iteration"] < c["budget"]:
            ask = _ask(c, a["iteration"], f"review the {reason.replace('_', '-')} ({why}): continue with a hypothesis "
                                          f"and its evidence, or stop", "KbReview")
            return NativeResult("review", {"state": nxt, "ask": ask}, note=f"{reason}: review")
        return NativeResult(reason, {"state": nxt}, note=why)
    return run


@impl("kbench.review")
def review(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, st = _admitted(values, payload), values["state"]
        if reply is None:
            return None
        last = dict(st["attempts"][-1])
        live = st["live"] and reply["provenance"] == LIVE  # a fixture or archive review makes the run not live
        if reply["decision"] == "continue":
            if not _text(reply["hypothesis"]) or not [e for e in reply["evidence"] if _text(e)]:
                return None  # a continuation rests on a hypothesis and its evidence
            last["hypothesis"] = reply["hypothesis"]
            nxt = {**st, "attempts": [*st["attempts"][:-1], last], "stop": "", "stopWhy": "", "live": live}
            return NativeResult("continue", {"state": nxt}, note=f"continue: {reply['hypothesis']}")
        last["hypothesis"] = reply["hypothesis"]
        nxt = {**st, "attempts": [*st["attempts"][:-1], last], "live": live}
        return NativeResult("stopped", {"state": nxt}, note=f"stop {st['stop']}")
    return resolve


@impl("kbench.close")
def close(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, reason = values["case"], values["state"], values["reason"]
        if reason == "handoff_timeout":
            raise Fail("handoff_timeout", f"a handoff of iteration {st['iteration'] + 1} was not answered in time",
                       "blocked")
        if st["bestKernel"]:
            what = ("verify the delivered tree (the last accepted kernel" if st["bestIteration"]
                    else "verify the delivered tree (the SYCL baseline: no version was accepted")
            ask = _ask(c, None, what + "): its paired runner, the full check of every workload and `steps verify`",
                       "KbFinal", kernelSha=st["bestKernel"])
        else:
            ask = _ask(c, None, "nothing is delivered (a Triton baseline and no accepted version): report the "
                                "`steps verify` output with delivered false", "KbFinal")
        return NativeResult("done", {"ask": ask})
    return run


@impl("kbench.final")
def final(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, c, st = _admitted(values, payload), values["case"], values["state"]
        if reply is None or verify_line(reply["verify"]) != VERIFY_OK:
            return None
        if not st["bestKernel"]:
            if reply["delivered"] or reply["kernelSha"]:
                return None
            return NativeResult("verified", {"final": reply}, note="nothing delivered")
        b, x = reply["baselineUs"], reply["candidateUs"]
        if not reply["delivered"] or reply["kernelSha"] != st["bestKernel"] or not b or not x or b <= 0 or x <= 0:
            return None
        if not _text(reply["runner"]) or not _text(reply["fullCheck"]) or reply["spreadPct"] < 0:
            return None
        checked = {k["workload"] for k in reply["checks"]}
        if not set(c["workloads"]) <= checked or not all(k["correct"] for k in reply["checks"]):
            return None
        if x > b * (1 + max(reply["spreadPct"], c["tolerancePct"], 0.5) / 100):
            return None  # the delivered tree is not slower than its paired baseline
        return NativeResult("verified", {"final": reply}, note=f"{x} us vs {b} us")
    return resolve


def verify_line(text: str) -> str:
    """The first line of a `steps verify` output."""
    lines = (text or "").strip().splitlines()
    return lines[0].strip() if lines else ""


def not_live_reasons(projection: dict[str, Any], state: dict[str, Any], final: dict[str, Any]) -> list[str]:
    labels = {projection["provenance"], final["provenance"]}
    authors = {a["authors"] for a in state["attempts"]}
    why = []
    if "archive" in labels or "archive" in authors:
        why.append("an archive replay (the records are read from a finished run directory, not measured now)")
    if "fixture" in labels:
        why.append("fixture evidence (made-up numbers)")
    if "dry-run" in authors:
        why.append("dry-run Design and Predict Agents (no model was called)")
    if not state["live"] and not why:
        why.append("some evidence, a closing design or a gap review is not live (not labelled b580-run, or by "
                   "dry-run or archive authors)")
    return why


@impl("kbench.report")
def report(desc: dict[str, Any]):
    def run(ctx, values):
        c, p, st, reason, f = (values["case"], values["projection"], values["state"], values["reason"],
                               values["final"])
        key = st["stop"] or reason
        category = STOP_CATEGORY.get(key, key).replace("_", "-")
        why = not_live_reasons(p, st, f)
        live = st["live"] and f["provenance"] == LIVE and not why
        status = "completed" if category == "goal" and f["delivered"] else "partial"  # a goal delivers a tree
        b, x = (f["baselineUs"], f["candidateUs"]) if f["delivered"] else (None, None)
        rep = {"caseId": c["caseId"], "workload": c["workload"], "live": live,
               "notice": "" if live else "NOT LIVE: " + "; ".join(why) + ". These numbers are not a B580 measurement "
                                                                       "of this run.",
               "stopCategory": category, "stopWhy": st["stopWhy"] or reason, "bound": p["bound"],
               "tProjUs": st["tProjUs"], "delivered": f["delivered"], "bestKernel": f["kernelSha"],
               "bestIteration": st["bestIteration"], "baselineUs": b, "candidateUs": x,
               "speedup": b / x if b and x else None, "efficiency": st["tProjUs"] / x if x else None,
               "ratio": st["bestRatio"], "runner": f["runner"], "fullCheck": f["fullCheck"], "verify": f["verify"],
               "iterations": st["iteration"],
               "acceptedLevers": [a["lever"] for a in st["attempts"] if a["accepted"]],
               "hypotheses": [a["hypothesis"] for a in st["attempts"] if a["hypothesis"]], "attempts": st["attempts"]}
        return NativeResult("end", {"report": rep}, status=status,
                            note=f"{category}, R {rep['ratio']:.3f}{'' if live else ' (not live)'}")
    return run


@impl("kbench.unanswered")
def unanswered(desc: dict[str, Any]):
    def run(ctx, values):
        raise Fail("handoff_timeout", f"nobody answered in time: {values['ask']}", "blocked")
    return run
