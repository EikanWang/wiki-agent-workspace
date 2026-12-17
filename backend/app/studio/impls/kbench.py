"""The KernelBench B580 optimization pack (`catalog/kbench.json`): the typed evidence of one kbtorch case, the
handoff Waits that collect it from the B580 host (a person, or an agent CLI they run there, answers each one) and the
trusted gates of the kbtorch-optimize-case loop.

The pack holds no graph, sample, measurement or answer. Every number reaches a run only as a handoff reply, labelled
`b580-run` or `fixture` by whoever answers, and the answering principal is recorded as `attestedBy`. The gates
enforce the order of the workflow by digests: a design is sealed before any code exists, the blind prediction is
sealed against it before the kernel is built, and the build, timing and re-diagnosis replies must echo the digests
and the kernel sha. A reply that does not is not accepted (the Wait returns nothing, so the admission is fenced and the
handoff stays open). The Report is `live` only when every piece of evidence is a b580-run.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ...workflows.engine import Fail
from ...workflows.native.registry import NativeResult, Rejected
from . import impl

LIVE = "b580-run"
PROJECTION_TOLERANCE = 0.02
STOP_CATEGORY = {"goal_at_baseline": "goal", "budget_exhausted": "budget"}


def digest(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _refuse(path: str, message: str, code: str = "invalid_evidence") -> Rejected:
    return Rejected(code, message, [{"path": path, "code": code, "message": message}])


def _admitted(values: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """The reply with the answering principal stamped on it, or None when the case requires live evidence and the
    reply is a fixture."""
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


@impl("kbench.open")
def open_case(desc: dict[str, Any]):
    def run(ctx, values):
        c = values["case"]
        if not 1 <= c["budget"] <= 3:
            raise _refuse("case.budget", "the budget is 1 to 3 iterations", "invalid_case")
        if not 0 < c["goalRatio"] <= 1:
            raise _refuse("case.goalRatio", "the goal ratio R = t_proj / time is in (0, 1]", "invalid_case")
        if c["tolerancePct"] < 0.5:
            raise _refuse("case.tolerancePct", "the time tolerance is at least 0.5 %", "invalid_case")
        if c["baselineUs"] <= 0:
            raise _refuse("case.baselineUs", "the baseline time is positive", "invalid_case")
        if c["workload"] not in c["workloads"]:
            raise _refuse("case.workload", "the target workload is one of the case's workloads", "invalid_case")
        ask = _ask(c, None, f"project the target workload (Step 4: t_proj = L + bytes / BW, B580 L = 0.70 us, baseline "
                            f"{c['baselineUs']} us)", "KbProjection")
        return NativeResult("done", {"ask": ask})
    return run


@impl("kbench.projection")
def projection(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply = _admitted(values, payload)
        if reply is None or reply["workload"] != values["case"]["workload"]:
            return None
        return NativeResult("projected", {"projection": reply}, note=f"projection by {reply['attestedBy']}")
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
        c, p = values["case"], values["projection"]
        rate = p["bandwidthGBs"] if p["bound"] == "memory" else p["peakGflops"]
        if rate <= 0 or p["latencyUs"] < 0 or p["tProjUs"] <= 0:
            raise Fail("projection_inconsistent", "the projection needs a positive rate and t_proj and a launch "
                                                  "latency of at least 0", "blocked")
        want = expected_t_proj(p)
        if abs(p["tProjUs"] - want) > PROJECTION_TOLERANCE * want or p["tProjUs"] < p["latencyUs"]:
            raise Fail("projection_inconsistent", f"t_proj {p['tProjUs']} us is not the {p['bound']} bound "
                                                  f"{want:.4g} us (within 2 %, at least L = {p['latencyUs']} us)",
                       "blocked")
        state = {"caseId": c["caseId"], "iteration": 0, "baselineUs": c["baselineUs"], "tProjUs": p["tProjUs"],
                 "bestUs": c["baselineUs"], "bestRatio": p["tProjUs"] / c["baselineUs"], "bestKernel": "",
                 "bestIteration": 0, "live": p["provenance"] == LIVE, "stop": "", "stopWhy": "", "attempts": []}
        return NativeResult("done", {"state": state}, note=f"baseline R {state['bestRatio']:.3f}")
    return run


@impl("kbench.sealDesign")
def seal_design(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, d, it = values["case"], values["state"], values["design"], values["round"]
        if d["verdict"] == "lever":
            if not d["lever"].strip() or not [p for p in d["properties"] if p.strip()]:
                raise _refuse("design", "a lever is named and specifies at least one property the asm must show",
                              "invalid_design")
            sealed = {"iteration": it, "digest": digest(c["caseId"], it, d), **d}
            return NativeResult("sealed", {"sealed": sealed}, note=f"design {sealed['digest']}: {d['lever']}")
        at_goal = st["bestRatio"] >= c["goalRatio"]
        if d["verdict"] == "no-theory":
            reason = "theory_gap"
        elif at_goal and d["verdict"] in ("no-lever", "unremovable"):
            reason = "goal_at_baseline" if st["bestIteration"] == 0 else "knowledge_gap"
        elif d["verdict"] == "unremovable":
            reason = "unremovable_gap"
        else:
            reason = "knowledge_gap"
        closed = {**st, "stop": reason, "stopWhy": d["theory"]}
        return NativeResult(reason, {"closed": closed}, note=f"{d['verdict']} at iteration {it}")
    return run


@impl("kbench.sealPrediction")
def seal_prediction(desc: dict[str, Any]):
    def run(ctx, values):
        c, d, p = values["case"], values["design"], values["prediction"]
        if not 0 < p["lowUs"] <= p["highUs"]:
            raise _refuse("prediction", "the predicted time range is 0 < lowUs <= highUs", "invalid_prediction")
        bad = [t["counter"] for t in p["tiers"] if not t["low"] <= t["high"] or not t["counter"].strip()]
        if bad or len({t["counter"] for t in p["tiers"]}) != len(p["tiers"]):
            raise _refuse("prediction.tiers", "each counter tier names one counter once, with low <= high",
                          "invalid_prediction")
        sealed = {"iteration": d["iteration"], "digest": digest(d["digest"], p), "designDigest": d["digest"], **p}
        ask = _ask(c, d["iteration"], f"build the kernel of the sealed design ({d['lever']}); the blind prediction is "
                                      f"sealed, do not time the kernel yet", "KbBuild",
                   designDigest=d["digest"], predictionDigest=sealed["digest"])
        return NativeResult("sealed", {"sealed": sealed, "ask": ask},
                            note=f"prediction {sealed['digest']}: {p['lowUs']}-{p['highUs']} us")
    return run


@impl("kbench.build")
def build(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, sp = _admitted(values, payload), values["prediction"]
        if (reply is None or reply["designDigest"] != sp["designDigest"] or reply["predictionDigest"] != sp["digest"]
                or not reply["kernelSha"] or reply["kernelSha"].split() != [reply["kernelSha"]]):
            return None
        ask = _ask(values["case"], sp["iteration"], "time the kernel on the target workload and run the full "
                                                    "correctness check of every workload", "KbTiming",
                   predictionDigest=sp["digest"], kernelSha=reply["kernelSha"])
        return NativeResult("built", {"build": reply, "timingAsk": ask}, note=f"kernel {reply['kernelSha']}")
    return resolve


@impl("kbench.timing")
def timing(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, sp, b = _admitted(values, payload), values["prediction"], values["build"]
        if (reply is None or reply["predictionDigest"] != sp["digest"] or reply["kernelSha"] != b["kernelSha"]
                or reply["candidateUs"] <= 0 or reply["baselineUs"] <= 0 or reply["batchSpreadPct"] < 0
                or not 0 <= reply["fixAttempts"] <= 3):
            return None
        ask = _ask(values["case"], sp["iteration"], "re-diagnose the timed kernel (Steps 6-11 counters and the "
                                                    "design_asm_check of every design property)", "KbDiagnosis",
                   predictionDigest=sp["digest"], kernelSha=b["kernelSha"])
        return NativeResult("timed", {"timing": reply, "diagnosisAsk": ask}, note=f"{reply['candidateUs']} us")
    return resolve


@impl("kbench.diagnosis")
def diagnosis(desc: dict[str, Any]):
    def resolve(ctx, values, payload):
        reply, sp, b, d = _admitted(values, payload), values["prediction"], values["build"], values["design"]
        if reply is None or reply["predictionDigest"] != sp["digest"] or reply["kernelSha"] != b["kernelSha"]:
            return None
        if not set(d["properties"]) <= {a["property"] for a in reply["designAsm"]}:
            return None  # the design_asm_check covers every property the design specifies
        return NativeResult("diagnosed", {"diagnosis": reply}, note=f"{len(reply['counters'])} counters")
    return resolve


@impl("kbench.compare")
def compare(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, d = values["case"], values["state"], values["design"]
        sp, b, t, g = values["prediction"], values["build"], values["timing"], values["diagnosis"]
        tol = max(t["batchSpreadPct"], c["tolerancePct"], 0.5)
        checked = {k["workload"] for k in t["checks"]}
        correct = set(c["workloads"]) <= checked and all(k["correct"] for k in t["checks"])
        us = t["candidateUs"]
        time = "in-range" if sp["lowUs"] <= us <= sp["highUs"] else "faster" if us < sp["lowUs"] else "slower"
        counters = "match" if all(x["counter"] in g["counters"] and x["low"] <= g["counters"][x["counter"]] <= x["high"]
                                  for x in sp["tiers"]) else "mismatch"
        asm = "differs" if any(not a["present"] and a["affectsPrediction"] for a in g["designAsm"]) else "implements"
        outcome = ("incorrect" if not correct else "asm-mismatch" if asm == "differs"
                   else "counter-mismatch" if counters == "mismatch" else "time-mismatch" if time != "in-range"
                   else "match")
        attempt = {"iteration": d["iteration"], "lever": d["lever"], "designDigest": d["digest"],
                   "predictionDigest": sp["digest"], "kernelSha": b["kernelSha"], "lowUs": sp["lowUs"],
                   "highUs": sp["highUs"], "candidateUs": us, "baselineUs": t["baselineUs"],
                   "ratio": st["tProjUs"] / us, "tolerancePct": tol, "correct": correct,
                   "accepted": correct and us <= t["baselineUs"] * (1 + tol / 100), "timeOutcome": time,
                   "counterOutcome": counters, "asm": asm, "outcome": outcome,
                   "live": all(x["provenance"] == LIVE for x in (b, t, g)),
                   "attestedBy": [x["attestedBy"] for x in (b, t, g)]}
        return NativeResult("done", {"attempt": attempt},
                            note=f"R {attempt['ratio']:.3f} {outcome}{' accepted' if attempt['accepted'] else ''}")
    return run


@impl("kbench.decide")
def decide(desc: dict[str, Any]):
    def run(ctx, values):
        c, st, a = values["case"], values["state"], values["attempt"]
        nxt = {**st, "iteration": a["iteration"], "attempts": [*st["attempts"], a], "live": st["live"] and a["live"]}
        if a["accepted"]:  # the best accepted tree is the last accepted kernel
            nxt.update(bestUs=a["candidateUs"], bestRatio=a["ratio"], bestKernel=a["kernelSha"],
                       bestIteration=a["iteration"])
        o = a["outcome"]
        if o == "incorrect":
            reason, why = "correctness", "a workload failed the full check after the fix attempts"
        elif o == "asm-mismatch":
            reason, why = "implementation_gap", "the asm lacks a design property the prediction depends on"
        elif o == "counter-mismatch":
            reason, why = "model_gap", "the asm implements the design but a counter is outside its predicted tier"
        elif o == "time-mismatch":
            reason, why = "prediction_gap", f"the time {a['candidateUs']} us is {a['timeOutcome']} than the sealed range"
        elif a["accepted"] and a["ratio"] >= c["goalRatio"]:
            reason, why = "goal", f"R {a['ratio']:.3f} >= {c['goalRatio']} on an accepted version"
        elif a["iteration"] >= c["budget"]:
            reason, why = "budget", f"{c['budget']} iterations used"
        else:
            reason, why = "repeat", ""
        if reason != "repeat":
            nxt.update(stop=reason, stopWhy=why)
        return NativeResult(reason, {"state": nxt}, note=why or f"iteration {a['iteration']} {o}")
    return run


@impl("kbench.report")
def report(desc: dict[str, Any]):
    def run(ctx, values):
        c, p, st, reason = values["case"], values["projection"], values["state"], values["reason"]
        category = STOP_CATEGORY.get(reason, reason).replace("_", "-")
        live = st["live"]
        status = "completed" if category == "goal" else "partial"
        rep = {"caseId": c["caseId"], "workload": c["workload"], "live": live,
               "notice": "" if live else "NOT LIVE: some evidence is labelled fixture; these numbers are not a B580 "
                                         "measurement",
               "stopCategory": category, "stopWhy": st["stopWhy"] or ("an unanswered handoff timed out"
                                                                       if reason == "handoff_timeout" else reason),
               "bound": p["bound"], "baselineUs": st["baselineUs"], "tProjUs": st["tProjUs"],
               "candidateUs": st["bestUs"], "ratio": st["bestRatio"], "speedup": st["baselineUs"] / st["bestUs"],
               "bestKernel": st["bestKernel"], "bestIteration": st["bestIteration"], "iterations": st["iteration"],
               "acceptedLevers": [a["lever"] for a in st["attempts"] if a["accepted"]], "attempts": st["attempts"]}
        return NativeResult("end", {"report": rep}, status=status,
                            note=f"{category}, R {rep['ratio']:.3f}{'' if live else ' (fixture)'}")
    return run


@impl("kbench.unanswered")
def unanswered(desc: dict[str, Any]):
    def run(ctx, values):
        raise Fail("handoff_timeout", f"nobody answered in time: {values['ask']}", "blocked")
    return run
