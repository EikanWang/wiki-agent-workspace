"""The kernel performance optimization handlers of registry release `reference@4` (Agent_Workflow_Implementation_
Requirements_v4.md §6): profile → propose → select → experiment → validate → create_prs → wait_merge → promote.

The analyst (`perf.propose`) and the implementation agent (`perf.implement`) only supply judgments and a patch; the
deterministic tasks own every decision: the plan inventory and the slot reservation (`select_plan`), the acceptance
gate (`validate_candidate`, §6.2.1, exact rational arithmetic), the linked PR pair (`create_linked_prs`, one durable
intent per write), the merge proof (`wait_for_merge`, §6.2.2) and the post-merge verification and promotion
(`verify_and_promote`). Engine-owned records (slot reservations, promotions, deadlines) live in the run ledger.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
from fractions import Fraction
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, ConfigDict, Field, model_validator

from .adapters import InvalidOutput, TransientError
from .definition import find_node
from .engine import Fail
from .fields import Closed, FieldSpec
from .fields4 import Finding4, f4
from .isolation import Tool, register_tool
from .registry import EventSpec, Handler, Registry, Result, Role

EVENT = "pull_request.state_changed"
Id = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:#/@-]*$")]
Text = Annotated[str, Field(min_length=1, max_length=4000)]
Param = str | int | float | bool
LATENCY_UNITS = ("ns", "us", "ms", "s")


# --------------------------------------------------------------------------- run inputs
class Repo4(Closed):
    """The repository the run optimizes: the immutable provider identity plus the display name and target branch."""

    providerAccount: Id
    repositoryId: Id
    name: Text
    branch: Id


class Workload4(Closed):
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)

    id: Id
    class_: Literal["target", "guard"] = Field(alias="class")
    metric: Annotated[str, Field(min_length=1, max_length=80)]
    unit: Annotated[str, Field(min_length=1, max_length=20)]
    direction: Literal["lower", "higher"]
    aggregation: Literal["median", "mean", "min", "max"] = "median"
    # percent: the minimum improvement of a target, the maximum regression of a guard (inclusive)
    threshold: float = Field(ge=0, le=100)
    goal: float | None = Field(default=None, gt=0)  # targets: the absolute goal
    params: dict[str, Param] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> "Workload4":
        if self.class_ == "target" and self.goal is None:
            raise ValueError(f"target workload {self.id} needs an absolute goal")
        if self.unit in LATENCY_UNITS and self.direction != "lower":
            raise ValueError(f"workload {self.id}: a {self.unit} metric is lower-is-better")
        return self


def _workload_set(ws: list[Workload4]) -> list[Workload4]:
    ids = [w.id for w in ws]
    if len(set(ids)) != len(ids):
        raise ValueError("workload ids must be unique")
    if not any(w.class_ == "target" for w in ws):
        raise ValueError("at least one target workload is required")
    return ws


Workloads4 = Annotated[list[Workload4], AfterValidator(_workload_set)]


class MeasureConfig4(Closed):
    configId: Id
    device: Id
    samples: int = Field(ge=1, le=100)
    settings: dict[str, str] = Field(default_factory=dict)  # driver / runtime / build settings


# --------------------------------------------------------------------------- measurements and baselines
class WorkloadResult4(Closed):
    samples: list[float] = Field(min_length=1)
    value: str  # the aggregated value, exact (decimal or n/d)


class Correctness4(Closed):
    passed: bool
    suites: list[str] = Field(default_factory=list)


class Hotspot4(Closed):
    id: Id
    kind: Annotated[str, Field(min_length=1, max_length=80)]
    timeUs: float = Field(ge=0)
    sharePct: float = Field(ge=0, le=100)
    location: Annotated[str, Field(min_length=1, max_length=400)]


class Measurement4(Closed):
    """One job record: every sample set is bound to its workload, configuration, phase and measured commit."""

    measurementId: Id
    phase: Literal["baseline", "candidate", "merge", "profile"]
    commit: Id
    configId: Id
    configDigest: str
    device: Id
    settings: dict[str, str] = Field(default_factory=dict)
    workloads: dict[str, WorkloadResult4] = Field(default_factory=dict)
    correctness: Correctness4 | None = None
    hotspots: list[Hotspot4] = Field(default_factory=list)
    artifact: str | None = None
    iteration: int = 0
    op: str = ""


class Baseline4(Closed):
    commit: Id
    providerAccount: Id
    repositoryId: Id
    repository: Text
    branch: Id
    device: Id
    configId: Id
    configDigest: str
    settings: dict[str, str] = Field(default_factory=dict)
    workloads: list[dict[str, Any]] = Field(default_factory=list)  # id, class, metric, unit, direction, params
    measurementId: Id
    values: dict[str, str]
    artifact: str | None = None
    source: Literal["input", "promotion"]
    promotedFrom: str | None = None
    pr: str | None = None
    deltaVsPreceding: dict[str, str] = Field(default_factory=dict)  # improvement %, exact
    deltaVsInitial: dict[str, str] = Field(default_factory=dict)
    iteration: int = 0


class Profile4(Closed):
    profileId: Id
    baselineCommit: Id
    artifact: str
    source: str  # the scoped source snapshot of the baseline (an artifact)
    hotspots: list[Hotspot4] = Field(default_factory=list)


# --------------------------------------------------------------------------- plans
class PlanScope4(Closed):
    baselineCommit: Id
    workloadSet: list[str]
    configDigest: str


class Replacement4(Closed):
    reason: Text
    evidence: Id  # a reference into the current profile


class PlanProposal4(Closed):
    id: Id
    title: Annotated[str, Field(min_length=1, max_length=200)]
    evidence: list[Id] = Field(min_length=1, max_length=20)  # <profileId>/<hotspot id> of the current profile
    feasibility: Literal["feasible", "infeasible"]
    rationale: Text
    predicted: dict[str, float]  # predicted improvement % per target workload
    recoverableUs: float = Field(ge=0)
    transformation: Annotated[str, Field(min_length=1, max_length=400)]
    locations: list[Annotated[str, Field(min_length=1, max_length=400)]] = Field(min_length=1, max_length=20)
    parameters: dict[str, Param] = Field(default_factory=dict)
    replaces: Replacement4 | None = None  # an explicit replacement of a retained plan's estimate or feasibility


class Proposals4(Closed):
    """The pending handoff propose → select, bound to its producer operation and consumed once."""

    producerOp: str
    baselineCommit: Id
    profileId: Id
    plans: list[PlanProposal4] = Field(default_factory=list)
    coverage: Text
    explanation: str | None = None


class PlanRevision4(Closed):
    field: str
    previous: Any
    evidence: str
    reason: str
    iteration: int


class Plan4(Closed):
    planId: Id
    aliases: list[str] = Field(default_factory=list)
    scope: PlanScope4
    identity: str  # sha256 of the canonical transformation, normalized locations and parameters
    title: str
    transformation: str
    locations: list[str]
    parameters: dict[str, Param] = Field(default_factory=dict)
    predicted: dict[str, float]
    recoverableUs: float
    feasibility: Literal["feasible", "infeasible"]
    rationale: str
    evidence: list[str] = Field(default_factory=list)
    status: Literal["open", "selected", "accepted", "rejected", "promoted", "ineligible"] = "open"
    disposition: str | None = None
    reservationId: str | None = None
    history: list[PlanRevision4] = Field(default_factory=list)
    firstSeen: int = 0
    lastProposed: int = 0


class Candidate4(Closed):
    reservationId: Id
    planId: Id
    identity: str
    scope: PlanScope4
    base: Id
    title: str
    snapshot: str | None = None
    patch: str | None = None
    head: str | None = None
    branch: str | None = None
    status: Literal["selected", "patched", "validated", "revalidating"] = "selected"
    measurementId: str | None = None
    validationId: str | None = None
    iteration: int = 0


class GateResult4(Closed):
    workload: str
    workloadClass: Literal["target", "guard"]
    direction: Literal["lower", "higher"]
    baseline: str
    candidate: str
    improvementPct: str  # exact, unrounded (negative = regression)
    approxPct: float
    threshold: float
    passed: bool


class Validation4(Closed):
    validationId: Id
    kind: Literal["initial", "revalidation"]
    iteration: int
    op: str
    planId: Id
    reservationId: Id
    providerAccount: Id
    repositoryId: Id
    targetBranch: Id
    baseCommit: Id
    head: Id
    configDigest: str
    workloadSet: list[str]
    measurementId: Id
    baselineMeasurementId: Id
    decision: Literal["accepted", "rejected"]
    reasons: list[str] = Field(default_factory=list)
    correctness: bool
    results: list[GateResult4] = Field(default_factory=list)
    checkSeq: int | None = None
    checkId: str | None = None
    pairId: str | None = None


class PrRef4(Closed):
    id: Id
    url: str


class PrPair4(Closed):
    pairId: Id
    round: int
    iteration: int
    providerAccount: Id
    repositoryId: Id
    repository: Text  # the display name when the pair was created
    targetBranch: Id  # the validated target (observed attributes are kept separately)
    baseCommit: Id
    head: Id  # the head the run tracks (a replacement head until it is revalidated)
    validatedHead: str | None = None
    validationId: str | None = None
    planId: Id
    reservationId: Id
    rootCausePr: PrRef4
    optimizationPr: PrRef4
    linkId: str | None = None
    state: Literal["open", "merged", "closed", "promoted", "ineligible"] = "open"
    disposition: str | None = None
    mergedCommit: str | None = None
    mergeSeq: int | None = None
    observed: dict[str, Any] | None = None
    checks: list[dict[str, Any]] = Field(default_factory=list)  # the required checks this run posted on the PR
    promotion: dict[str, Any] | None = None  # the promoted baseline: commit, measurement, deltas (exact)


# --------------------------------------------------------------------------- the fields
H_PROFILE, H_PROPOSE, H_SELECT, H_IMPLEMENT = ("perf.profile_baseline", "perf.propose", "perf.select_plan",
                                               "perf.implement_plan")
H_VALIDATE, H_PRS, H_WAIT, H_PROMOTE, H_RESULT = ("perf.validate_candidate", "perf.create_linked_prs",
                                                  "perf.wait_for_merge", "perf.verify_and_promote", "perf.result")

FIELDS: dict[str, FieldSpec] = {f.name: f for f in (
    f4("repository", Repo4, "Repository", "Provider account, stable repository id, display name and target branch.",
       input=True),
    f4("workloads", Workloads4, "Workload[]", "Target and guard workloads: metric, unit, direction, aggregation, "
       "threshold and (targets) the absolute goal.", input=True),
    f4("measurementConfig", MeasureConfig4, "MeasurementConfig", "The pinned device, samples per workload and "
       "driver / runtime / build settings.", input=True),
    f4("baselineCommit", Id, "Commit", "The initial baseline commit (verified by the first profiling).", input=True),
    f4("experimentSlots", Annotated[int, Field(ge=0, le=100)], "Integer", "Experiment slots of the run.", input=True),
    f4("initialBaseline", Baseline4 | None, "Baseline", "The pinned initial baseline (set once).",
       writers=(H_PROFILE,)),
    f4("currentBaseline", Baseline4 | None, "Baseline", "The last verified baseline.",
       writers=(H_PROFILE, H_PROMOTE)),
    f4("measurements", list[Measurement4], "Measurement[]", "Every job record of the run, profiles included.",
       init=[], writers=(H_PROFILE, H_VALIDATE, H_PROMOTE)),
    f4("profile", Profile4 | None, "Profile", "The current profile of the current baseline (iteration-local).",
       writers=(H_PROFILE,)),
    f4("proposals", Proposals4 | None, "Proposals", "Staged plan proposals, bound to their producer operation.",
       readers=(H_SELECT,), writers=(H_PROPOSE, H_SELECT)),
    f4("hypotheses", list[Plan4], "Plan[]", "The plan inventory per baseline scope, with dispositions.", init=[],
       writers=(H_SELECT, H_VALIDATE, H_PROMOTE)),
    f4("candidate", Candidate4 | None, "Candidate", "The selected plan, its patch and candidate head.",
       writers=(H_SELECT, H_IMPLEMENT, H_VALIDATE, H_WAIT, H_PROMOTE)),
    f4("validationHistory", list[Validation4], "Validation[]", "Every gate decision of the run.", init=[],
       writers=(H_VALIDATE,)),
    f4("activePr", PrPair4 | None, "PrPair", "The active linked PR pair.",
       writers=(H_PRS, H_VALIDATE, H_WAIT, H_PROMOTE)),
    f4("prHistory", list[PrPair4], "PrPair[]", "Every PR pair of the run and its disposition.", init=[],
       writers=(H_PRS, H_VALIDATE, H_WAIT, H_PROMOTE)),
)}


# --------------------------------------------------------------------------- exact arithmetic (§6.1, §6.2.1)
def q(v: Any) -> Fraction:
    """An exact rational of a decimal fixture input (no binary rounding)."""
    if isinstance(v, Fraction):
        return v
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise ValueError(f"not a number: {v!r}")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValueError(f"not finite: {v!r}")
    return Fraction(str(v))


def fmt(x: Fraction) -> str:
    """An exact rendering: a terminating decimal, else n/d."""
    d = x.denominator
    k = 0
    while d % 2 == 0 or d % 5 == 0:
        d //= 2 if d % 2 == 0 else 5
        k += 1
    if d != 1:
        return f"{x.numerator}/{x.denominator}"
    s = x.numerator * 10 ** k // x.denominator
    sign = "-" if s < 0 else ""
    s = abs(s)
    if k == 0:
        return f"{sign}{s}"
    digits = str(s).rjust(k + 1, "0")
    return f"{sign}{digits[:-k]}.{digits[-k:]}".rstrip("0").rstrip(".")


def aggregate(rule: str, samples: list[Any]) -> Fraction:
    xs = [q(s) for s in samples]
    if not xs or any(x <= 0 for x in xs):
        raise ValueError("samples must be finite positive numbers")
    if rule == "median":
        return Fraction(statistics.median(xs))
    if rule == "mean":
        return sum(xs, Fraction(0)) / len(xs)
    return min(xs) if rule == "min" else max(xs)


def improvement(direction: str, base: Fraction, cand: Fraction) -> Fraction:
    """100 × (baseline − candidate) / baseline for lower-is-better, signs reversed for higher-is-better."""
    if base <= 0:
        raise ValueError("invalid baseline denominator")
    return 100 * ((base - cand) if direction == "lower" else (cand - base)) / base


def passes(w: Workload4, base: Fraction, cand: Fraction) -> bool:
    """The class threshold by exact cross multiplication (inclusive): a target improves by at least it, a guard
    regresses by at most it."""
    if base <= 0:
        raise ValueError("invalid baseline denominator")
    gain = (base - cand) if w.direction == "lower" else (cand - base)
    thr = q(w.threshold)
    if w.class_ == "target":
        return 100 * gain >= thr * base
    return 100 * (-gain) <= thr * base


def meets_goal(w: Workload4, value: Fraction) -> bool:
    assert w.goal is not None
    return value <= q(w.goal) if w.direction == "lower" else value >= q(w.goal)


def gate(ws: list[Workload4], base: dict[str, str], cand: dict[str, str], correct: bool) -> tuple[bool, list[str], list[dict[str, Any]]]:
    """The deterministic acceptance gate: correctness, every target at least its minimum improvement, every guard at
    most its regression limit. (passed, reason codes, per-workload unrounded results)."""
    reasons: list[str] = [] if correct else ["CORRECTNESS_FAILED"]
    results = []
    for w in ws:
        b, c = q(base[w.id]), q(cand[w.id])
        imp = improvement(w.direction, b, c)
        ok = passes(w, b, c)
        if not ok:
            reasons.append(("INSUFFICIENT_IMPROVEMENT" if w.class_ == "target" else "GUARD_REGRESSION") + f":{w.id}")
        results.append({"workload": w.id, "workloadClass": w.class_, "direction": w.direction, "baseline": fmt(b),
                        "candidate": fmt(c), "improvementPct": fmt(imp), "approxPct": float(imp),
                        "threshold": w.threshold, "passed": ok})
    return not reasons, reasons, results


def config_digest(inputs: dict[str, Any]) -> str:
    blob = json.dumps({"config": inputs["measurementConfig"], "workloads": inputs["workloads"]}, sort_keys=True,
                      separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


def plan_identity(transformation: str, locations: list[str], parameters: dict[str, Any]) -> str:
    """The plan's identity within a scope: canonical JSON of transformation, normalized locations and parameters
    (labels and prose excluded)."""
    norm = sorted({" ".join(loc.split()) for loc in locations})
    blob = json.dumps({"transformation": " ".join(transformation.split()), "locations": norm, "parameters": parameters},
                      sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(blob.encode()).hexdigest()


# --------------------------------------------------------------------------- shared helpers
class _Bad(Exception):
    """A complete job record that does not bind to what was requested (phase, commit, configuration, workloads)."""


def _ws(hc: Any) -> list[Workload4]:
    return [Workload4.model_validate(w) for w in hc.param("workloads")]


def _repo(hc: Any) -> Repo4:
    return Repo4.model_validate(hc.param("repository"))


def _cfg(hc: Any) -> MeasureConfig4:
    return MeasureConfig4.model_validate(hc.param("measurementConfig"))


def _digest(hc: Any) -> str:
    return config_digest({"measurementConfig": hc.param("measurementConfig"), "workloads": hc.param("workloads")})


def _wset(ws: list[Workload4]) -> list[str]:
    return sorted(w.id for w in ws)


def _scope(hc: Any, commit: str) -> dict[str, Any]:
    return {"baselineCommit": commit, "workloadSet": _wset(_ws(hc)), "configDigest": _digest(hc)}


def _wl_desc(ws: list[Workload4]) -> list[dict[str, Any]]:
    return [w.model_dump(mode="json", by_alias=True) for w in ws]


def _bench(hc: Any) -> Any:
    if hc.adapters.bench is None:
        raise Fail("adapter_missing", "no profiling / benchmark job adapter is configured")
    return hc.adapters.bench


def _gh(hc: Any) -> Any:
    if hc.adapters.github is None:
        raise Fail("adapter_missing", "no GitHub PR adapter is configured")
    return hc.adapters.github


def _values(m: dict[str, Any]) -> dict[str, str]:
    return {k: v["value"] for k, v in m["workloads"].items()}


def _goals_met(ws: list[Workload4], values: dict[str, str]) -> bool:
    return all(meets_goal(w, q(values[w.id])) for w in ws if w.class_ == "target")


def _replace_pair(prs: list[dict[str, Any]], pair: dict[str, Any]) -> list[dict[str, Any]]:
    return [pair if p["pairId"] == pair["pairId"] else p for p in prs]


def _plan_of(plans: list[dict[str, Any]], cand: dict[str, Any] | None) -> dict[str, Any] | None:
    if cand is None:
        return None
    return next((p for p in plans if p["identity"] == cand["identity"] and p["scope"] == cand["scope"]), None)


def _dkey(pair: dict[str, Any]) -> str:
    return f"pr:{pair['providerAccount']}:{pair['repositoryId']}:{pair['optimizationPr']['id']}"


def _promo_key(account: str, repo_id: str, merged: str | None) -> str:
    return f"{account}:{repo_id}:{merged}"


def _elapsed(hc: Any, pair: dict[str, Any]) -> bool:
    dl = (hc.ledger.get("deadlines") or {}).get(_dkey(pair))
    return dl is not None and hc.now() > dl


def _finding(hc: Any, findings: list[dict[str, Any]], type_: str, evidence: list[str], condition: str,
             scope: list[str]) -> dict[str, Any]:
    return Finding4(findingId=f"F{len(findings) + 1}", type=type_, evidence=evidence, scope=scope, condition=condition,
                    iteration=hc.iteration).model_dump(mode="json")


def _reason_type(reasons: list[str]) -> str:
    first = reasons[0].split(":", 1)[0] if reasons else "CANDIDATE_REJECTED"
    return first if first in ("CORRECTNESS_FAILED", "INSUFFICIENT_IMPROVEMENT", "GUARD_REGRESSION") else "CANDIDATE_REJECTED"


async def _measure(hc: Any, phase: str, commit: str, key: str) -> dict[str, Any]:
    """One trusted measurement job, bound to what was asked: raises TransientError (retried) or _Bad."""
    repo, ws, cfg = _repo(hc), _ws(hc), _cfg(hc)
    rec = await _bench(hc).run_job({
        "phase": phase, "providerAccount": repo.providerAccount, "repositoryId": repo.repositoryId, "commit": commit,
        "configId": cfg.configId, "device": cfg.device, "settings": dict(cfg.settings), "samples": cfg.samples,
        "workloads": _wl_desc(ws), "correctness": phase in ("candidate", "merge"), "key": key})
    if not isinstance(rec, dict):
        raise _Bad("the job returned no record")
    for k, want in (("phase", phase), ("commit", commit), ("configId", cfg.configId), ("device", cfg.device)):
        if rec.get(k) != want:
            raise _Bad(f"{k} is {rec.get(k)!r}, expected {want!r}")
    if (rec.get("settings") or {}) != dict(cfg.settings):
        raise _Bad("the driver / runtime / build settings do not match the pinned configuration")
    mid = rec.get("measurementId")
    if not isinstance(mid, str) or not mid:
        raise _Bad("the record has no measurement id")
    if mid in {m["measurementId"] for m in hc.param("measurements") or []}:
        raise _Bad(f"measurement {mid} is already recorded (a substitution across phases or commits)")
    got = rec.get("workloads")
    if not isinstance(got, dict) or set(got) != {w.id for w in ws}:
        raise _Bad("the record does not hold exactly the configured target and guard workloads")
    out: dict[str, Any] = {}
    for w in ws:
        s = got[w.id].get("samples") if isinstance(got[w.id], dict) else None
        if not isinstance(s, list) or len(s) != cfg.samples:
            raise _Bad(f"{w.id}: {cfg.samples} samples expected")
        try:
            out[w.id] = {"samples": s, "value": fmt(aggregate(w.aggregation, s))}
        except ValueError as exc:
            raise _Bad(f"{w.id}: {exc}")
    corr = rec.get("correctness")
    if phase in ("candidate", "merge"):
        try:
            corr = Correctness4.model_validate(corr).model_dump(mode="json")
        except Exception:
            raise _Bad("the record has no correctness result")
    else:
        corr = None
    return Measurement4(measurementId=mid, phase=phase, commit=commit, configId=cfg.configId, configDigest=_digest(hc),  # type: ignore[arg-type]
                        device=cfg.device, settings=dict(cfg.settings), workloads=out, correctness=corr,
                        artifact=rec.get("artifact"), iteration=hc.iteration, op=hc.op_id).model_dump(mode="json")


def _baseline(hc: Any, m: dict[str, Any], source: str, **kw: Any) -> dict[str, Any]:
    repo, cfg, ws = _repo(hc), _cfg(hc), _ws(hc)
    return Baseline4(commit=m["commit"], providerAccount=repo.providerAccount, repositoryId=repo.repositoryId,
                     repository=repo.name, branch=repo.branch, device=cfg.device, configId=cfg.configId,
                     configDigest=m["configDigest"], settings=dict(cfg.settings), workloads=_wl_desc(ws),
                     measurementId=m["measurementId"], values=_values(m), artifact=m.get("artifact"), source=source,  # type: ignore[arg-type]
                     iteration=hc.iteration, **kw).model_dump(mode="json")


# --------------------------------------------------------------------------- profile
async def profile_baseline(hc: Any) -> Result:
    """Verify the pinned baseline, check for branch drift, then the goal, then the remaining slots; else profile."""
    repo, ws, cfg, digest = _repo(hc), _ws(hc), _cfg(hc), _digest(hc)
    cur, init = hc.param("currentBaseline"), hc.param("initialBaseline")
    meas = list(hc.param("measurements") or [])
    updates: dict[str, Any] = {}
    if cur is None:
        commit = hc.param("baselineCommit")
        try:
            m = await _measure(hc, "baseline", commit, f"{hc.op_id}#baseline")
        except _Bad as exc:
            raise Fail("invalid_measurement", f"baseline {commit}: {exc}")
        cur = init = _baseline(hc, m, "input")
        meas.append(m)
        updates = {"initialBaseline": init, "currentBaseline": cur, "measurements": meas}
    elif init is None or cur["configDigest"] != digest or init["configDigest"] != digest:
        raise Fail("invalid_measurement", "the verified baseline was not measured under the pinned configuration")
    ids: dict[str, Any] = {"baseline": cur["commit"]}
    head = await _gh(hc).branch_head(repo.providerAccount, repo.repositoryId, repo.branch)
    if head != cur["commit"]:
        return Result("base_changed", updates, note=f"{repo.branch} is at {head}, not the verified baseline {cur['commit']}",
                      decision={"branchHead": head, "ids": ids | {"branchHead": head}})
    if _goals_met(ws, cur["values"]):
        return Result("target_met", updates, note=f"the verified baseline {cur['commit']} meets every target goal",
                      decision={"values": cur["values"], "ids": ids})
    slots = int(hc.param("experimentSlots"))
    reserved = len(hc.ledger.get("reservations") or {})
    if slots - reserved <= 0:
        return Result("budget_empty", updates, note=f"no experiment slot left ({reserved} of {slots} reserved)",
                      decision={"slots": slots, "reserved": reserved, "ids": ids})
    p = await _bench(hc).profile_job({"providerAccount": repo.providerAccount, "repositoryId": repo.repositoryId,
                                      "commit": cur["commit"], "configId": cfg.configId, "device": cfg.device,
                                      "workloads": _wl_desc(ws), "key": f"{hc.op_id}#profile"})
    try:
        if p.get("commit") != cur["commit"]:
            raise ValueError(f"the profile is of {p.get('commit')!r}")
        prof = Profile4(profileId=p["profileId"], baselineCommit=cur["commit"], artifact=p["artifact"], source=p["source"],
                        hotspots=p.get("hotspots") or []).model_dump(mode="json")
    except Exception as exc:
        raise Fail("invalid_measurement", f"profile of {cur['commit']}: {exc}")
    updates["profile"] = prof
    return Result("ready", updates, note=f"profiled {cur['commit']} ({len(prof['hotspots'])} hotspots, "
                  f"{slots - reserved} slots left)", decision={"remainingSlots": slots - reserved,
                                                            "ids": ids | {"profile": prof["profileId"]}})


# --------------------------------------------------------------------------- propose (the analyst)
class ProposeOut(Closed):
    plans: list[PlanProposal4] = Field(default_factory=list, max_length=20)
    coverage: Text  # what was searched (hotspots, locations): a finite search cannot certify global optimality
    explanation: str | None = Field(default=None, max_length=4000)  # required for an empty list


def _profile_refs(prof: dict[str, Any] | None) -> set[str]:
    return {f"{prof['profileId']}/{h['id']}" for h in prof["hotspots"]} if prof else set()


def _project_propose(hc: Any, ports: dict[str, Any]) -> dict[str, Any]:
    prof, base, ws = ports.get("profile"), ports.get("currentBaseline"), _ws(hc)
    scope = _scope(hc, base["commit"]) if base else None
    inv = [{"planId": p["planId"], "aliases": p["aliases"], "title": p["title"], "status": p["status"],
            "feasibility": p["feasibility"], "predicted": p["predicted"], "recoverableUs": p["recoverableUs"],
            "transformation": p["transformation"], "locations": p["locations"], "parameters": p["parameters"]}
           for p in ports.get("hypotheses") or [] if p["scope"] == scope]
    findings = [{"findingId": f["findingId"], "type": f["type"], "evidence": f["evidence"], "condition": f["condition"],
                 "status": f["status"]} for f in ports.get("findings") or [] if f["status"] == "open"]
    return {
        "baseline": {"commit": base["commit"], "values": base["values"], "device": base["device"],
                     "configId": base["configId"]} if base else None,
        "workloads": [{"id": w.id, "class": w.class_, "metric": w.metric, "unit": w.unit, "direction": w.direction,
                       "threshold": w.threshold, "goal": w.goal} for w in ws],
        "profile": {"profileId": prof["profileId"], "artifact": prof["artifact"], "hotspots": prof["hotspots"],
                    "sourceSnapshot": {"artifact": prof["source"]}} if prof else None,
        "inventory": inv,
        "findings": findings,
    }


def _check_propose(hc: Any, outcome: str, out: ProposeOut) -> list[str]:
    prof = hc.param("profile")
    refs = _profile_refs(prof)
    targets = {w.id for w in _ws(hc) if w.class_ == "target"}
    problems = []
    if prof is None:
        problems.append("there is no current profile")
    if not out.plans and not (out.explanation or "").strip():
        problems.append("an empty plan list needs an explanation")
    ids = [p.id for p in out.plans]
    if len(set(ids)) != len(ids):
        problems.append("plan ids must be unique in one reply")
    for p in out.plans:
        bad = [e for e in p.evidence if e not in refs]
        if bad:
            problems.append(f"{p.id}: evidence {bad[0]!r} is not a hotspot of the current profile")
        if set(p.predicted) != targets:
            problems.append(f"{p.id}: predict the improvement of every target workload ({', '.join(sorted(targets))})")
        if p.replaces is not None and p.replaces.evidence not in refs:
            problems.append(f"{p.id}: a replacement must reference evidence of the current profile")
    return problems


def _run_propose(hc: Any, outcome: str, out: ProposeOut) -> Result:
    prof, base = hc.param("profile"), hc.param("currentBaseline")
    staged = Proposals4(producerOp=hc.op_id, baselineCommit=base["commit"], profileId=prof["profileId"], plans=out.plans,
                        coverage=out.coverage, explanation=out.explanation)
    return Result("done", {"proposals": staged.model_dump(mode="json")},
                  note=f"{len(out.plans)} plan(s) proposed for {base['commit']}",
                  decision={"coverage": out.coverage, "ids": {"baseline": base["commit"], "profile": prof["profileId"],
                                                             "plans": [p.id for p in out.plans]}})


# --------------------------------------------------------------------------- select (the trusted selection task)
def _same_iteration(hc: Any, op: str, handler: str) -> bool:
    prefix = f"{hc.run.id}:{hc.run.loop or '-'}:{hc.iteration}:"
    if not op.startswith(prefix):
        return False
    try:
        return find_node(hc.run.definition, hc.run.loop, op[len(prefix):]).get("handler") == handler
    except KeyError:
        return False


def select_plan(hc: Any) -> Result:
    props, base, prof = hc.param("proposals"), hc.param("currentBaseline"), hc.param("profile")
    ws = _ws(hc)
    if base is None or prof is None:
        raise Fail("invalid_output", "selection needs the verified baseline and its current profile")
    if props is None or not _same_iteration(hc, props["producerOp"], H_PROPOSE):
        raise Fail("invalid_output", "no proposals of this iteration's analyst to select from")
    if props["baselineCommit"] != base["commit"] or props["profileId"] != prof["profileId"]:
        raise Fail("invalid_output", "the proposals are not bound to the current baseline and profile")
    scope = _scope(hc, base["commit"])
    refs = _profile_refs(prof)
    plans = [dict(p) for p in hc.param("hypotheses") or []]
    current = [p for p in plans if p["scope"] == scope]
    merged: list[dict[str, Any]] = []
    for pp in props["plans"]:
        p = PlanProposal4.model_validate(pp)
        ident = plan_identity(p.transformation, p.locations, p.parameters)
        by_ident = next((x for x in current if x["identity"] == ident), None)
        by_id = next((x for x in current if x["planId"] == p.id or p.id in x["aliases"]), None)
        if by_id is not None and by_id is not by_ident:
            merged.append({"proposal": p.id, "action": "refused", "reason": f"id {p.id} names another plan in this scope"})
            continue
        if by_ident is None:
            plan = Plan4(planId=p.id, scope=PlanScope4(**scope), identity=ident, title=p.title, transformation=p.transformation,
                         locations=p.locations, parameters=p.parameters, predicted=p.predicted,
                         recoverableUs=p.recoverableUs, feasibility=p.feasibility, rationale=p.rationale,
                         evidence=list(p.evidence), firstSeen=hc.iteration, lastProposed=hc.iteration).model_dump(mode="json")
            plans.append(plan)
            current.append(plan)
            merged.append({"proposal": p.id, "action": "added"})
            continue
        if p.id != by_ident["planId"] and p.id not in by_ident["aliases"]:
            by_ident["aliases"] = [*by_ident["aliases"], p.id]
        by_ident["lastProposed"] = hc.iteration
        if by_ident["status"] != "open":
            merged.append({"proposal": p.id, "action": "kept", "plan": by_ident["planId"],
                           "reason": f"already {by_ident['status']} in this scope (final)"})
            continue
        changes = {k: v for k, v in (("predicted", p.predicted), ("recoverableUs", p.recoverableUs),
                                     ("feasibility", p.feasibility)) if by_ident[k] != v}
        if changes and (p.replaces is None or p.replaces.evidence not in refs):
            merged.append({"proposal": p.id, "action": "kept", "plan": by_ident["planId"],
                           "reason": "a changed estimate needs an explicit replacement with current profile evidence"})
            continue
        for k, v in changes.items():
            assert p.replaces is not None
            by_ident["history"] = [*by_ident["history"], {"field": k, "previous": by_ident[k], "evidence": p.replaces.evidence,
                                                         "reason": p.replaces.reason, "iteration": hc.iteration}]
            by_ident[k] = v
        merged.append({"proposal": p.id, "action": "revised" if changes else "unchanged", "plan": by_ident["planId"]})
    targets = [w for w in ws if w.class_ == "target"]

    def why_not(p: dict[str, Any]) -> str | None:
        if p["status"] != "open":
            return p["status"] + (f": {p['disposition']}" if p.get("disposition") else "")
        if p["feasibility"] != "feasible":
            return "infeasible"
        low = [w.id for w in targets if w.id not in p["predicted"] or q(p["predicted"][w.id]) < q(w.threshold)]
        return f"predicted improvement below the minimum for {', '.join(low)}" if low else None

    eligible = sorted((p for p in current if why_not(p) is None), key=lambda p: (-q(p["recoverableUs"]), p["planId"]))
    dispositions = [{"planId": p["planId"], "aliases": p["aliases"], "status": p["status"],
                     "disposition": why_not(p) or "eligible"} for p in current]
    ids: dict[str, Any] = {"baseline": base["commit"], "profile": prof["profileId"]}
    if not eligible:
        return Result("no_candidate", {"hypotheses": plans, "proposals": None, "candidate": None},
                      note=f"no eligible plan for {base['commit']} within the recorded search coverage",
                      decision={"coverage": props["coverage"], "merge": merged, "dispositions": dispositions,
                                "ids": ids | {"plans": []}})
    win = eligible[0]
    reservations = hc.ledger.get("reservations") or {}
    if hc.op_id in reservations:  # a replayed selection returns its reservation
        rid = reservations[hc.op_id]["reservationId"]
    else:
        if len(reservations) >= int(hc.param("experimentSlots")):
            raise Fail("invalid_output", "no experiment slot is left to reserve")
        rid = f"res-{len(reservations) + 1}"
    win.update(status="selected", reservationId=rid, disposition=f"selected in iteration {hc.iteration}")
    for d in dispositions:
        if d["planId"] == win["planId"]:
            d.update(status="selected", disposition=f"selected ({rid})")
    cand = Candidate4(reservationId=rid, planId=win["planId"], identity=win["identity"], scope=PlanScope4(**scope),
                      base=base["commit"], title=win["title"], iteration=hc.iteration).model_dump(mode="json")
    reservation = {"reservationId": rid, "planId": win["planId"], "identity": win["identity"],
                   "baselineCommit": base["commit"], "iteration": hc.iteration, "op": hc.op_id}
    return Result("selected", {"hypotheses": plans, "proposals": None, "candidate": cand},
                  note=f"selected {win['planId']} ({win['recoverableUs']} µs recoverable), reservation {rid}",
                  decision={"coverage": props["coverage"], "merge": merged, "dispositions": dispositions,
                            "ranking": [p["planId"] for p in eligible],
                            "ids": ids | {"plan": win["planId"], "reservation": rid}},
                  ledger={"reservations": {hc.op_id: reservation}})


# --------------------------------------------------------------------------- implement (the implementation agent)
class ImplementOut(Closed):
    reservationId: Id
    planId: Id
    planIdentity: str = Field(min_length=1, max_length=100)
    base: Id
    patch: Id  # the patch reference perf.submit_patch returned


def _project_implement(hc: Any, ports: dict[str, Any]) -> dict[str, Any]:
    cand, prof = ports.get("candidate"), ports.get("profile")
    plan = _plan_of(ports.get("hypotheses") or [], cand)
    return {
        "reservationId": cand["reservationId"] if cand else None,
        "base": cand["base"] if cand else None,
        "plan": {"planId": plan["planId"], "identity": plan["identity"], "title": plan["title"],
                 "transformation": plan["transformation"], "locations": plan["locations"],
                 "parameters": plan["parameters"], "evidence": plan["evidence"]} if plan else None,
        "sourceSnapshot": {"artifact": prof["source"]} if prof else None,
    }


async def _run_implement(hc: Any, outcome: str, out: ImplementOut) -> Result:
    cand = hc.param("candidate")
    if cand is None or cand["status"] != "selected":
        raise InvalidOutput("there is no selected plan to implement")
    want = {"reservationId": cand["reservationId"], "planId": cand["planId"], "planIdentity": cand["identity"],
            "base": cand["base"]}
    for k, v in want.items():
        if getattr(out, k) != v:
            raise InvalidOutput(f"{k} {getattr(out, k)!r} does not match the reserved candidate ({v!r})")
    info = await _bench(hc).patch_info(out.patch)
    if (not info or info.get("runId") != hc.run.id or info.get("op") != hc.op_id
            or info.get("reservationId") != cand["reservationId"] or info.get("base") != cand["base"]):
        raise InvalidOutput(f"patch {out.patch!r} was not submitted for this reservation by this invocation")
    return Result("candidate", {"candidate": dict(cand, patch=out.patch, status="patched")},
                  note=f"patch {out.patch} for {cand['planId']} on {cand['base']}",
                  decision={"ids": {"plan": cand["planId"], "reservation": cand["reservationId"], "patch": out.patch,
                                    "baseline": cand["base"]}})


async def _submit_patch(gw: Any, args: dict[str, Any]) -> Any:
    diff = args.get("diff")
    if not isinstance(diff, str) or not diff.strip() or len(diff) > 200_000:
        gw.decide("perf.submit_patch", args, False, "a patch is a non-empty diff of at most 200000 characters")
    gw.decide("perf.submit_patch", args, True, "the role's patch submission for its reserved plan")
    return await gw.adapters.bench.submit_patch({
        "runId": gw.run_id, "op": gw.op_id, "binding": gw.binding, "attempt": gw.attempt,
        "reservationId": str(args.get("reservationId") or ""), "planId": str(args.get("planId") or ""),
        "base": str(args.get("base") or ""), "diff": diff})


SUBMIT_PATCH = Tool("perf.submit_patch", "Submit the patch that implements the reserved plan on its base commit "
                    "(returns a patch reference; the trusted job adapter builds and measures it).",
                    {"reservationId": "id", "planId": "id", "base": "commit", "diff": "unified diff"}, "perf:patches",
                    run=_submit_patch)


# --------------------------------------------------------------------------- validate (the trusted gate)
def _pr_change(pair: dict[str, Any], pr: dict[str, Any], head: str) -> str | None:
    """How the provider's confirmed PR state departs from the tuple under test (None: open and unchanged)."""
    if pr.get("state") == "merged":
        return "merged"
    if pr.get("state") == "closed":
        return "closed"
    if pr.get("base") != pair["targetBranch"] or pr.get("baseCommit") != pair["baseCommit"]:
        return "base_changed"
    if pr.get("head") != head:
        return "head_changed"
    return None


def _pr_observation(pair: dict[str, Any], pr: dict[str, Any]) -> dict[str, Any]:
    return {"providerAccount": pair["providerAccount"], "repositoryId": pair["repositoryId"],
            "optimizationPrId": pair["optimizationPr"]["id"],
            **{k: pr.get(k) for k in ("state", "base", "baseCommit", "head", "mergedCommit", "mergeSeq")}}


async def _post_check(hc: Any, pair: dict[str, Any], head: str, vid: str) -> dict[str, Any]:
    """The required check on the exact validated tuple (its provider sequence orders it against a merge)."""
    gh, ws = _gh(hc), _ws(hc)
    key = f"{hc.op_id}#check"
    req = {"providerAccount": pair["providerAccount"], "repositoryId": pair["repositoryId"],
           "prId": pair["optimizationPr"]["id"], "head": head, "base": pair["targetBranch"],
           "baseCommit": pair["baseCommit"], "validationId": vid, "configDigest": _digest(hc), "workloadSet": _wset(ws),
           "conclusion": "success", "key": key}
    got = await hc.effect("check", lambda: gh.record_check(req),
                          lambda: gh.find_check(pair["providerAccount"], pair["repositoryId"], key), effect="required check")
    return {"checkId": got["checkId"], "seq": got["seq"], "head": head, "validationId": vid}


async def validate_candidate(hc: Any) -> Result:
    repo, ws, cfg, digest = _repo(hc), _ws(hc), _cfg(hc), _digest(hc)
    cur, cand, active = hc.param("currentBaseline"), hc.param("candidate"), hc.param("activePr")
    hist = list(hc.param("validationHistory") or [])
    meas = list(hc.param("measurements") or [])
    plans = [dict(p) for p in hc.param("hypotheses") or []]
    prs = list(hc.param("prHistory") or [])
    findings = list(hc.param("findings") or [])
    if cur is None or cand is None:
        raise Fail("invalid_output", "there is no candidate to validate")
    reval = active is not None
    if reval and (cand["status"] != "revalidating" or cand.get("head") != active["head"]):
        raise Fail("invalid_output", "the active pair has no replacement head to revalidate")
    if not reval and (cand["status"] != "patched" or not cand.get("patch")):
        raise Fail("invalid_output", "the candidate has no submitted patch")
    if cand["base"] != cur["commit"]:
        raise Fail("invalid_output", f"the candidate's base {cand['base']} is not the verified baseline {cur['commit']}")
    ids: dict[str, Any] = {"plan": cand["planId"], "reservation": cand["reservationId"], "baseline": cur["commit"]}
    if reval:
        ids["pr"] = active["optimizationPr"]["id"]
        if _elapsed(hc, active):
            return Result("reconcile", note="the original deadline has elapsed: the wait applies the inbox ordering",
                          decision={"observation": "deadline_elapsed", "ids": ids | {"head": cand["head"]}})
        head = cand["head"]
    else:
        built = await _bench(hc).build_candidate({"providerAccount": repo.providerAccount, "repositoryId": repo.repositoryId,
                                                  "base": cand["base"], "patch": cand["patch"], "key": f"{hc.op_id}#build"})
        head = built["head"]
    try:
        m = await _measure(hc, "candidate", head, f"{hc.op_id}#candidate")
    except _Bad as exc:
        raise Fail("invalid_measurement", f"candidate {head}: {exc}")
    if cur["configDigest"] != digest or cur["device"] != cfg.device or cur["settings"] != dict(cfg.settings):
        raise Fail("invalid_measurement", "the baseline and the candidate were not measured under matched conditions")
    meas.append(m)
    ok, reasons, results = gate(ws, cur["values"], _values(m), bool(m["correctness"]["passed"]))
    ids |= {"head": head, "measurement": m["measurementId"]}
    if reval:  # reconcile the PR before committing a replacement decision
        pr = await _gh(hc).pr_state(active["providerAccount"], active["repositoryId"], active["optimizationPr"]["id"])
        change = _pr_change(active, pr, head)
        if change or _elapsed(hc, active):
            if change:
                hc.observe(EVENT, _pr_observation(active, pr))
            return Result("reconcile", {"measurements": meas},
                          note=f"{active['optimizationPr']['id']} {change or 'passed its deadline'} during revalidation",
                          decision={"observation": change or "deadline_elapsed", "gate": "accepted" if ok else "rejected",
                                    "results": results, "ids": ids})
    vid = f"val-{len(hist) + 1}"
    v = Validation4(validationId=vid, kind="revalidation" if reval else "initial", iteration=hc.iteration, op=hc.op_id,
                    planId=cand["planId"], reservationId=cand["reservationId"], providerAccount=repo.providerAccount,
                    repositoryId=repo.repositoryId, targetBranch=active["targetBranch"] if reval else repo.branch,
                    baseCommit=cand["base"], head=head, configDigest=digest, workloadSet=_wset(ws),
                    measurementId=m["measurementId"], baselineMeasurementId=cur["measurementId"],
                    decision="accepted" if ok else "rejected", reasons=reasons, correctness=bool(m["correctness"]["passed"]),
                    results=results, pairId=active["pairId"] if reval else None).model_dump(mode="json")
    plan = _plan_of(plans, cand)
    decision = {"decision": v["decision"], "reasons": reasons, "results": results, "ids": ids | {"validation": vid}}
    if ok:
        cand2 = dict(cand, head=head, status="validated", measurementId=m["measurementId"], validationId=vid)
        if plan is not None:
            plan.update(status="accepted", disposition=f"accepted by {vid} at {head}")
        if not reval:
            hist.append(v)
            return Result("accepted", {"candidate": cand2, "validationHistory": hist, "measurements": meas,
                                       "hypotheses": plans}, note=f"{head} passes the gate against {cur['commit']}",
                          decision=decision)
        chk = await _post_check(hc, active, head, vid)
        v.update(checkSeq=chk["seq"], checkId=chk["checkId"])
        hist.append(v)
        pair = dict(active, head=head, validatedHead=head, validationId=vid, checks=[*active.get("checks", []), chk])
        return Result("accepted_existing", {"candidate": cand2, "validationHistory": hist, "measurements": meas,
                                            "hypotheses": plans, "activePr": pair, "prHistory": _replace_pair(prs, pair)},
                      note=f"replacement head {head} passes the gate on {pair['optimizationPr']['id']}", decision=decision)
    hist.append(v)
    if plan is not None:
        plan.update(status="rejected", disposition=f"rejected by {vid}: " + "; ".join(reasons))
    findings.append(_finding(hc, findings, _reason_type(reasons), [cand["planId"]], "PERF_CANDIDATE_REJECTED",
                             [cur["commit"]]))
    upd: dict[str, Any] = {"candidate": None, "validationHistory": hist, "measurements": meas, "hypotheses": plans,
                           "findings": findings}
    if reval:
        pair = dict(active, state="ineligible", disposition=f"revalidation of {head} rejected ({vid})")
        upd |= {"activePr": None, "prHistory": _replace_pair(prs, pair)}
    return Result("rejected", upd, note=f"{head} rejected: " + "; ".join(reasons), decision=decision)


# --------------------------------------------------------------------------- the linked PR pair
def _rc_body(cur: dict[str, Any], prof: dict[str, Any] | None, plan: dict[str, Any] | None, ws: list[Workload4]) -> str:
    lines = [f"Baseline: {cur['repository']}@{cur['commit']} on {cur['device']} (config {cur['configId']}, "
             f"{cur['configDigest']})",
             "Workloads: " + ", ".join(f"{w.id} ({w.class_}, {w.metric} {w.unit}) = {cur['values'][w.id]}" for w in ws)]
    if prof:
        lines.append(f"Profile {prof['profileId']} ({prof['artifact']}): " + "; ".join(
            f"{h['id']} {h['kind']} {h['timeUs']} µs ({h['sharePct']}%) at {h['location']}" for h in prof["hotspots"]))
    if plan:
        lines += [f"Bottleneck and hypothesis ({plan['planId']}): {plan['title']}. {plan['rationale']}",
                  f"Expected: {plan['recoverableUs']} µs recoverable; predicted improvement {plan['predicted']}",
                  f"Experiment: {plan['transformation']} at {', '.join(plan['locations'])} {plan['parameters']}"]
    return "\n".join(lines)


def _opt_body(cand: dict[str, Any], v: dict[str, Any], rc: dict[str, Any], cur: dict[str, Any], cmeas: dict[str, Any] | None) -> str:
    lines = [f"Candidate head {cand['head']} on base {cand['base']}; root cause PR {rc['id']} ({rc.get('url')})",
             f"Patch: {cand['patch']}",
             f"Correctness: {'passed' if v['correctness'] else 'failed'}",
             f"Baseline measurement {cur['measurementId']}: {cur['values']}",
             f"Candidate measurement {v['measurementId']}: {_values(cmeas) if cmeas else '?'}",
             f"Gate {v['validationId']} ({v['configDigest']}, workloads {', '.join(v['workloadSet'])}): {v['decision']}"]
    lines += [f"  {r['workload']} ({r['workloadClass']}): {r['baseline']} → {r['candidate']}, "
              f"{r['improvementPct']}% (threshold {r['threshold']}%) {'pass' if r['passed'] else 'fail'}" for r in v["results"]]
    return "\n".join(lines)


async def create_linked_prs(hc: Any) -> Result:
    repo, ws, digest = _repo(hc), _ws(hc), _digest(hc)
    cand, cur = hc.param("candidate"), hc.param("currentBaseline")
    hist = hc.param("validationHistory") or []
    prs = list(hc.param("prHistory") or [])
    if hc.param("activePr") is not None:
        raise Fail("invalid_output", "a linked PR pair is already active")
    v = next((x for x in hist if cand and x["validationId"] == cand.get("validationId")), None)
    if (cand is None or cur is None or v is None or cand["status"] != "validated" or v["decision"] != "accepted"
            or v["kind"] != "initial" or v["head"] != cand.get("head") or v["baseCommit"] != cand["base"]
            or v["baseCommit"] != cur["commit"] or v["configDigest"] != digest or v["workloadSet"] != _wset(ws)
            or v["providerAccount"] != repo.providerAccount or v["repositoryId"] != repo.repositoryId
            or v["targetBranch"] != repo.branch or v["measurementId"] != cand.get("measurementId")):
        raise Fail("invalid_output", "PR creation needs an accepted gate decision for this exact candidate, base, "
                   "configuration and workload set")
    plan = _plan_of(hc.param("hypotheses") or [], cand)
    prof = hc.param("profile")
    cmeas = next((m for m in hc.param("measurements") or [] if m["measurementId"] == v["measurementId"]), None)
    gh = _gh(hc)
    acct, rid = repo.providerAccount, repo.repositoryId
    k_rc, k_opt, k_link = (f"{hc.op_id}#{k}" for k in ("root_cause_pr", "optimization_pr", "link"))
    rc = await hc.effect("root_cause_pr", lambda: gh.open_pr({
        "providerAccount": acct, "repositoryId": rid, "kind": "root_cause", "base": repo.branch,
        "baseCommit": cand["base"], "head": f"perf/root-cause/{cand['reservationId']}",
        "title": f"Root cause: {plan['title'] if plan else cand['planId']}", "body": _rc_body(cur, prof, plan, ws),
        "key": k_rc}), lambda: gh.find_pr_by_key(acct, rid, k_rc), effect="root cause PR")
    opt = await hc.effect("optimization_pr", lambda: gh.open_pr({
        "providerAccount": acct, "repositoryId": rid, "kind": "optimization", "base": repo.branch,
        "baseCommit": cand["base"], "head": cand["head"], "title": f"Optimize: {cand['title']}",
        "body": _opt_body(cand, v, rc, cur, cmeas), "key": k_opt}), lambda: gh.find_pr_by_key(acct, rid, k_opt),
        effect="optimization PR")
    link = await hc.effect("link", lambda: gh.link_prs({
        "providerAccount": acct, "repositoryId": rid, "rootCausePr": rc["id"], "optimizationPr": opt["id"],
        "validationId": v["validationId"], "key": k_link}), lambda: gh.find_link(acct, rid, k_link), effect="PR link")
    rnd = len(prs) + 1
    pair = PrPair4(pairId=f"pair-{rnd}", round=rnd, iteration=hc.iteration, providerAccount=acct, repositoryId=rid,
                   repository=repo.name, targetBranch=repo.branch, baseCommit=cand["base"], head=cand["head"],
                   validatedHead=cand["head"], validationId=v["validationId"], planId=cand["planId"],
                   reservationId=cand["reservationId"], rootCausePr=PrRef4(id=rc["id"], url=rc["url"]),
                   optimizationPr=PrRef4(id=opt["id"], url=opt["url"]), linkId=link["linkId"]).model_dump(mode="json")
    chk = await _post_check(hc, pair, cand["head"], v["validationId"])
    pair["checks"] = [chk]
    return Result("ready", {"activePr": pair, "prHistory": [*prs, pair]},
                  note=f"root cause PR {rc['id']} and optimization PR {opt['id']} linked for {cand['head']}",
                  decision={"check": chk, "ids": {"pr": opt["id"], "rootCause": rc["id"], "head": cand["head"],
                                                  "baseline": cand["base"], "validation": v["validationId"],
                                                  "pair": pair["pairId"]}},
                  artifacts=[{"kind": "pull_request", "ref": rc["id"], "url": rc["url"], "data": {"role": "root_cause"}},
                             {"kind": "pull_request", "ref": opt["id"], "url": opt["url"],
                              "data": {"role": "optimization", "head": cand["head"], "rootCausePr": rc["id"]}}])


# --------------------------------------------------------------------------- the merge wait (§6.2.2)
def _correlate(hc: Any) -> dict[str, Any]:
    pair = hc.param("activePr")
    if pair is None:
        raise Fail("invalid_output", "there is no active PR pair to wait for")
    return {"providerAccount": pair["providerAccount"], "repositoryId": pair["repositoryId"],
            "optimizationPrId": pair["optimizationPr"]["id"]}


def _deadline_key(hc: Any) -> str:
    return _dkey(hc.param("activePr"))


def _merge_proof(hc: Any, pair: dict[str, Any], pr: dict[str, Any]) -> list[str]:
    """What is missing for `merged`: the exact validated tuple, an authorized merge and a check ordered before it."""
    bad: list[str] = []
    head = pr.get("mergedHead")
    if pr.get("base") != pair["targetBranch"]:
        bad.append(f"merged into {pr.get('base')!r}, not the validated target {pair['targetBranch']!r}")
    if not pr.get("mergedCommit"):
        bad.append("the provider did not resolve the merged commit")
    v = next((x for x in hc.param("validationHistory") or [] if x["validationId"] == pair.get("validationId")), None)
    if v is None or pair.get("validatedHead") != head:
        bad.append(f"no accepted gate decision for the merged head {head}")
    elif not (v["decision"] == "accepted" and v["head"] == head and v["providerAccount"] == pair["providerAccount"]
              and v["repositoryId"] == pair["repositoryId"] and v["targetBranch"] == pr.get("base")
              and v["baseCommit"] == pr.get("baseCommit") and v["configDigest"] == _digest(hc)
              and v["workloadSet"] == _wset(_ws(hc))):
        bad.append(f"gate {v['validationId']} does not bind the merged tuple")
    if pr.get("mergeAuthorized") is not True:
        bad.append("the merge was not made by an authorized actor")
    seq = pr.get("mergeSeq")
    ordered = [c for c in pr.get("checks") or [] if v is not None and c.get("conclusion") == "success"
               and c.get("head") == head and c.get("validationId") == v["validationId"] and c.get("base") == pr.get("base")
               and c.get("baseCommit") == pr.get("baseCommit") and isinstance(c.get("seq"), int)
               and isinstance(seq, int) and c["seq"] < seq]
    if not ordered:
        bad.append(f"no successful required check on the exact tuple ordered before the merge (merge seq {seq})")
    return bad


async def resolve_merge(hc: Any, payload: dict[str, Any]) -> Result | None:
    """A notification prompts verification of the PR's current state at the provider; it authorizes nothing."""
    pair = hc.param("activePr")
    if pair is None or pair["state"] != "open":
        hc.decisions["note"] = "no open pair to advance"
        return None
    prid = pair["optimizationPr"]["id"]
    try:
        pr = await _gh(hc).pr_state(pair["providerAccount"], pair["repositoryId"], prid)
    except KeyError:
        hc.decisions["note"] = f"the provider does not know {prid}"
        return None
    if pr.get("repositoryId") != pair["repositoryId"] or pr.get("id") != prid:
        hc.decisions["note"] = "the provider state is of another PR"
        return None
    obs = {k: pr.get(k) for k in ("state", "repository", "base", "baseCommit", "head", "mergedHead", "mergedCommit",
                                  "mergeSeq")}
    prs = list(hc.param("prHistory") or [])
    ids: dict[str, Any] = {"pr": prid, "head": pr.get("mergedHead") or pr.get("head")}

    def done(outcome: str, pair2: dict[str, Any], note: str, extra: dict[str, Any] | None = None,
             more: dict[str, Any] | None = None) -> Result:
        return Result(outcome, {"activePr": pair2, "prHistory": _replace_pair(prs, pair2), **(more or {})}, note=note,
                      decision={"observed": obs, **(extra or {}), "ids": ids})

    st = pr.get("state")
    if st == "merged":
        mc = pr.get("mergedCommit")
        if _promo_key(pair["providerAccount"], pair["repositoryId"], mc) in (hc.ledger.get("promotions") or {}):
            hc.decisions["note"] = f"{mc} is already promoted in this run"
            return None
        ids["merge"] = mc
        bad = _merge_proof(hc, pair, pr)
        if bad:
            p2 = dict(pair, state="ineligible", disposition="unvalidated merge: " + "; ".join(bad), observed=obs,
                      mergedCommit=mc, mergeSeq=pr.get("mergeSeq"))
            return done("unvalidated", p2, f"{prid} merged without a verifiable gate: " + "; ".join(bad), {"proof": bad})
        p2 = dict(pair, state="merged", mergedCommit=mc, mergeSeq=pr.get("mergeSeq"), observed=obs)
        return done("merged", p2, f"{prid} merged as {mc} (check before merge seq {pr.get('mergeSeq')})",
                    {"proof": "ok"})
    if st == "closed":
        return done("closed", dict(pair, state="closed", disposition="closed without merge", observed=obs),
                    f"{prid} was closed without a merge")
    if pr.get("base") != pair["targetBranch"] or pr.get("baseCommit") != pair["baseCommit"]:
        p2 = dict(pair, state="ineligible", observed=obs,
                  disposition=f"base changed to {pr.get('base')}@{pr.get('baseCommit')} (validated "
                              f"{pair['targetBranch']}@{pair['baseCommit']})")
        return done("base_changed", p2, f"{prid} now targets {pr.get('base')}")
    if pr.get("head") != pair["head"]:
        cand = hc.param("candidate")
        p2 = dict(pair, head=pr["head"], validatedHead=None, validationId=None, observed=obs)
        more = {"candidate": dict(cand, head=pr["head"], status="revalidating", measurementId=None, validationId=None)
                } if cand else {}
        return done("head_changed", p2, f"{prid} has a new head {pr['head']}: a fresh gate is required", more=more)
    hc.decisions["note"] = f"{prid} is open and unchanged at {pr.get('head')}"
    return None


# --------------------------------------------------------------------------- post-merge verification and promotion
async def verify_and_promote(hc: Any) -> Result:
    ws = _ws(hc)
    pair, cur, init = hc.param("activePr"), hc.param("currentBaseline"), hc.param("initialBaseline")
    meas = list(hc.param("measurements") or [])
    plans = [dict(p) for p in hc.param("hypotheses") or []]
    prs = list(hc.param("prHistory") or [])
    findings = list(hc.param("findings") or [])
    if pair is None or pair["state"] != "merged" or not pair.get("mergedCommit") or cur is None or init is None:
        raise Fail("invalid_output", "promotion needs a verified merge of the active pair")
    mc, prid = pair["mergedCommit"], pair["optimizationPr"]["id"]
    key = _promo_key(pair["providerAccount"], pair["repositoryId"], mc)
    promos = hc.ledger.get("promotions") or {}
    if key in promos:
        raise Fail("invalid_output", f"{mc} is already promoted in this run")
    ids: dict[str, Any] = {"baseline": cur["commit"], "merge": mc, "pr": prid}

    def blocked(why: str, extra: dict[str, Any] | None = None, more: dict[str, Any] | None = None) -> Result:
        p2 = dict(pair, state="ineligible", disposition=f"post-merge verification failed: {why}")
        return Result("blocked", {"activePr": p2, "prHistory": _replace_pair(prs, p2), "measurements": meas, **(more or {})},
                      note=f"{mc} not promoted: {why}; {cur['commit']} stays the verified baseline",
                      decision={"reason": why, **(extra or {}), "ids": ids})

    retries = int(hc.engine._policy(hc.run).get("retries", 0))
    try:
        m = await _measure(hc, "merge", mc, f"{hc.op_id}#merge")
    except _Bad as exc:
        return blocked(f"the merge measurement is invalid: {exc}")
    except TransientError as exc:
        if hc.attempt <= retries:
            raise
        return blocked(f"the merge measurement failed after {retries} retries: {exc}")
    meas.append(m)
    vals = _values(m)
    ids["measurement"] = m["measurementId"]
    ok, reasons, results = gate(ws, cur["values"], vals, bool(m["correctness"]["passed"]))
    if not ok:
        findings.append(_finding(hc, findings, _reason_type(reasons), [pair["planId"]], "PERF_MERGE_VERIFICATION_FAILED",
                                 [cur["commit"], mc]))
        return blocked("; ".join(reasons), {"results": results}, {"findings": findings})
    d_prev = {w.id: fmt(improvement(w.direction, q(cur["values"][w.id]), q(vals[w.id]))) for w in ws}
    d_init = {w.id: fmt(improvement(w.direction, q(init["values"][w.id]), q(vals[w.id]))) for w in ws}
    new = _baseline(hc, m, "promotion", promotedFrom=cur["commit"], pr=prid, deltaVsPreceding=d_prev, deltaVsInitial=d_init)
    promo = {"seq": len(promos) + 1, "from": cur["commit"], "to": mc, "pr": prid, "pairId": pair["pairId"],
             "measurementId": m["measurementId"], "iteration": hc.iteration, "op": hc.op_id, "values": vals,
             "deltaVsPreceding": d_prev, "deltaVsInitial": d_init}
    p2 = dict(pair, state="promoted", disposition=f"promoted {mc}", promotion=promo)
    for p in plans:
        if p["planId"] == pair["planId"] and p["scope"]["baselineCommit"] == pair["baseCommit"]:
            p.update(status="promoted", disposition=f"merged as {mc} and promoted")
    met = _goals_met(ws, vals)
    return Result("target_met" if met else "continue",
                  {"currentBaseline": new, "measurements": meas, "hypotheses": plans, "activePr": None,
                   "prHistory": _replace_pair(prs, p2), "candidate": None},
                  note=f"promoted {mc} ({', '.join(f'{k} {v}' for k, v in vals.items())}); "
                       + ("every target meets its goal" if met else "the goal is not met yet"),
                  decision={"results": results, "deltaVsPreceding": d_prev, "deltaVsInitial": d_init,
                            "ids": ids | {"baseline": mc, "from": cur["commit"]}},
                  ledger={"promotions": {key: promo}})


# --------------------------------------------------------------------------- the result (§3.2, §7.3)
STATUSES = {"target_met": "completed",
            "base_changed": "blocked", "pr_closed": "blocked", "merge_timeout": "blocked", "unvalidated_merge": "blocked",
            "post_merge_verification_failed": "blocked", "effect_unknown": "blocked",
            "no_candidate": "partial", "experiment_budget_exhausted": "partial", "budget_exhausted": "partial"}


def _seal(hc: Any, reason: str) -> dict[str, Any]:
    """The terminal snapshot, taken inside the exiting transition: last verified baseline, hypothesis dispositions,
    pair dispositions (an open pair is ineligible for further advancement) and both budgets."""
    ws = _ws(hc)
    cur, init = hc.param("currentBaseline"), hc.param("initialBaseline")
    if reason == "target_met" and (cur is None or not _goals_met(ws, cur["values"])):
        raise Fail("invalid_output", "target_met needs a verified baseline that meets every target goal")
    prs = [dict(p) for p in hc.param("prHistory") or []]
    for p in prs:
        if p["state"] in ("open", "merged"):
            p["disposition"] = p.get("disposition") or f"{p['state']} at exit {reason}"
            p["state"] = "ineligible"
    active = hc.param("activePr")
    promotions = [p["promotion"] for p in prs if p.get("promotion")]
    reduction = ({w.id: fmt(improvement(w.direction, q(init["values"][w.id]), q(cur["values"][w.id]))) for w in ws}
                 if init and cur else {})
    plans = hc.param("hypotheses") or []
    scope = _scope(hc, cur["commit"]) if cur else None
    slots = int(hc.param("experimentSlots"))
    reserved = len(hc.ledger.get("reservations") or {})
    loop = hc.run.definition["nodes"].get(hc.run.loop or "", {})
    return {
        "lastVerifiedBaseline": cur,
        "initialBaseline": init,
        "baselineSequence": ([init["commit"]] if init else []) + [p["to"] for p in promotions],
        "promotions": promotions,
        "reductionVsInitialPct": reduction,
        "pairs": prs,
        "activePair": next((p for p in prs if active and p["pairId"] == active["pairId"]), None),
        "hypotheses": [{"planId": p["planId"], "aliases": p["aliases"], "baselineCommit": p["scope"]["baselineCommit"],
                        "title": p["title"], "status": p["status"], "disposition": p.get("disposition"),
                        "predicted": p["predicted"], "recoverableUs": p["recoverableUs"]} for p in plans],
        "remainingCandidates": [p["planId"] for p in plans if p["scope"] == scope and p["status"] == "open"],
        "validations": [{"validationId": v["validationId"], "head": v["head"], "decision": v["decision"],
                         "reasons": v["reasons"]} for v in hc.param("validationHistory") or []],
        "measurements": [m["measurementId"] for m in hc.param("measurements") or []],
        "findings": hc.param("findings") or [],
        "budgets": {"experiments": {"slots": slots, "reserved": reserved, "remaining": max(0, slots - reserved)},
                    "iterations": {"used": hc.iteration, "max": loop.get("maxIterations")}},
    }


def _result(hc: Any, sealed: dict[str, Any]) -> Result:
    cur = sealed.get("lastVerifiedBaseline") or {}
    red = ", ".join(f"{k} {v}%" for k, v in (sealed.get("reductionVsInitialPct") or {}).items())
    return Result(hc.reason, output=sealed, note=f"{hc.reason}: verified baseline {cur.get('commit')}"
                  + (f" ({red} vs the initial baseline)" if red else ""),
                  decision={"ids": {"baseline": cur.get("commit"), "sequence": sealed.get("baselineSequence")}})


# --------------------------------------------------------------------------- roles and registration
PROPOSE_ROLE = Role(
    "perf.propose", "Performance analyst",
    "You analyze the current profile of the verified baseline and propose optimization plans. You may read the "
    "profile and the scoped source snapshot of this baseline (perf.read_artifact). You cannot reserve experiment "
    "slots, change a plan's recorded disposition, or decide that no candidate exists: the selection task does that.",
    "perf.propose", 1, ("skills.load", "perf.read_artifact"), ("perf:artifacts",))
IMPLEMENT_ROLE = Role(
    "perf.implement", "Implementation agent",
    "You implement exactly the reserved plan on its base commit and submit one patch through perf.submit_patch. "
    "You may read the scoped source snapshot (perf.read_artifact). You cannot build, measure, open PRs or record a "
    "gate decision: the trusted job adapter and the validation task do that.",
    "perf.implement", 1, ("skills.load", "perf.read_artifact", "perf.submit_patch"), ("perf:artifacts", "perf:patches"))

MERGE_EVENT = EventSpec(EVENT, correlation=("providerAccount", "repositoryId", "optimizationPrId"),
                        dedupe=("providerAccount", "repositoryId", "optimizationPrId", "deliveryId"))

_RUN_INPUTS = {"repository": "input.repository", "workloads": "input.workloads",
               "measurementConfig": "input.measurementConfig"}


def register(r: Registry) -> None:
    register_tool(SUBMIT_PATCH)
    r.add(Handler(
        H_PROFILE, "task", "Profile the baseline",
        "Verifies the pinned baseline (measured once), checks the target branch for drift, then the goal, then the "
        "remaining experiment slots; otherwise profiles the current verified baseline.",
        inputs={**_RUN_INPUTS, "baselineCommit": "input.baselineCommit", "experimentSlots": "input.experimentSlots",
                "initialBaseline": "state.initialBaseline", "currentBaseline": "state.currentBaseline",
                "measurements": "state.measurements"},
        writes=("initialBaseline", "currentBaseline", "measurements", "profile"),
        outcomes=("ready", "target_met", "budget_empty", "base_changed"), run=profile_baseline,
        grants={"target_met": ("verified_target",)}))
    r.add(Handler(
        H_PROPOSE, "agent", "Propose plans",
        "The analyst proposes zero or more plans from the current profile, with a coverage statement.",
        inputs={"profile": "state.profile", "currentBaseline": "state.currentBaseline", "workloads": "input.workloads",
                "hypotheses": "state.hypotheses", "findings": "state.findings"},
        optional=("hypotheses", "findings"), writes=("proposals",), outcomes=("done",), role=PROPOSE_ROLE,
        output=ProposeOut, project=_project_propose, check=_check_propose, run=_run_propose))
    r.add(Handler(
        H_SELECT, "task", "Select a plan",
        "Merges the proposals into the scoped plan inventory, ranks the untried feasible plans and reserves one "
        "experiment slot for the winner (or reports that no eligible plan was found within the search coverage).",
        inputs={"proposals": "state.proposals", "hypotheses": "state.hypotheses",
                "currentBaseline": "state.currentBaseline", "profile": "state.profile", "workloads": "input.workloads",
                "measurementConfig": "input.measurementConfig", "experimentSlots": "input.experimentSlots"},
        writes=("hypotheses", "candidate", "proposals"), outcomes=("selected", "no_candidate"), run=select_plan))
    r.add(Handler(
        H_IMPLEMENT, "agent", "Implement the plan",
        "The implementation agent submits a patch for the reserved plan on its exact base.",
        inputs={"candidate": "state.candidate", "hypotheses": "state.hypotheses", "profile": "state.profile"},
        optional=("profile",), writes=("candidate",), outcomes=("candidate",), role=IMPLEMENT_ROLE,
        output=ImplementOut, project=_project_implement, run=_run_implement))
    r.add(Handler(
        H_VALIDATE, "task", "Validate the candidate",
        "The deterministic gate: builds and measures the candidate under the pinned configuration and compares it "
        "with the current baseline (exact arithmetic); on an active pair, revalidates its replacement head.",
        inputs={**_RUN_INPUTS, "currentBaseline": "state.currentBaseline", "candidate": "state.candidate",
                "activePr": "state.activePr", "validationHistory": "state.validationHistory",
                "measurements": "state.measurements", "hypotheses": "state.hypotheses",
                "prHistory": "state.prHistory", "findings": "state.findings"},
        writes=("candidate", "validationHistory", "measurements", "hypotheses", "activePr", "prHistory", "findings"),
        outcomes=("accepted", "rejected", "accepted_existing", "reconcile"), run=validate_candidate,
        grants={"accepted": ("validated_candidate",)}, external=("required check",)))
    r.add(Handler(
        H_PRS, "task", "Create the linked PRs",
        "Opens the Root Cause PR, then the Optimization PR, links them to the gate decision and posts the required "
        "check (each write under its own durable intent).",
        inputs={**_RUN_INPUTS, "candidate": "state.candidate", "currentBaseline": "state.currentBaseline",
                "validationHistory": "state.validationHistory", "prHistory": "state.prHistory",
                "activePr": "state.activePr", "hypotheses": "state.hypotheses", "measurements": "state.measurements",
                "profile": "state.profile"},
        optional=("profile",), writes=("activePr", "prHistory"), outcomes=("ready",), run=create_linked_prs,
        requires=("validated_candidate",),
        external=("root cause PR", "optimization PR", "PR link", "required check")))
    r.add(Handler(
        H_WAIT, "wait", "Wait for the merge",
        "Waits for a confirmed state change of the active Optimization PR (matched by provider account, repository "
        "id and PR id) or the original deadline.",
        inputs={**_RUN_INPUTS, "activePr": "state.activePr", "prHistory": "state.prHistory",
                "candidate": "state.candidate", "validationHistory": "state.validationHistory"},
        writes=("activePr", "prHistory", "candidate"),
        outcomes=("merged", "unvalidated", "timeout", "head_changed", "base_changed", "closed"),
        event=MERGE_EVENT, correlate=_correlate, resolve=resolve_merge, deadline_key=_deadline_key,
        grants={"merged": ("verified_merge",)}))
    r.add(Handler(
        H_PROMOTE, "task", "Verify and promote",
        "Measures the actual merged commit under the pinned configuration, reruns the acceptance checks against the "
        "preceding baseline and promotes it once.",
        inputs={**_RUN_INPUTS, "activePr": "state.activePr", "currentBaseline": "state.currentBaseline",
                "initialBaseline": "state.initialBaseline", "measurements": "state.measurements",
                "hypotheses": "state.hypotheses", "prHistory": "state.prHistory", "findings": "state.findings"},
        writes=("currentBaseline", "measurements", "hypotheses", "activePr", "prHistory", "candidate", "findings"),
        outcomes=("continue", "target_met", "blocked"), run=verify_and_promote, requires=("verified_merge",),
        grants={"target_met": ("verified_target",)}))
    r.add(Handler(
        H_RESULT, "end", "Optimization result",
        "Renders the sealed snapshot: exit reason, last verified baseline, promotions and deltas, hypothesis and PR "
        "dispositions and the remaining budgets.",
        inputs={**_RUN_INPUTS, "experimentSlots": "input.experimentSlots",
                "currentBaseline": "state.currentBaseline", "initialBaseline": "state.initialBaseline",
                "hypotheses": "state.hypotheses", "prHistory": "state.prHistory", "activePr": "state.activePr",
                "validationHistory": "state.validationHistory", "measurements": "state.measurements",
                "findings": "state.findings"},
        outcomes=tuple(STATUSES), statuses=dict(STATUSES), seal=_seal, run=_result,
        privileged={"target_met": "verified_target"}))
