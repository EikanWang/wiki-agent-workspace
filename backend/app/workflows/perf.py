"""Kernel performance optimization: the handlers of the `kernel-performance-optimization` template.

Each round profiles the current verified baseline, lets the performance agent pick and build one candidate, gates
it deterministically on measurements (matched configuration, unrounded numbers, inclusive thresholds), opens the
linked Root Cause and Optimization PRs once, waits for the authorized merge, and measures the commit GitHub actually
merged before promoting it to the current baseline. The agent never measures, merges or decides acceptance.

    improvement = 100 × (baseline − candidate) / baseline      regression = 100 × (candidate − baseline) / baseline
(for a `higher`-is-better metric the signs swap).
"""

from __future__ import annotations

import hashlib
import json
from statistics import median
from typing import Any

from pydantic import Field

from .adapters import MeasurementError
from .fields import (Baseline, Candidate, Closed, GateDecision, Hypothesis, PrPair, PrRef, Profile, RoundMeasurement,
                     WorkloadResult)
from .registry import EventSpec, Handler, Registry, Result, Role, View

MERGED = "pull_request.merged"


class ExperimentOut(Closed):
    candidate: Candidate | None = None
    remaining: list[str] = Field(default_factory=list)
    reason: str = ""


def _list(hc, name: str) -> list:
    return list(hc.get(name) or [])


def config_hash(hc) -> str:
    """The pinned measurement configuration: device, its settings, workloads and the measurement rule."""
    i = hc.inputs
    blob = json.dumps({k: i.get(k) for k in ("repository", "device", "workloads", "measurement")}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


async def _measure(hc, commit: str) -> list[WorkloadResult]:
    """Every target and guard workload measured on `commit` under the pinned configuration (raises MeasurementError)."""
    i = hc.inputs
    wl = i["workloads"]["target"] + i["workloads"]["guard"]
    n = i["measurement"]["samples"]
    dev = await hc.adapters.bench.device()
    if dev.get("id") != i["device"]["id"]:
        raise MeasurementError(f"the runner's device {dev.get('id')!r} is not the pinned {i['device']['id']!r}")
    got = await hc.adapters.bench.measure(i["repository"], commit, wl, n, i["device"].get("build") or {})
    out = []
    for w in wl:
        r = got.get(w["id"])
        if not r or len(r.get("samples") or []) != n or any(not isinstance(x, (int, float)) or x <= 0 for x in r["samples"]):
            raise MeasurementError(f"{commit}/{w['id']}: expected {n} positive samples, got {r and r.get('samples')}")
        out.append(WorkloadResult(workload=w["id"], samples=[float(x) for x in r["samples"]], median=float(median(r["samples"])),
                                  artifact=str(r["artifact"])))
    return out


def _baseline(hc, commit: str, results: list[WorkloadResult]) -> Baseline:
    i = hc.inputs
    return Baseline(repository=i["repository"], commit=commit, device=i["device"], settings={"config": config_hash(hc)},
                    metric=i["target"]["metric"], unit=i["target"]["unit"], results=results)


def improvement(direction: str, base: float, cand: float) -> float:
    if base <= 0:
        raise MeasurementError(f"invalid baseline denominator {base}")
    return 100.0 * ((base - cand) if direction == "lower" else (cand - base)) / base


def _target_ids(hc) -> list[str]:
    return [w["id"] for w in hc.inputs["workloads"]["target"]]


def _met(hc, b: Baseline) -> bool:
    t = hc.inputs["target"]
    vals = [b.median(w) for w in _target_ids(hc)]
    return all(v is not None and (v <= t["value"] if t["direction"] == "lower" else v >= t["value"]) for v in vals)


def _used(hc) -> int:
    return len([h for h in _list(hc, "hypotheses") if h.status != "abandoned"])


# --------------------------------------------------------------------------- profile
async def profile_baseline(hc) -> Result:
    cur: Baseline | None = hc.get("currentBaseline")
    init: Baseline | None = hc.get("initialBaseline")
    ms = _list(hc, "measurements")
    updates: dict[str, Any] = {}
    arts = []
    if cur is None:
        res = await _measure(hc, hc.inputs["baseCommit"])
        cur = _baseline(hc, hc.inputs["baseCommit"], res)
        init = init or cur
        ms.append(RoundMeasurement(round=0, kind="baseline", commit=cur.commit, results=res))
        updates |= {"initialBaseline": init.model_dump(mode="json"), "currentBaseline": cur.model_dump(mode="json"),
                    "measurements": [m.model_dump(mode="json") for m in ms]}
        arts += [{"kind": "measurement", "ref": r.artifact, "data": {"commit": cur.commit, "workload": r.workload,
                                                                    "median": r.median}} for r in res]
    if cur.settings.get("config") != config_hash(hc):
        raise MeasurementError("the current baseline was measured under another configuration")
    decision = {"baselineCommit": cur.commit, "medians": {r.workload: r.median for r in cur.results}}
    if _met(hc, cur):
        return Result("target_met", updates, note=f"{cur.commit} already meets the target", decision=decision, artifacts=arts)
    p = await hc.adapters.bench.profile(hc.inputs["repository"], cur.commit, hc.inputs["workloads"]["target"])
    signals = sorted(p["signals"], key=lambda s: -(s["estimatedRecoverable"] * s["feasibility"]))
    prof = Profile(baselineCommit=cur.commit, artifact=str(p["artifact"]), signals=signals)
    updates["profile"] = prof.model_dump(mode="json")
    arts.append({"kind": "profile", "ref": prof.artifact, "data": {"commit": cur.commit}})
    decision["ranked"] = [f"{s.id} ({s.estimatedRecoverable:g} {hc.inputs['target']['unit']} × {s.feasibility:g})" for s in prof.signals]
    return Result("ready", updates, note=f"profiled {cur.commit}: " + ", ".join(s.id for s in prof.signals),
                  decision=decision, artifacts=arts)


# --------------------------------------------------------------------------- experiment
def v_candidates(hc) -> list[dict[str, Any]]:
    """The profile's signals without the hypotheses already tried on this baseline and workload."""
    prof: Profile | None = hc.get("profile")
    if prof is None:
        return []
    tried = {(h.baselineCommit, h.workload, h.id) for h in _list(hc, "hypotheses")}
    return [s.model_dump(mode="json") for s in prof.signals if (prof.baselineCommit, s.workload, s.id) not in tried]


def v_budget(hc) -> dict[str, Any]:
    b = hc.inputs["budget"]["experiments"]
    return {"experiments": b, "used": _used(hc), "remaining": max(0, b - _used(hc))}


def experiment_precheck(hc) -> Result | None:
    if _used(hc) >= hc.inputs["budget"]["experiments"]:
        return Result("no_candidate", note="the experiment budget is exhausted",
                      decision={"reason": "experiment_budget_exhausted", "used": _used(hc)})
    if not v_candidates(hc):
        return Result("no_candidate", note="no untried signal on this baseline", decision={"reason": "no_signals"})
    return None


def experiment_check(hc, outcome: str, out: ExperimentOut) -> list[str]:
    ids = {s["id"] for s in v_candidates(hc)}
    if outcome == "candidate":
        c = out.candidate
        if c is None:
            return ["a candidate outcome needs the candidate"]
        cur: Baseline = hc.get("currentBaseline")
        problems = []
        if c.hypothesisId not in ids:
            problems.append(f"{c.hypothesisId} is not an untried signal of {cur.commit}")
        if c.expectedImprovementPct < hc.inputs["thresholds"]["minImprovementPct"]:
            problems.append("the expected improvement is below the minimum threshold: answer no_candidate")
        return problems
    return [] if out.candidate is None else ["no_candidate carries no candidate"]


def experiment_run(hc, outcome: str, out: ExperimentOut) -> Result:
    cur: Baseline = hc.get("currentBaseline")
    hyps = _list(hc, "hypotheses")
    if outcome == "no_candidate":
        return Result(outcome, note=out.reason or "no credible candidate above the threshold",
                      decision={"remaining": out.remaining, "baselineCommit": cur.commit})
    c = out.candidate
    assert c is not None
    hyps.append(Hypothesis(id=c.hypothesisId, baselineCommit=cur.commit, workload=c.workload, title=c.title, status="proposed",
                           round=hc.iteration))
    return Result(outcome, {"candidate": c.model_dump(mode="json"), "hypotheses": [h.model_dump(mode="json") for h in hyps]},
                  note=f"{c.hypothesisId} on {cur.commit}: candidate {c.head} (expects {c.expectedImprovementPct:g}%)",
                  decision={"baselineCommit": cur.commit, "hypothesis": c.hypothesisId, "candidateHead": c.head})


# --------------------------------------------------------------------------- the candidate gate
async def validate_candidate(hc) -> Result:
    c: Candidate = hc.get("candidate")
    cur: Baseline = hc.get("currentBaseline")
    th = hc.inputs["thresholds"]
    direction = hc.inputs["target"]["direction"]
    if cur.settings.get("config") != config_hash(hc):
        raise MeasurementError("the baseline's configuration does not match the pinned one")
    res = await _measure(hc, c.head)
    corr = await hc.adapters.bench.correctness(hc.inputs["repository"], c.head)
    by = {r.workload: r for r in res}
    imp = {w: improvement(direction, cur.median(w), by[w].median) for w in _target_ids(hc)}  # type: ignore[arg-type]
    guards = {w["id"]: -improvement(direction, cur.median(w["id"]), by[w["id"]].median)  # type: ignore[arg-type]
              for w in hc.inputs["workloads"]["guard"]}
    reasons = []
    if not corr.get("passed"):
        reasons.append("correctness checks failed")
    low = [f"{w} {v:.3f}% < {th['minImprovementPct']}%" for w, v in imp.items() if not v >= th["minImprovementPct"]]
    if low:
        reasons.append("improvement below the minimum: " + ", ".join(low))
    reg = [f"{w} {v:.3f}% > {th['maxRegressionPct']}%" for w, v in guards.items() if not v <= th["maxRegressionPct"]]
    if reg:
        reasons.append("guard regression: " + ", ".join(reg))
    ok = not reasons
    gate = GateDecision(candidateHead=c.head, baselineCommit=cur.commit, configHash=config_hash(hc),
                        decision="accepted" if ok else "rejected", improvementPct=min(imp.values()),
                        guardRegressionPct=guards, correctness=bool(corr.get("passed")),
                        reason="; ".join(reasons) or "meets the thresholds")
    hyps = _list(hc, "hypotheses")
    for h in hyps:
        if h.id == c.hypothesisId and h.baselineCommit == cur.commit and h.status == "proposed":
            h.status, h.reason = ("accepted" if ok else "rejected"), gate.reason
    ms = _list(hc, "measurements") + [RoundMeasurement(round=hc.iteration, kind="candidate", commit=c.head, results=res,
                                                       deltaVsPrevPct=min(imp.values()))]
    arts = [{"kind": "measurement", "ref": r.artifact, "data": {"commit": c.head, "workload": r.workload, "median": r.median}}
            for r in res]
    return Result("accepted" if ok else "rejected",
                  {"gate": gate.model_dump(mode="json"), "hypotheses": [h.model_dump(mode="json") for h in hyps],
                   "measurements": [m.model_dump(mode="json") for m in ms]},
                  note=f"{c.head} vs {cur.commit}: {gate.decision} ({gate.reason}; target {min(imp.values()):.2f}%)",
                  decision=gate.model_dump(mode="json") | {"medians": {r.workload: r.median for r in res}}, artifacts=arts)


# --------------------------------------------------------------------------- PRs
def _root_body(hc, c: Candidate, cur: Baseline) -> str:
    prof: Profile | None = hc.get("profile")
    sig = next((s for s in (prof.signals if prof else []) if s.id == c.hypothesisId), None)
    lines = [f"## Root cause: {c.title}", "",
             f"- Baseline: `{cur.repository}@{cur.commit}` on {cur.device.name or cur.device.id} (config `{cur.settings.get('config')}`)",
             f"- Workload: `{c.workload}` — {cur.metric} {cur.median(c.workload)} {cur.unit} (median of {len(cur.results[0].samples)})",
             f"- Profiler evidence: artifact `{prof.artifact if prof else '?'}`" + (f", signal `{sig.kind}`: {sig.evidence}" if sig else ""),
             f"- Prioritized bottleneck: {c.bottleneck}",
             f"- Causal hypothesis: {c.causalHypothesis}",
             f"- Expected improvement: {c.expectedImprovementPct:g}%" + (f" (recoverable ≈ {sig.estimatedRecoverable:g} {cur.unit})" if sig else ""),
             f"- Experiment: {c.experiment}"]
    if c.efficiencyProjection:
        lines.append(f"- Efficiency projection: {c.efficiencyProjection}")
    return "\n".join(lines)


def _opt_body(hc, c: Candidate, cur: Baseline, root: dict[str, Any]) -> str:
    g: GateDecision = hc.get("gate")
    cand = next((m for m in reversed(_list(hc, "measurements")) if m.commit == c.head), None)
    lines = [f"## Optimization: {c.title}", "", f"Root cause: #{root['id']} ({root.get('url', '')})", "",
             f"- Candidate head `{c.head}` on base `{hc.inputs['targetBranch']}` (baseline `{cur.commit}`)",
             f"- Correctness: {'passed' if g.correctness else 'FAILED'}",
             "- Baseline: " + ", ".join(f"{r.workload} {r.samples} → {r.median}" for r in cur.results),
             "- Candidate: " + (", ".join(f"{r.workload} {r.samples} → {r.median}" for r in cand.results) if cand else "?"),
             "- Guard workloads: " + ", ".join(f"{w} {v:+.3f}%" for w, v in g.guardRegressionPct.items()),
             f"- Gate (config `{g.configHash}`): **{g.decision}**, target improvement {g.improvementPct:.3f}% — {g.reason}",
             "", "```diff", c.diff or "(diff in the branch)", "```"]
    return "\n".join(lines)


async def create_linked_prs(hc) -> Result:
    c: Candidate = hc.get("candidate")
    cur: Baseline = hc.get("currentBaseline")
    g: GateDecision = hc.get("gate")
    if g.decision != "accepted" or g.candidateHead != c.head:
        raise ValueError("no accepted gate for this candidate")
    gh = hc.adapters.github
    repo, base = hc.inputs["repository"], hc.inputs["targetBranch"]
    kr, ko = f"{hc.op_id}/root-cause", f"{hc.op_id}/optimization"
    root = await hc.once("root_cause_pr", lambda: gh.create_pr(repo, base, c.rootCauseBranch or f"{c.branch}-root-cause",
                                                                f"Root cause: {c.title}", _root_body(hc, c, cur), kr),
                         lambda: gh.find_pr(repo, kr))
    opt = await hc.once("optimization_pr", lambda: gh.create_pr(repo, base, c.branch, f"Optimization: {c.title}",
                                                                 _opt_body(hc, c, cur, root), ko),
                        lambda: gh.find_pr(repo, ko))
    pair = PrPair(round=hc.iteration, hypothesisId=c.hypothesisId,
                  rootCausePr=PrRef(id=int(root["id"]), url=str(root.get("url", "")), head=str(root.get("head", "")), base=base),
                  optimizationPr=PrRef(id=int(opt["id"]), url=str(opt.get("url", "")), head=str(opt.get("head", "")), base=base),
                  gate=g)
    hist = _list(hc, "prHistory") + [pair]
    return Result("ready", {"prHistory": [p.model_dump(mode="json") for p in hist]},
                  note=f"root cause #{root['id']} ↔ optimization #{opt['id']} (head {opt.get('head')})",
                  decision={"rootCausePr": root["id"], "optimizationPr": opt["id"], "candidateHead": c.head,
                            "reconciled": [k for k, v in (("root", root), ("optimization", opt)) if v.get("_how") == "reconciled"]},
                  artifacts=[{"kind": "pr", "ref": f"{repo}#{root['id']}", "url": root.get("url"), "data": {"role": "root_cause"}},
                             {"kind": "pr", "ref": f"{repo}#{opt['id']}", "url": opt.get("url"), "data": {"role": "optimization",
                                                                                                       "head": c.head}}])


# --------------------------------------------------------------------------- the merge wait
def merge_correlation(hc) -> dict[str, Any]:
    hist = _list(hc, "prHistory")
    last = hist[-1] if hist else None
    return {"repository": hc.inputs["repository"], "targetBranch": hc.inputs["targetBranch"],
            "optimizationPrId": last.optimizationPr.id if last else None}


async def resolve_merge(hc, payload: dict[str, Any]) -> Result | None:
    """The merge as GitHub has it (the adapter is the source of truth, not the event): None keeps waiting."""
    hist = _list(hc, "prHistory")
    pair = hist[-1]
    pr = await hc.adapters.github.get_pr(hc.inputs["repository"], pair.optimizationPr.id)
    if pr.get("state") != "merged" or pr.get("base") != hc.inputs["targetBranch"]:
        hc.decisions["note"] = f"GitHub does not show #{pair.optimizationPr.id} merged into {hc.inputs['targetBranch']}"
        return None
    merged = str(pr.get("mergedCommit") or "")
    if not merged:
        hc.decisions["note"] = "the merge has no merged commit"
        return None
    if any(p.mergedCommit == merged and p.status == "merged" for p in hist[:-1]):
        hc.decisions["note"] = f"{merged} already advanced this run"
        return None
    head = str(pr.get("head") or "")
    g = pair.gate
    decision = {"pr": pair.optimizationPr.id, "head": head, "mergedCommit": merged, "gatedHead": g.candidateHead}
    if g.decision != "accepted" or head != g.candidateHead:
        pair.status, pair.mergedCommit = "unvalidated", merged
        return Result("unvalidated", {"prHistory": [p.model_dump(mode="json") for p in hist]}, decision=decision,
                      note=f"#{pair.optimizationPr.id} merged head {head}, but the gate accepted {g.candidateHead}")
    pair.status, pair.mergedCommit = "merged", merged
    return Result("merged", {"prHistory": [p.model_dump(mode="json") for p in hist]}, decision=decision,
                  note=f"#{pair.optimizationPr.id} merged as {merged}")


# --------------------------------------------------------------------------- promotion
async def verify_and_promote(hc) -> Result:
    hist = _list(hc, "prHistory")
    pair = hist[-1]
    cur: Baseline = hc.get("currentBaseline")
    init: Baseline = hc.get("initialBaseline")
    merged = pair.mergedCommit or ""
    th = hc.inputs["thresholds"]
    direction = hc.inputs["target"]["direction"]
    try:
        res = await _measure(hc, merged)
        corr = await hc.adapters.bench.correctness(hc.inputs["repository"], merged)
    except MeasurementError as exc:
        return Result("blocked", note=f"post-merge verification of {merged} failed: {exc}",
                      decision={"mergedCommit": merged, "keptBaseline": cur.commit, "error": str(exc)})
    by = {r.workload: r for r in res}
    guards = {w["id"]: -improvement(direction, cur.median(w["id"]), by[w["id"]].median)  # type: ignore[arg-type]
              for w in hc.inputs["workloads"]["guard"]}
    problems = [] if corr.get("passed") else ["correctness failed"]
    problems += [f"guard {w} {v:+.3f}%" for w, v in guards.items() if not v <= th["maxRegressionPct"]]
    if problems:
        return Result("blocked", note=f"post-merge verification of {merged}: " + ", ".join(problems),
                      decision={"mergedCommit": merged, "keptBaseline": cur.commit, "problems": problems})
    new = _baseline(hc, merged, res)
    t0 = _target_ids(hc)[0]
    d_prev = improvement(direction, cur.median(t0), new.median(t0))  # type: ignore[arg-type]
    d_init = improvement(direction, init.median(t0), new.median(t0))  # type: ignore[arg-type]
    ms = _list(hc, "measurements") + [RoundMeasurement(round=hc.iteration, kind="merged", commit=merged, results=res,
                                                       deltaVsPrevPct=d_prev, deltaVsInitialPct=d_init)]
    hyps = _list(hc, "hypotheses")
    for h in hyps:
        if h.id == pair.hypothesisId and h.baselineCommit == cur.commit:
            h.status = "merged"
    updates = {"currentBaseline": new.model_dump(mode="json"), "measurements": [m.model_dump(mode="json") for m in ms],
               "hypotheses": [h.model_dump(mode="json") for h in hyps]}
    decision = {"promoted": merged, "previous": cur.commit, "median": new.median(t0), "deltaVsPrevPct": round(d_prev, 4),
                "deltaVsInitialPct": round(d_init, 4)}
    arts = [{"kind": "measurement", "ref": r.artifact, "data": {"commit": merged, "workload": r.workload, "median": r.median}}
            for r in res]
    note = f"promoted {merged} ({new.median(t0)} {new.unit}; {d_prev:.2f}% vs {cur.commit}, {d_init:.2f}% vs {init.commit})"
    return Result("target_met" if _met(hc, new) else "continue", updates, note=note, decision=decision, artifacts=arts)


# --------------------------------------------------------------------------- result
async def result(hc) -> Result:
    cur: Baseline | None = hc.get("currentBaseline")
    init: Baseline | None = hc.get("initialBaseline")
    t0 = _target_ids(hc)[0]
    red = improvement(hc.inputs["target"]["direction"], init.median(t0), cur.median(t0)) if cur and init else None  # type: ignore[arg-type]
    out = {
        "lastVerifiedBaseline": cur.model_dump(mode="json") if cur else None,
        "initialBaseline": {"commit": init.commit, "median": init.median(t0)} if init else None,
        "finalMedian": cur.median(t0) if cur else None,
        "unit": hc.inputs["target"]["unit"],
        "reductionVsInitialPct": round(red, 4) if red is not None else None,
        "rounds": [{"round": m.round, "commit": m.commit, "median": next((r.median for r in m.results if r.workload == t0), None),
                    "deltaVsPrevPct": m.deltaVsPrevPct, "deltaVsInitialPct": m.deltaVsInitialPct}
                   for m in _list(hc, "measurements") if m.kind == "merged"],
        "prPairs": [p.model_dump(mode="json") for p in _list(hc, "prHistory")],
        "hypotheses": [{"id": h.id, "baselineCommit": h.baselineCommit, "status": h.status, "reason": h.reason}
                       for h in _list(hc, "hypotheses")],
        "remainingCandidates": v_candidates(hc),
        "iteration": hc.iteration,
    }
    return Result(hc.run.exit_reason or "target_met", output=out,
                  note=f"last verified baseline {cur.commit if cur else '?'}" + (f" ({red:.2f}% vs {init.commit})" if red is not None else ""))  # type: ignore[union-attr]


ENGINEER = Role("perf.engineer", "Performance Engineer",
                "You analyze the current baseline's profile and build one candidate change per round.",
                "perf-experiment", 1, ("skills.load", "perf.read_artifact", "perf.run_experiment"),
                ("perf:artifacts", "perf:experiments"))
RUN_IN = {"repository": "repository", "targetBranch": "targetBranch", "device": "device", "target": "target",
          "workloads": "workloads", "measurement": "measurement", "thresholds": "thresholds"}


def register(r: Registry) -> None:
    r.view(View("candidateSignals", "Signal[]", "Profile signals not yet tried on this baseline and workload.", v_candidates))
    r.view(View("experimentBudget", "Budget", "The experiment budget and what is used.", v_budget))
    r.add(Handler("perf.profile_baseline", "task", "Profile baseline",
                  "Measures the initial baseline once, checks the target, profiles the current baseline.",
                  {**RUN_IN, "baseCommit": "baseCommit", "currentBaseline": "currentBaseline", "initialBaseline": "initialBaseline",
                   "measurements": "measurements"},
                  writes=("initialBaseline", "currentBaseline", "profile", "measurements"), outcomes=("ready", "target_met"),
                  run=profile_baseline, identity="runtime:bench"))
    r.add(Handler("perf.experiment", "agent", "Experiment", "Picks one hypothesis and builds its candidate.",
                  {"target": "target", "thresholds": "thresholds", "currentBaseline": "currentBaseline", "profile": "profile",
                   "candidateSignals": "view:candidateSignals", "budget": "budget", "budgetUsed": "view:experimentBudget",
                   "hypotheses": "hypotheses"},
                  writes=("candidate", "hypotheses"), outcomes=("candidate", "no_candidate"), role=ENGINEER, output=ExperimentOut,
                  run=experiment_run, check=experiment_check, precheck=experiment_precheck))
    r.add(Handler("perf.validate_candidate", "task", "Candidate gate",
                  "Measures the candidate under the pinned configuration; one gate decision.",
                  {**RUN_IN, "candidate": "candidate", "currentBaseline": "currentBaseline", "hypotheses": "hypotheses",
                   "measurements": "measurements"},
                  writes=("gate", "hypotheses", "measurements"), outcomes=("accepted", "rejected"), run=validate_candidate,
                  identity="runtime:bench"))
    r.add(Handler("perf.create_linked_prs", "task", "Linked PRs", "Opens the Root Cause PR and the Optimization PR (once).",
                  {**RUN_IN, "candidate": "candidate", "gate": "gate", "currentBaseline": "currentBaseline",
                   "profile": "profile", "prHistory": "prHistory"},
                  writes=("prHistory",), outcomes=("ready",), run=create_linked_prs, identity="runtime:github",
                  external=("github.create_pr",)))
    r.add(Handler("perf.wait_for_merge", "wait", "Wait for merge",
                  "Resumes on an authorized merge of the Optimization PR (confirmed with GitHub) or times out.",
                  {**RUN_IN, "prHistory": "prHistory"}, writes=("prHistory",), outcomes=("merged", "unvalidated", "timeout"),
                  event=EventSpec(MERGED, ("repository", "targetBranch", "optimizationPrId"),
                                  ("repository", "optimizationPrId", "mergedCommit")),
                  correlate=merge_correlation, resolve=resolve_merge, identity="runtime:github"))
    r.add(Handler("perf.verify_and_promote", "task", "Verify and promote",
                  "Measures the merged commit; promotes it atomically to the current baseline.",
                  {**RUN_IN, "prHistory": "prHistory", "currentBaseline": "currentBaseline", "initialBaseline": "initialBaseline",
                   "measurements": "measurements", "hypotheses": "hypotheses"},
                  writes=("currentBaseline", "measurements", "hypotheses"), outcomes=("continue", "target_met", "blocked"),
                  run=verify_and_promote, identity="runtime:bench"))
    r.add(Handler("perf.result", "end", "Result", "The last verified baseline, the rounds, PRs and hypotheses.",
                  {**RUN_IN, "currentBaseline": "currentBaseline", "initialBaseline": "initialBaseline", "prHistory": "prHistory",
                   "hypotheses": "hypotheses", "measurements": "measurements"},
                  statuses={"target_met": "completed", "no_candidate": "partial", "budget_exhausted": "partial",
                            "merge_timeout": "blocked", "unvalidated_merge": "blocked",
                            "post_merge_verification_failed": "blocked"},
                  run=result))
