"""The typed fields of workflow state and run input (one catalogue for every workflow; each value is validated).

A field is either a run input (immutable for the whole run, seeded into the first iteration) or a state field that
handlers may write. Types are closed pydantic models: unknown keys are refused, so nothing crosses a handoff that the
schema does not name.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- wiki evidence review
class Subquestion(Closed):
    id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=2000)


class ReleaseScope(Closed):
    product: str | None = None
    release: str | None = None
    version: str | None = None
    date: str | None = None


class Evidence(Closed):
    evidenceId: str = Field(min_length=1, max_length=40)
    revision: int = Field(ge=1)
    sourceRef: str = Field(min_length=1, max_length=400)
    sourceRevision: int | str
    quote: str = Field(min_length=1, max_length=20000)
    locator: str = Field(min_length=1, max_length=400)
    retrievedAt: str
    scope: ReleaseScope
    addresses: list[str] = Field(default_factory=list)  # the subquestions it may address

    @property
    def ref(self) -> str:
        return f"{self.evidenceId}@{self.revision}"


class SearchCoverage(Closed):
    queries: list[str] = Field(default_factory=list)
    collections: list[str] = Field(default_factory=list)
    results: list[str] = Field(default_factory=list)  # sourceRef@sourceRevision found
    gaps: list[str] = Field(default_factory=list)


class IndependentSearch(Closed):
    queries: list[str] = Field(default_factory=list)
    found: list[str] = Field(default_factory=list)


class SourceDecision(Closed):
    evidence: str  # E12@1
    decision: Literal["approved", "rejected", "unresolved"]
    checkedSourceRevision: int | str
    verifiedScope: ReleaseScope
    reason: str = Field(min_length=1, max_length=4000)
    conflicts: list[str] = Field(default_factory=list)
    independentSearch: IndependentSearch | None = None
    status: Literal["current", "invalidated"] = "current"


class Claim(Closed):
    claimId: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=8000)
    cites: list[str] = Field(min_length=1)  # evidence revisions, E12@2
    subquestions: list[str] = Field(default_factory=list)


class Draft(Closed):
    revision: int = Field(ge=1)
    claims: list[Claim] = Field(default_factory=list)
    uncovered: list[str] = Field(default_factory=list)  # questions the draft does not answer


class ClaimDecision(Closed):
    claimId: str
    draftRevision: int
    decision: Literal["approved", "rejected"]
    text: str
    cites: list[str]
    policy: str  # the review policy (the Final Reviewer's Skill revision) it was made under
    status: Literal["current", "stale", "reopened"] = "current"


FINDING_TYPES = ("SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT",
                 "CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR")


class Finding(Closed):
    findingId: str = Field(min_length=1, max_length=40)
    type: Literal["SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT",
                  "CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR"]
    claims: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)  # affected evidence revisions
    missing: str | None = None  # a missing evidence requirement
    subquestions: list[str] = Field(default_factory=list)  # the subquestions the missing evidence is for
    scope: ReleaseScope | None = None
    acceptance: str = Field(min_length=1, max_length=4000)
    draftRevision: int = 0
    status: Literal["open", "closed"] = "open"
    closedBy: str | None = None


class ClaimVerdict(Closed):
    claimId: str
    decision: Literal["approved", "rejected"]
    note: str | None = None


class ClaimReview(Closed):
    draftRevision: int
    decisions: list[ClaimVerdict] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)


class ResearchPass(Closed):
    iteration: int
    admissible: list[str]
    blocking: list[str]


class Coverage(Closed):
    passes: list[ResearchPass] = Field(default_factory=list)
    invalidated: list[str] = Field(default_factory=list)  # evidence revisions no claim may cite
    gaps: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- kernel performance optimization
class DeviceIdentity(Closed):
    id: str
    name: str = ""
    driver: str = ""
    runtime: str = ""
    build: dict[str, str] = Field(default_factory=dict)


class Workload(Closed):
    id: str
    params: dict[str, Any] = Field(default_factory=dict)


class Workloads(Closed):
    target: list[Workload] = Field(min_length=1)
    guard: list[Workload] = Field(default_factory=list)


class Target(Closed):
    metric: str = "median_latency"
    unit: str = "us"
    direction: Literal["lower", "higher"] = "lower"
    value: float


class MeasurementRule(Closed):
    samples: int = Field(ge=1, le=100)
    statistic: Literal["median"] = "median"


class Thresholds(Closed):
    minImprovementPct: float = Field(ge=0)
    maxRegressionPct: float = Field(ge=0)


class Budget(Closed):
    experiments: int = Field(default=8, ge=1, le=100)


class WorkloadResult(Closed):
    workload: str
    samples: list[float]
    median: float
    artifact: str  # the measurement artifact's id at the runner


class Baseline(Closed):
    repository: str
    commit: str
    device: DeviceIdentity
    settings: dict[str, str] = Field(default_factory=dict)
    metric: str
    unit: str
    results: list[WorkloadResult]

    def median(self, workload: str) -> float | None:
        return next((r.median for r in self.results if r.workload == workload), None)


class Signal(Closed):
    id: str
    kind: str
    workload: str
    estimatedRecoverable: float  # in the target's unit
    feasibility: float = Field(ge=0, le=1)
    evidence: str = ""


class Profile(Closed):
    baselineCommit: str
    artifact: str
    signals: list[Signal] = Field(default_factory=list)


class Hypothesis(Closed):
    id: str
    baselineCommit: str
    workload: str
    title: str
    status: Literal["proposed", "accepted", "rejected", "merged", "abandoned"]
    reason: str = ""
    round: int = 0


class Candidate(Closed):
    hypothesisId: str
    title: str
    workload: str
    bottleneck: str
    causalHypothesis: str
    expectedImprovementPct: float
    experiment: str
    efficiencyProjection: str | None = None
    head: str  # the candidate commit
    branch: str
    rootCauseBranch: str = ""
    diff: str = ""


class PrRef(Closed):
    id: int
    url: str
    head: str = ""
    base: str = ""


class GateDecision(Closed):
    candidateHead: str
    baselineCommit: str
    configHash: str
    decision: Literal["accepted", "rejected"]
    improvementPct: float | None = None
    guardRegressionPct: dict[str, float] = Field(default_factory=dict)
    correctness: bool
    reason: str


class PrPair(Closed):
    round: int
    hypothesisId: str
    rootCausePr: PrRef
    optimizationPr: PrRef
    gate: GateDecision
    status: Literal["awaiting_merge", "merged", "unvalidated", "timed_out"] = "awaiting_merge"
    mergedCommit: str | None = None


class RoundMeasurement(Closed):
    round: int
    kind: Literal["baseline", "candidate", "merged"]
    commit: str
    results: list[WorkloadResult]
    deltaVsPrevPct: float | None = None
    deltaVsInitialPct: float | None = None


# --------------------------------------------------------------------------- the catalogue
@dataclass(frozen=True)
class FieldSpec:
    name: str
    type: Any
    type_name: str  # shown in the editor, compared for mapping compatibility
    doc: str
    input: bool = False  # a run input (immutable)
    init: Any = None  # the value a state field starts each iteration with (JSON; copied)
    readers: tuple[str, ...] | None = None  # the handlers that may read it (None: any handler)
    writers: tuple[str, ...] | None = None  # the handlers that may write it (None: any that declares it)
    seed: str | None = None  # the run input the first iteration takes its value from (when given)


def _f(name: str, t: Any, type_name: str, doc: str, input: bool = False) -> FieldSpec:
    return FieldSpec(name, t, type_name, doc, input)


FIELDS: dict[str, FieldSpec] = {f.name: f for f in (
    # wiki inputs
    _f("question", str, "text", "The user's question.", True),
    _f("subquestions", list[Subquestion], "Subquestion[]", "Decision-critical subquestions.", True),
    _f("sourceCollections", list[str], "text[]", "Source collections the roles may search and read.", True),
    _f("scope", ReleaseScope, "ReleaseScope", "The product / release scope of the question.", True),
    # wiki state
    _f("submitted", list[Evidence], "Evidence[]", "Evidence revisions the Researcher submitted in this pass."),
    _f("searchCoverage", SearchCoverage, "SearchCoverage", "The Researcher's search coverage and known gaps."),
    _f("reviewDecisions", list[SourceDecision], "SourceDecision[]", "The Source Reviewer's decisions on this pass."),
    _f("evidence", list[Evidence], "Evidence[]", "Every evidence revision submitted in the run."),
    _f("sourceDecisions", list[SourceDecision], "SourceDecision[]", "One decision per evidence revision."),
    _f("draft", Draft, "Draft", "The Writer's versioned draft."),
    _f("claimReview", ClaimReview, "ClaimReview", "The Final Reviewer's verdicts and findings on a draft revision."),
    _f("claimDecisions", list[ClaimDecision], "ClaimDecision[]", "Per-claim decisions, with the draft revision."),
    _f("findings", list[Finding], "Finding[]", "Structured findings and their status."),
    _f("coverage", Coverage, "Coverage", "Research passes, invalidated revisions, gaps."),
    # perf inputs
    _f("repository", str, "text", "owner/name of the repository.", True),
    _f("targetBranch", str, "text", "The branch optimization PRs merge into.", True),
    _f("baseCommit", str, "text", "The initial baseline commit.", True),
    _f("device", DeviceIdentity, "DeviceIdentity", "The device and its driver / runtime / build settings.", True),
    _f("target", Target, "Target", "Target metric, unit, direction and value.", True),
    _f("workloads", Workloads, "Workloads", "Target and guard workloads.", True),
    _f("measurement", MeasurementRule, "MeasurementRule", "Samples per workload per commit and the statistic.", True),
    _f("thresholds", Thresholds, "Thresholds", "Minimum benefit and maximum guard regression (%).", True),
    _f("budget", Budget, "Budget", "The experiment budget.", True),
    # perf state
    _f("initialBaseline", Baseline, "Baseline", "The pinned initial baseline."),
    _f("currentBaseline", Baseline, "Baseline", "The last verified baseline."),
    _f("profile", Profile, "Profile", "Profiling of the current baseline, ranked signals."),
    _f("hypotheses", list[Hypothesis], "Hypothesis[]", "Every hypothesis tried and its disposition."),
    _f("candidate", Candidate, "Candidate", "This round's candidate and its root-cause evidence."),
    _f("gate", GateDecision, "GateDecision", "The candidate gate's decision."),
    _f("prHistory", list[PrPair], "PrPair[]", "Linked Root Cause / Optimization PR pairs."),
    _f("measurements", list[RoundMeasurement], "RoundMeasurement[]", "Every measurement, per round."),
)}

_ADAPTERS: dict[tuple[int, str], TypeAdapter] = {}


def adapter(name: str, fields: dict[str, FieldSpec] | None = None) -> TypeAdapter:
    fields = FIELDS if fields is None else fields
    key = (id(fields[name].type), name)
    if key not in _ADAPTERS:
        _ADAPTERS[key] = TypeAdapter(fields[name].type)
    return _ADAPTERS[key]


def check_value(name: str, value: Any, fields: dict[str, FieldSpec] | None = None) -> Any:
    """`value` validated as field `name` and turned back into plain JSON (raises pydantic.ValidationError)."""
    a = adapter(name, fields)
    return a.dump_python(a.validate_python(value), mode="json")


def load(name: str, value: Any, fields: dict[str, FieldSpec] | None = None) -> Any:
    """The typed value of a plain JSON field value (None stays None)."""
    return None if value is None else adapter(name, fields).validate_python(value)
