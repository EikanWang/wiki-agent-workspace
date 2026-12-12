"""The Wiki evidence review handlers of registry release `reference@4` (Agent_Workflow_Implementation_Requirements_v4.md §5).

Four roles (Researcher, Source Reviewer, Writer, Final Reviewer) supply judgments and work products. Two trusted gates
check them against the source adapter's audit records and the versioned source store, invalidate dependent claims,
count research progress and route by the first applicable rule of §5.3. The result handler seals, inside the exiting
transition, only current approved claims with intact dependencies and exact citations, plus the unresolved question
IDs, and renders exactly that snapshot.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import Field

from .adapters import TransientError
from .definition import find_node
from .fields import Closed, FieldSpec
from .fields4 import WIKI_FINDING_TYPES, f4
from .registry import EventSpec, Handler, Registry, Result, Role, View

Id = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
Ref = Annotated[str, Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*@[1-9][0-9]*$")]
RecordId = Annotated[str, Field(min_length=1, max_length=80)]

RESEARCH_TYPES = ("SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT")
WRITER_TYPES = ("CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR")
# registered acceptance-condition codes → the host-authored instruction the receiving role is given (§4.1)
CONDITIONS: dict[str, str] = {
    "CURRENT_REVISION": "Submit the current revision of the source; the cited revision is superseded.",
    "VERIFIED_SOURCE": "Replace the evidence with a source revision whose quotation and locator verify.",
    "EVIDENCE_FOR_QUESTION": "Find permitted evidence, in the question's scope, that answers the question.",
    "RESOLVE_CONFLICT": "Find authoritative evidence that resolves the conflict between the cited sources.",
    "SCOPE_TO_EVIDENCE": "Restrict the claim to what the cited evidence states, within the question's scope.",
    "READ_AS_WRITTEN": "Restate the claim to match the cited text and declare the claims it depends on.",
    "FIX_CITATION": "Cite approved evidence revisions that support the claim.",
}
DEFAULT_CONDITION = {"SOURCE_STALE": "CURRENT_REVISION", "SOURCE_INVALID": "VERIFIED_SOURCE",
                     "EVIDENCE_MISSING": "EVIDENCE_FOR_QUESTION", "SOURCE_CONFLICT": "RESOLVE_CONFLICT",
                     "CLAIM_OVERREACH": "SCOPE_TO_EVIDENCE", "CLAIM_MISREAD": "READ_AS_WRITTEN",
                     "CITATION_ERROR": "FIX_CITATION"}
FULL_RELEASE = "wiki.full_release"
VERIFIED = "wiki.verified_evidence"
UNCHANGED_LIMIT = 2
SOURCE_RETRIES = 2


# --------------------------------------------------------------------------- types
class CriticalQuestion(Closed):
    id: Id
    text: str = Field(min_length=1, max_length=2000)


class RunScope(Closed):
    product: str | None = Field(default=None, max_length=200)
    required: list[Id] = Field(min_length=1)  # the scope IDs the question is about (R2)
    vocabulary: list[Id] = Field(min_length=1)  # every scope ID a role may use (R1, R2)


class Locator(Closed):
    start: int = Field(ge=0)  # half-open UTF-8 byte range [start, end) of the source revision's text
    end: int = Field(ge=1)


class EvidenceProposal(Closed):
    evidenceId: Id
    revision: int = Field(ge=1)
    sourceRef: str = Field(min_length=1, max_length=400)
    sourceRevision: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=20000)
    locator: Locator
    retrievedAt: str = Field(min_length=1, max_length=40)
    scope: list[Id] = []
    questionIds: list[Id] = []


class Evidence4(EvidenceProposal):
    iteration: int = Field(ge=0, default=0)


class Submission(Closed):
    op: str
    node: str
    attempt: int
    evidence: list[str] = []


class SearchRef(Closed):
    questionId: Id
    recordId: RecordId


class Gap(Closed):
    questionId: Id
    missing: list[Id] = []
    recoverable: bool = True


class SearchEntry(Closed):
    by: str  # the role id
    questionId: str | None
    recordId: str
    status: Literal["ok", "failed"]
    collections: list[str] = []
    results: list[str] = []
    at: float
    iteration: int


class QuestionCoverage(Closed):
    status: Literal["open", "covered", "unresolved"] = "open"
    judgment: Literal["covered", "unresolved"] | None = None  # the Final Reviewer's explicit judgment
    claimIds: list[str] = []  # surviving approved claims that address it
    draftRevision: int | None = None
    search: Literal["ok", "failed"] | None = None  # the Source Reviewer's latest search for it
    searchAt: float | None = None
    searchCollections: list[str] = []
    iteration: int = 0


class Coverage4(Closed):
    searches: list[SearchEntry] = []
    gaps: list[Gap] = []  # the latest research pass's known gaps
    gapsIteration: int = 0
    questions: dict[str, QuestionCoverage] = {}


class Assessment(Closed):
    evidence: Ref
    decision: Literal["approved", "rejected", "unresolved"]
    checkedSourceRevision: int | None = None
    readRecord: RecordId | None = None
    verifiedScope: list[Id] = []
    reason: str = Field(min_length=1, max_length=4000)
    conflicts: list[Ref] = []
    issue: Literal["SOURCE_INVALID", "SOURCE_STALE", "SOURCE_CONFLICT", "EVIDENCE_MISSING"] | None = None


class StagedAssessments(Closed):
    op: str
    node: str
    attempt: int
    binding: str
    assessments: list[Assessment] = []
    searches: list[SearchRef] = []


class SourceDecision4(Closed):
    evidence: str
    sourceRef: str
    decision: Literal["approved", "rejected", "unresolved"]
    checkedSourceRevision: int | None = None
    verifiedScope: list[str] = []
    reason: str  # the Source Reviewer's rationale: for the gates only, never projected to the Writer
    conflicts: list[str] = []
    readRecord: str | None = None
    iteration: int = 0
    status: Literal["current", "invalidated", "superseded"] = "current"
    invalidatedBy: str | None = None


class Claim4(Closed):
    claimId: Id
    text: str = Field(min_length=1, max_length=8000)
    questionIds: list[Id] = Field(min_length=1)
    cites: list[Ref] = Field(min_length=1)
    dependsOnClaimIds: list[Id] = []


class Ineligible(Closed):
    claimId: str
    cite: str
    reason: Literal["unknown", "unapproved"]


class Draft4(Closed):
    revision: int = Field(ge=1)
    iteration: int = 0
    claims: list[Claim4] = []
    uncovered: list[Id] = []
    ineligible: list[Ineligible] = []  # citations flagged before the Final Reviewer is invoked


class ClaimVerdict4(Closed):
    claimId: Id
    decision: Literal["approved", "rejected"]


class ProposedFinding(Closed):
    type: Literal[WIKI_FINDING_TYPES]  # type: ignore[valid-type]
    claimIds: list[Id] = []
    evidence: list[Ref] = []
    questionIds: list[Id] = []
    missing: list[Id] = []
    scope: list[Id] = []
    condition: Id


class Judgment(Closed):
    questionId: Id
    judgment: Literal["covered", "unresolved"]
    claimIds: list[Id] = []


class StagedReview(Closed):
    op: str
    node: str
    attempt: int
    policy: str  # the review policy: the Final Reviewer's Skill revision
    draftRevision: int
    decisions: list[ClaimVerdict4] = []
    findings: list[ProposedFinding] = []
    coverage: list[Judgment] = []


class ClaimDecision4(Closed):
    claimId: str
    draftRevision: int
    decision: Literal["approved", "rejected"]
    fingerprint: str
    text: str
    questionIds: list[str] = []
    cites: list[str] = []
    dependsOn: dict[str, str] = {}  # prerequisite claim → its fingerprint when this decision was made
    policy: str
    status: Literal["current", "reopened", "superseded"] = "current"
    reused: bool = False
    iteration: int = 0
    reason: str | None = None  # why it was reopened: evidence, prerequisite, changed, freshness


class Progress4(Closed):
    fingerprint: str | None = None
    unchanged: int = Field(ge=0, default=0)
    researchDisabled: bool = False
    iteration: int = 0
    gate: str | None = None


class Freshness(Closed):
    at: float
    gate: str
    sources: dict[str, int] = {}  # sourceRef → the latest revision observed
    failed: list[str] = []
    invalidated: list[str] = []


# ---- role replies
class ResearchOut(Closed):
    evidence: list[EvidenceProposal] = []
    searches: list[SearchRef] = []
    gaps: list[Gap] = []


class SourceReviewOut(Closed):
    assessments: list[Assessment] = []
    searches: list[SearchRef] = []


class DraftOut(Closed):
    claims: list[Claim4] = []
    uncovered: list[Id] = []


class FinalReviewOut(Closed):
    decisions: list[ClaimVerdict4] = []
    findings: list[ProposedFinding] = []
    coverage: list[Judgment] = []


# --------------------------------------------------------------------------- fields
GATES = ("wiki.source_gate", "wiki.review_gate")
TRUSTED = (*GATES, "wiki.result")  # the runtime steps that may read engine-checked records
COVERAGE0: dict[str, Any] = {"searches": [], "gaps": [], "gapsIteration": 0, "questions": {}}
PROGRESS0: dict[str, Any] = {"fingerprint": None, "unchanged": 0, "researchDisabled": False, "iteration": 0, "gate": None}

FIELDS: dict[str, FieldSpec] = {f.name: f for f in (
    f4("question", str, "text", "The user's question.", input=True),
    f4("criticalQuestions", list[CriticalQuestion], "CriticalQuestion[]",
       "Decision-critical questions, each with a stable ID (Q1, Q2).", input=True),
    f4("sourceCollections", list[str], "text[]", "Source collections the roles may search and read.", input=True),
    f4("scope", RunScope, "RunScope", "The scope IDs the question is about and the run's permitted scope vocabulary.",
       input=True),
    f4("styleGuide", str, "text", "Optional style guidance for the Writer.", input=True),
    f4("evidence", list[Evidence4], "Evidence[]", "Every evidence revision submitted in the run (the inventory).",
       init=[], writers=("wiki.research",)),
    f4("submission", Submission | None, "Submission", "This pass's submission batch, bound to its research operation.",
       writers=("wiki.research",), readers=("wiki.source_review", *GATES)),
    f4("coverage", Coverage4, "Coverage", "Search log, known gaps and per-question coverage.", init=COVERAGE0,
       writers=("wiki.research", *GATES), readers=TRUSTED),
    f4("stagedAssessments", StagedAssessments | None, "StagedAssessments",
       "The Source Reviewer's pending assessments, bound to its operation and attempt.",
       writers=("wiki.source_review", "wiki.source_gate"), readers=("wiki.source_gate",)),
    f4("sourceDecisions", list[SourceDecision4], "SourceDecision[]", "Checked source decisions per evidence revision.",
       init=[], writers=GATES, readers=TRUSTED),
    f4("draft", Draft4 | None, "Draft", "The Writer's versioned draft.", writers=("wiki.write",)),
    f4("stagedReview", StagedReview | None, "StagedReview",
       "The Final Reviewer's pending decisions, bound to its operation and draft revision.",
       writers=("wiki.final_review", "wiki.review_gate"), readers=("wiki.review_gate",)),
    f4("claimDecisions", list[ClaimDecision4], "ClaimDecision[]", "Validated per-claim decisions and their status.",
       init=[], writers=GATES, readers=TRUSTED),
    f4("progress", Progress4, "Progress", "The last research fingerprint and the unchanged count.", init=PROGRESS0,
       writers=GATES, readers=GATES),
    f4("freshness", Freshness | None, "Freshness", "The gate's fresh observation of the cited originals.",
       writers=GATES, readers=TRUSTED),
)}


# --------------------------------------------------------------------------- pure helpers (plain JSON state)
def _sha(v: Any) -> str:
    s = v if isinstance(v, str) else json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(s.encode()).hexdigest()


def ref_of(e: dict[str, Any]) -> str:
    return f"{e['evidenceId']}@{e['revision']}"


def ev_index(st: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {ref_of(e): e for e in st.get("evidence") or []}


def current_decisions(st: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Evidence revision → its current source decision."""
    return {d["evidence"]: d for d in st.get("sourceDecisions") or [] if d["status"] == "current"}


def approved_refs(st: dict[str, Any]) -> set[str]:
    return {r for r, d in current_decisions(st).items() if d["decision"] == "approved"}


def crit_ids(inputs: dict[str, Any]) -> list[str]:
    return [q["id"] for q in inputs.get("criticalQuestions") or []]


def claim_fp(c: dict[str, Any]) -> str:
    return _sha({k: (sorted(c.get(k) or []) if k != "text" else c["text"])
                 for k in ("text", "questionIds", "cites", "dependsOnClaimIds")})[:16]


def draft_claims(st: dict[str, Any]) -> dict[str, dict[str, Any]]:
    d = st.get("draft") or {}
    return {c["claimId"]: c for c in d.get("claims") or []}


def current_claims(st: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Claim → its current claim decision."""
    return {d["claimId"]: d for d in st.get("claimDecisions") or [] if d["status"] == "current"}


def open_findings(st: dict[str, Any], types: tuple[str, ...] = WIKI_FINDING_TYPES) -> list[dict[str, Any]]:
    return [f for f in st.get("findings") or [] if f["status"] == "open" and f["type"] in types]


def project_finding(f: dict[str, Any]) -> dict[str, Any]:
    """§4.1: the closed record that crosses a role boundary (no reviewer prose, tool output or memory)."""
    return {"findingId": f["findingId"], "type": f["type"], "claimIds": f["claimIds"], "evidence": f["evidence"],
            "questionIds": f["questionIds"], "missing": f["missing"], "scope": f["scope"],
            "condition": f["condition"], "instruction": CONDITIONS.get(f["condition"], "")}


def add_finding(findings: list[dict[str, Any]], type_: str, *, claimIds=(), evidence=(), questionIds=(), missing=(),
                scope=(), condition: str | None = None, iteration: int = 0, draftRevision: int | None = None) -> str:
    """An engine-issued finding (F1, F2… in the run); an open one with the same issue is kept instead."""
    def key(t: str, ev, qs, ms) -> tuple:  # a defect of a revision is one issue, whoever reports it
        return (t, sorted(ev)) if t in ("SOURCE_STALE", "SOURCE_INVALID") and ev else (t, sorted(ev), sorted(qs), sorted(ms))

    k = key(type_, evidence, questionIds, missing)
    for f in findings:
        if f["status"] == "open" and key(f["type"], f["evidence"], f["questionIds"], f["missing"]) == k:
            f["claimIds"] = sorted(set(f["claimIds"]) | set(claimIds))
            f["questionIds"] = sorted(set(f["questionIds"]) | set(questionIds))
            return f["findingId"]
    fid = f"F{len(findings) + 1}"
    findings.append({"findingId": fid, "type": type_, "claimIds": sorted(set(claimIds)), "evidence": sorted(set(evidence)),
                     "questionIds": sorted(set(questionIds)), "missing": sorted(set(missing)), "scope": sorted(set(scope)),
                     "condition": condition or DEFAULT_CONDITION[type_], "status": "open", "iteration": iteration,
                     "draftRevision": draftRevision})
    return fid


def approved_content(st: dict[str, Any], refs: set[str] | None = None) -> set[tuple]:
    """What an approved evidence revision says, without its (regenerable) evidence ID."""
    idx, cur = ev_index(st), current_decisions(st)
    out = set()
    for r in approved_refs(st) if refs is None else refs:
        e = idx.get(r)
        if e is None:
            continue
        out.add((e["sourceRef"], e["sourceRevision"], e["locator"]["start"], e["locator"]["end"], _sha(e["quote"]),
                 tuple(sorted(cur[r]["verifiedScope"])) if r in cur else ()))
    return out


def research_fingerprint(st: dict[str, Any]) -> str:
    """§5.3: approved sources, revisions, locators, quote digests and verified scopes, and the open blocking issue
    types with their questions and missing requirements (IDs, times and ordering ignored)."""
    issues = sorted({(f["type"], tuple(sorted(f["questionIds"])), tuple(sorted(f["missing"]))) for f in open_findings(st)})
    return _sha({"approved": sorted(approved_content(st)), "issues": issues})[:32]


def compare(progress: dict[str, Any], fp: str) -> int:
    """The unchanged count after comparing `fp` with the last committed fingerprint."""
    if progress.get("fingerprint") is None:
        return 0
    return progress.get("unchanged", 0) + 1 if progress["fingerprint"] == fp else 0


def descendants(claims: dict[str, dict[str, Any]], roots: set[str]) -> set[str]:
    out = set(roots)
    grew = True
    while grew:
        grew = False
        for cid, c in claims.items():
            if cid not in out and set(c.get("dependsOnClaimIds") or []) & out:
                out.add(cid)
                grew = True
    return out


def settle_claims(st: dict[str, Any], iteration: int) -> list[str]:
    """Reopen every current approval whose claim changed or disappeared, whose citations are no longer current
    approved evidence, or whose prerequisites changed or lost approval (transitively). Returns the reopened claims."""
    claims = draft_claims(st)
    ok = approved_refs(st)
    reopened: list[str] = []
    changed = True
    while changed:
        changed = False
        cur = current_claims(st)
        for cid, d in cur.items():
            if d["decision"] != "approved":
                continue
            c = claims.get(cid)
            why = None
            if c is None:
                d["status"] = "superseded"
                changed = True
                continue
            if claim_fp(c) != d["fingerprint"]:
                why = "changed"
            elif any(r not in ok for r in d["cites"]):
                why = "evidence"
            else:
                for p, fp in d["dependsOn"].items():
                    pd = cur.get(p)
                    if pd is None or pd["decision"] != "approved" or p not in claims or claim_fp(claims[p]) != fp:
                        why = "prerequisite"
                        break
            if why:
                d["status"], d["reason"] = "reopened", why
                reopened.append(cid)
                changed = True
    return reopened


def surviving(st: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The closed set of releasable claims: current approved decisions matching the draft, citing current approved
    evidence, whose prerequisites also survive."""
    claims, ok = draft_claims(st), approved_refs(st)
    failed = set((st.get("freshness") or {}).get("failed") or [])  # a failed freshness lookup: not releasable
    idx = ev_index(st)
    ok = {r for r in ok if r in idx and idx[r]["sourceRef"] not in failed}
    cur = {cid: d for cid, d in current_claims(st).items() if d["decision"] == "approved" and cid in claims
           and claim_fp(claims[cid]) == d["fingerprint"] and all(r in ok for r in d["cites"])}
    changed = True
    while changed:
        changed = False
        for cid in list(cur):
            if any(p not in cur or claim_fp(claims[p]) != fp for p, fp in cur[cid]["dependsOn"].items()):
                del cur[cid]
                changed = True
    return {cid: claims[cid] for cid in cur}


def question_status(st: dict[str, Any], inputs: dict[str, Any], q: str, alive: dict[str, dict[str, Any]]) -> tuple[str, list[str]]:
    qc = ((st.get("coverage") or {}).get("questions") or {}).get(q) or {}
    support = sorted(cid for cid, c in alive.items() if q in c["questionIds"])
    if qc.get("judgment") == "covered" and support and qc.get("search") == "ok":
        return "covered", support
    return ("unresolved" if qc.get("judgment") else "open"), support


def recompute_coverage(st: dict[str, Any], inputs: dict[str, Any], iteration: int) -> None:
    alive = surviving(st)
    qs = st["coverage"].setdefault("questions", {})
    for q in crit_ids(inputs):
        qc = qs.setdefault(q, dict(QuestionCoverage().model_dump()))
        qc["status"], qc["claimIds"] = question_status(st, inputs, q, alive)
        qc["iteration"] = iteration


def recoverable(st: dict[str, Any], inputs: dict[str, Any]) -> bool:
    """A recoverable gap: a pending correction (a stale revision) or another permitted lookup the Researcher reported."""
    cov = st.get("coverage") or {}
    rec = {g["questionId"] for g in cov.get("gaps") or [] if g.get("recoverable")}
    for f in open_findings(st, RESEARCH_TYPES):
        if f["type"] == "SOURCE_STALE" or set(f["questionIds"]) & rec:
            return True
    qs = cov.get("questions") or {}
    return any(q in rec and (qs.get(q) or {}).get("status") != "covered" for q in crit_ids(inputs))


def resolve_findings(st: dict[str, Any], iteration: int, *, reviewed: bool) -> list[str]:
    """Close the findings a current state resolves: a stale or invalid revision once a newer revision of the same
    evidence is approved; a writing issue once a current review approves all its claims; a missing-evidence or
    conflict issue once its questions are covered."""
    ok = approved_refs(st)
    idx = ev_index(st)
    alive = surviving(st) if reviewed else {}
    claims = draft_claims(st)
    qs = (st.get("coverage") or {}).get("questions") or {}
    done = []
    for f in open_findings(st):
        t = f["type"]
        if t in ("SOURCE_STALE", "SOURCE_INVALID"):
            olds = [idx[e] for e in f["evidence"] if e in idx]
            fixed = bool(olds) and all(any(idx[r]["sourceRef"] == o["sourceRef"] and idx[r]["sourceRevision"] > o["sourceRevision"]
                                           for r in ok if r in idx) for o in olds)
        elif t in WRITER_TYPES:
            fixed = reviewed and all(c in alive or c not in claims for c in f["claimIds"])
        else:
            fixed = reviewed and bool(f["questionIds"]) and all((qs.get(q) or {}).get("status") == "covered" for q in f["questionIds"])
        if fixed:
            f["status"] = "resolved"
            f["iteration"] = iteration
            done.append(f["findingId"])
    return done


# --------------------------------------------------------------------------- runtime views (checked projections)
def _vocab(inputs: dict[str, Any]) -> set[str]:
    return set(((inputs.get("scope") or {}).get("vocabulary")) or [])


def _required(inputs: dict[str, Any]) -> set[str]:
    return set(((inputs.get("scope") or {}).get("required")) or [])


def checked_evidence(st: dict[str, Any], inputs: dict[str, Any]) -> list[dict[str, Any]]:
    """§5.3 rule 4: the approved evidence revisions as the gate checked them (no reviewer reasons, queries or logs)."""
    idx, req = ev_index(st), _required(inputs)
    out = []
    for r, d in sorted(current_decisions(st).items()):
        e = idx.get(r)
        if e is None or d["decision"] != "approved":
            continue
        out.append({"evidenceId": e["evidenceId"], "revision": e["revision"], "sourceRef": e["sourceRef"],
                    "sourceRevision": e["sourceRevision"], "locator": dict(e["locator"]), "quote": e["quote"],
                    "scope": list(d["verifiedScope"]), "background": not (set(d["verifiedScope"]) & req),
                    "questionIds": list(e["questionIds"])})
    return out


def research_brief(hc: Any) -> dict[str, Any]:
    st = hc.state
    revs: dict[str, int] = {}
    for e in st.get("evidence") or []:
        revs[e["evidenceId"]] = max(revs.get(e["evidenceId"], 0), e["revision"])
    return {"findings": [project_finding(f) for f in open_findings(st, RESEARCH_TYPES)],
            "inventory": [{"evidence": ref_of(e), "sourceRef": e["sourceRef"], "sourceRevision": e["sourceRevision"],
                           "decision": (current_decisions(st).get(ref_of(e)) or {}).get("decision")}
                          for e in st.get("evidence") or []],
            "latestRevisions": revs,
            "uncovered": [q for q in crit_ids(hc.inputs)
                          if (((st.get("coverage") or {}).get("questions") or {}).get(q) or {}).get("status") != "covered"]}


def submitted(hc: Any) -> list[dict[str, Any]]:
    st = hc.state
    sub, idx = st.get("submission") or {}, ev_index(st)
    return [{k: v for k, v in idx[r].items() if k != "iteration"} for r in sub.get("evidence") or [] if r in idx]


def claim_status(hc: Any) -> dict[str, Any]:
    st = hc.state
    out: dict[str, list[str]] = {"approved": [], "reopened": [], "rejected": []}
    latest: dict[str, dict[str, Any]] = {}
    for d in st.get("claimDecisions") or []:
        if d["status"] != "superseded":
            latest[d["claimId"]] = d
    for cid, d in sorted(latest.items()):
        out["reopened" if d["status"] == "reopened" else d["decision"]].append(cid)
    return out


def review_queue(st: dict[str, Any], policy: str) -> tuple[list[str], list[str]]:
    """(claims the Final Reviewer must decide, claims whose earlier approval is reusable) for the current draft."""
    claims, ok, cur = draft_claims(st), approved_refs(st), current_claims(st)
    hit = {c for f in open_findings(st) for c in f["claimIds"]}
    bad = {r for f in open_findings(st) for r in f["evidence"]}
    reuse = {cid for cid, c in claims.items()
             if (d := cur.get(cid)) and d["decision"] == "approved" and d["fingerprint"] == claim_fp(c)
             and d["policy"] == policy and all(r in ok for r in c["cites"]) and cid not in hit and not set(c["cites"]) & bad}
    changed = True
    while changed:
        changed = False
        for cid in list(reuse):
            d = cur[cid]
            if any(p not in reuse or claim_fp(claims[p]) != fp for p, fp in d["dependsOn"].items()):
                reuse.discard(cid)
                changed = True
    return [c for c in claims if c not in reuse], [c for c in claims if c in reuse]


def _policy(hc: Any, node: str) -> str:
    n = find_node(hc.run.definition, hc.run.loop, node)
    return n.get("skill") or FINAL_REVIEWER.skill_ref


def pending_review(hc: Any) -> dict[str, Any]:
    st = hc.state
    pending, reuse = review_queue(st, _policy(hc, hc.node))
    return {"pending": pending, "reusable": reuse, "ineligible": list((st.get("draft") or {}).get("ineligible") or [])}


VIEWS = (
    View("researchBrief", "ResearchBrief", "Open research findings (§4.1 projection), the inventory and uncovered questions.",
         research_brief, ("findings", "evidence", "sourceDecisions", "coverage")),
    View("submittedEvidence", "Evidence[]", "This pass's submission batch.", submitted, ("submission", "evidence")),
    View("checkedEvidence", "CheckedEvidence[]", "Approved evidence revisions and their verified scopes.",
         lambda hc: checked_evidence(hc.state, hc.inputs), ("evidence", "sourceDecisions")),
    View("openFindings", "FindingProjection[]", "Open findings as closed records with host-authored instructions.",
         lambda hc: [project_finding(f) for f in open_findings(hc.state)], ("findings",)),
    View("claimStatus", "ClaimStatus", "Which claims are approved, reopened or rejected.", claim_status, ("claimDecisions",)),
    View("reviewQueue", "ReviewQueue", "The claims to decide, the reusable approvals and the ineligible citations.",
         pending_review, ("draft", "claimDecisions", "sourceDecisions", "findings", "evidence")),
)


# --------------------------------------------------------------------------- roles
RESEARCHER = Role(
    "wiki.research", "Researcher",
    "You find evidence for the decision-critical questions in the run's permitted source collections and submit an "
    "evidence inventory with exact quotations, byte locators, scopes, search coverage and known gaps.",
    "wiki.research", 1, ("skills.load", "sources.search", "sources.read"), ("sources:run",))
SOURCE_REVIEWER = Role(
    "wiki.source_review", "Source Reviewer",
    "You independently retrieve and verify every submitted evidence revision and search for contradictory, "
    "superseding or missing sources for each decision-critical question.",
    "wiki.source_review", 2, ("skills.load", "sources.search", "sources.read"), ("sources:run",))
WRITER = Role(
    "wiki.write", "Writer",
    "You write a versioned draft answer from the approved evidence you are given, one cited claim per substantive point.",
    "wiki.write", 2, ("skills.load",))
FINAL_REVIEWER = Role(
    "wiki.final_review", "Final Reviewer",
    "You decide every changed or invalidated claim of the draft against the checked evidence and judge the coverage of "
    "every decision-critical question.",
    "wiki.final_review", 2, ("skills.load", "sources.read"), ("sources:run",))


def _binding(hc: Any) -> str:
    n = find_node(hc.run.definition, hc.run.loop, hc.node)
    role = hc.handler.role
    return f"{role.id}|{n.get('skill') or role.skill_ref}|{hc.node_path}"


def _fail(code: str, msg: str) -> Exception:
    from .engine import Fail

    return Fail(code, msg)


async def _read_source(hc: Any, ref: str, revision: int | None = None) -> dict[str, Any] | None:
    """The gate's own trusted read (retried on transient failures); None when the revision is inaccessible."""
    for _ in range(1 + SOURCE_RETRIES):
        try:
            return await hc.adapters.sources.read(ref, revision)
        except TransientError:
            continue
        except KeyError:
            return None
    return None


# --------------------------------------------------------------------------- research
def _check_research(hc: Any, outcome: str, out: ResearchOut) -> list[str]:
    st, crit, vocab = hc.state, set(crit_ids(hc.inputs)), _vocab(hc.inputs)
    known = set(ev_index(st))
    probs: list[str] = []
    seen: set[str] = set()
    for e in out.evidence:
        r = f"{e.evidenceId}@{e.revision}"
        if r in seen or r in known:
            probs.append(f"evidence {r} was already submitted: a resubmission is a new revision")
        seen.add(r)
        if e.locator.end <= e.locator.start:
            probs.append(f"evidence {r}: the locator is an empty byte range")
        if bad := [s for s in e.scope if s not in vocab]:
            probs.append(f"evidence {r}: scope {bad[0]!r} is not in the run's scope vocabulary")
        if bad := [q for q in e.questionIds if q not in crit]:
            probs.append(f"evidence {r}: {bad[0]!r} is not a critical question ID")
    own = {a["recordId"]: a for a in hc.audit_records(hc.op_id)
           if a["attempt"] == hc.op_attempt and a["role"] == RESEARCHER.id and a["action"] == "search"}
    for s in out.searches:
        if s.recordId not in own or own[s.recordId].get("questionId") != s.questionId:
            probs.append(f"search record {s.recordId} is not one of your searches for {s.questionId} in this operation")
    probs += [f"gap {g.questionId!r} is not a critical question ID" for g in out.gaps if g.questionId not in crit]
    return probs


def _run_research(hc: Any, outcome: str, out: ResearchOut) -> Result:
    st, it = hc.state, hc.iteration
    new = [dict(e.model_dump(mode="json"), iteration=it) for e in out.evidence]
    cov = copy.deepcopy(st.get("coverage") or COVERAGE0)
    recs = {a["recordId"]: a for a in hc.audit_records(hc.op_id)}
    for s in out.searches:
        a = recs[s.recordId]
        cov["searches"].append({"by": RESEARCHER.id, "questionId": s.questionId, "recordId": s.recordId,
                                "status": a["status"], "collections": a.get("collections") or [],
                                "results": a.get("results") or [], "at": a["at"], "iteration": it})
    cov["gaps"], cov["gapsIteration"] = [g.model_dump(mode="json") for g in out.gaps], it
    refs = [ref_of(e) for e in new]
    return Result("done", updates={"evidence": list(st.get("evidence") or []) + new, "coverage": cov,
                                   "submission": {"op": hc.op_id, "node": hc.node, "attempt": hc.op_attempt, "evidence": refs}},
                  note=f"submitted {', '.join(refs) or 'no new evidence'}", decision={"ids": {"evidence": refs}})


# --------------------------------------------------------------------------- source review
def verify_assessments(hc: Any, items: list[dict[str, Any]], assessments: list[dict[str, Any]],
                       searches: list[dict[str, Any]], op: str, attempt: int, binding: str) -> list[str]:
    """§5.3 rules 1-2: one assessment per submitted revision and one search per critical question, each backed by the
    active Source Reviewer's own audit record in this operation and attempt."""
    probs: list[str] = []
    allrecs = {a["recordId"]: a for a in hc.audit_records()}
    own = {k: a for k, a in allrecs.items() if a["operation"] == op and a["attempt"] == attempt
           and a["role"] == SOURCE_REVIEWER.id and a["binding"] == binding}
    by_ref = {ref_of(e): e for e in items}
    vocab, crit = _vocab(hc.inputs), crit_ids(hc.inputs)
    seen: set[str] = set()

    def whose(rid: str) -> str:
        a = allrecs.get(rid)
        if a is None:
            return f"record {rid} does not exist (fabricated)"
        if a["role"] != SOURCE_REVIEWER.id:
            return f"record {rid} belongs to {a['role']}, not to the Source Reviewer"
        return f"record {rid} belongs to another operation or attempt ({a['operation']} attempt {a['attempt']})"

    for a in assessments:
        r = a["evidence"]
        if r in seen:
            probs.append(f"duplicate decision for {r}")
            continue
        seen.add(r)
        e = by_ref.get(r)
        if e is None:
            probs.append(f"{r} is not in the submission batch")
            continue
        rid = a.get("readRecord")
        rec = own.get(rid or "")
        if not rid:
            probs.append(f"{r}: no read or failed read record of your own")
        elif rec is None or rec["action"] != "read":
            probs.append(f"{r}: {whose(rid)}" if rec is None else f"{r}: record {rid} is not a read")
        elif rec.get("sourceRef") != e["sourceRef"]:
            probs.append(f"{r}: record {rid} read {rec.get('sourceRef')}, not {e['sourceRef']}")
        elif a["decision"] == "approved":
            if rec["status"] != "ok":
                probs.append(f"{r}: an approval needs a successful read ({rid} failed)")
            elif rec.get("revision") != e["sourceRevision"] or a.get("checkedSourceRevision") != e["sourceRevision"]:
                probs.append(f"{r}: record {rid} read revision {rec.get('revision')}, the evidence cites "
                             f"{e['sourceRevision']} (checked {a.get('checkedSourceRevision')})")
        if bad := [s for s in a.get("verifiedScope") or [] if s not in vocab]:
            probs.append(f"{r}: scope {bad[0]!r} is not in the run's permitted scope vocabulary")
    probs += [f"missing decision for {r}" for r in by_ref if r not in seen]
    got: dict[str, int] = {}
    for s in searches:
        q, rid = s["questionId"], s["recordId"]
        got[q] = got.get(q, 0) + 1
        rec = own.get(rid)
        if q not in crit:
            probs.append(f"search for {q!r}, which is not a critical question")
        elif rec is None or rec["action"] != "search":
            probs.append(f"search for {q}: {whose(rid)}" if rec is None else f"search for {q}: {rid} is not a search")
        elif rec.get("questionId") != q:
            probs.append(f"search record {rid} is for {rec.get('questionId')}, not {q}")
    probs += [f"no search record of your own for {q} in this pass" for q in crit if got.get(q, 0) == 0]
    probs += [f"more than one search entry for {q}" for q, n in got.items() if n > 1]
    return probs


def _check_source_review(hc: Any, outcome: str, out: SourceReviewOut) -> list[str]:
    d = out.model_dump(mode="json")
    return verify_assessments(hc, submitted(hc), d["assessments"], d["searches"], hc.op_id, hc.op_attempt, _binding(hc))


def _run_source_review(hc: Any, outcome: str, out: SourceReviewOut) -> Result:
    d = out.model_dump(mode="json")
    staged = {"op": hc.op_id, "node": hc.node, "attempt": hc.op_attempt, "binding": _binding(hc), **d}
    return Result("done", updates={"stagedAssessments": staged},
                  note=f"assessed {len(d['assessments'])} evidence revisions, {len(d['searches'])} searches",
                  decision={"ids": {"evidence": {a["evidence"]: a["decision"] for a in d["assessments"]}}})


# --------------------------------------------------------------------------- the gates
def _scope_ids(v: Any) -> set[str]:
    if isinstance(v, dict):
        return {str(x) for x in v.values()}
    return {str(x) for x in v or []}


def _staged(hc: Any, st: dict[str, Any], field: str, what: str) -> dict[str, Any]:
    """A pending handoff, accepted only from its producer's operation in this iteration and its accepted attempt."""
    s = st.get(field)
    if not s or s["op"] != hc.producer_op(s["node"]) or hc.accepted_attempt(s["op"]) != s["attempt"]:
        raise _fail("invalid_output", f"{what} is not the accepted result of this iteration's operation (historical)")
    return s


async def observe_freshness(hc: Any, st: dict[str, Any], gate: str) -> list[str]:
    """§5.3 'Seal every answer': a fresh observation of the originals of every current approved evidence revision. A
    newer revision invalidates the evidence (SOURCE_STALE for the Researcher); a failed lookup keeps the claims that
    rely on it out of any release. Returns the invalidated evidence revisions."""
    idx, claims = ev_index(st), draft_claims(st)
    latest: dict[str, int] = {}
    failed: list[str] = []
    invalid: list[str] = []
    for r, d in sorted(current_decisions(st).items()):
        e = idx.get(r)
        if d["decision"] != "approved" or e is None:
            continue
        ref = e["sourceRef"]
        if ref not in latest and ref not in failed:
            got = await _read_source(hc, ref)
            if got is None:
                failed.append(ref)
            else:
                latest[ref] = int(got.get("latestRevision") or got.get("revision") or 0)
        if ref in failed or latest[ref] <= e["sourceRevision"]:
            continue
        d["status"], d["invalidatedBy"] = "invalidated", f"{ref}@{latest[ref]}"
        invalid.append(r)
        add_finding(st["findings"], "SOURCE_STALE", evidence=[r], questionIds=e["questionIds"],
                    claimIds=[c for c, x in claims.items() if r in x["cites"]], iteration=hc.iteration,
                    draftRevision=(st.get("draft") or {}).get("revision"))
    st["freshness"] = {"at": hc.now(), "gate": gate, "sources": latest, "failed": failed, "invalidated": invalid}
    return invalid


def _supersede(st: dict[str, Any], new: dict[str, Any], e: dict[str, Any]) -> None:
    idx = ev_index(st)
    for d in st["sourceDecisions"]:
        o = idx.get(d["evidence"])
        if d["status"] != "current" or o is None or d["evidence"] == new["evidence"]:
            continue
        if (o["evidenceId"] == e["evidenceId"] and o["revision"] < e["revision"]) or \
                (o["sourceRef"] == e["sourceRef"] and o["sourceRevision"] < e["sourceRevision"]):
            d["status"], d["invalidatedBy"] = "superseded", new["evidence"]


def _commit_progress(st: dict[str, Any], fp: str, count: int, it: int, gate: str) -> None:
    p = st.get("progress") or PROGRESS0
    st["progress"] = {"fingerprint": fp, "unchanged": count, "iteration": it, "gate": gate,
                      "researchDisabled": bool(p.get("researchDisabled")) or count >= UNCHANGED_LIMIT}


def _blocking(st: dict[str, Any], inputs: dict[str, Any]) -> bool:
    qs = (st.get("coverage") or {}).get("questions") or {}
    return bool(open_findings(st, RESEARCH_TYPES)) or any((qs.get(q) or {}).get("status") != "covered" for q in crit_ids(inputs))


def _rework(st: dict[str, Any]) -> bool:
    """A repairable writing issue: an open writing finding, or a reopened claim whose citations are still approved."""
    if open_findings(st, WRITER_TYPES):
        return True
    ok, claims = approved_refs(st), draft_claims(st)
    latest: dict[str, dict[str, Any]] = {}
    for d in st.get("claimDecisions") or []:
        if d["status"] != "superseded":
            latest[d["claimId"]] = d
    return any(d["status"] == "reopened" and cid in claims and all(r in ok for r in claims[cid]["cites"])
               for cid, d in latest.items())


async def _source_gate(hc: Any) -> Result:
    st, inputs, it = copy.deepcopy(hc.state), hc.inputs, hc.iteration
    _staged(hc, st, "submission", "the submission batch")
    staged = _staged(hc, st, "stagedAssessments", "the Source Reviewer's assessments")
    if not staged["binding"].startswith(SOURCE_REVIEWER.id + "|"):
        raise _fail("invalid_output", f"the assessments were not produced under the Source Reviewer ({staged['binding']})")
    items = submitted(hc)
    probs = verify_assessments(hc, items, staged["assessments"], staged["searches"], staged["op"], staged["attempt"],
                               staged["binding"])
    if probs:
        raise _fail("invalid_output", "; ".join(probs))
    before = approved_content(st)
    recs = {a["recordId"]: a for a in hc.audit_records(staged["op"])}
    idx, req = ev_index(st), _required(inputs)
    final: dict[str, str] = {}
    fresh: set[str] = set()
    for a in staged["assessments"]:
        r = a["evidence"]
        e, rec = idx[r], recs[a["readRecord"]]
        decision, issue, scope = a["decision"], a.get("issue"), list(a["verifiedScope"])
        if decision == "approved":
            src = await _read_source(hc, e["sourceRef"], e["sourceRevision"])
            if src is None:
                decision = "unresolved"  # an inaccessible revision prevents approval
            else:
                b = str(src.get("text", "")).encode()
                if hashlib.sha256(b).hexdigest() != rec.get("sha256") or \
                        b[e["locator"]["start"]:e["locator"]["end"]] != e["quote"].encode():
                    decision, issue = "rejected", issue or "SOURCE_INVALID"
                scope = [s for s in scope if s in _scope_ids(src.get("scope"))]  # checked against source metadata
        d = {"evidence": r, "sourceRef": e["sourceRef"], "decision": decision, "checkedSourceRevision": a.get("checkedSourceRevision"),
             "verifiedScope": scope, "reason": a["reason"], "conflicts": list(a.get("conflicts") or []),
             "readRecord": a["readRecord"], "iteration": it, "status": "current", "invalidatedBy": None}
        if decision == "approved":
            _supersede(st, d, e)
            if set(scope) & req:
                fresh.add(r)
        st["sourceDecisions"].append(d)
        final[r] = decision
        if issue:
            add_finding(st["findings"], issue, evidence=[r], questionIds=e["questionIds"], scope=scope, iteration=it)
    cov = st["coverage"]
    for s in staged["searches"]:
        rec = recs[s["recordId"]]
        cov["searches"].append({"by": SOURCE_REVIEWER.id, "questionId": s["questionId"], "recordId": s["recordId"],
                                "status": rec["status"], "collections": rec.get("collections") or [],
                                "results": rec.get("results") or [], "at": rec["at"], "iteration": it})
        qc = cov["questions"].setdefault(s["questionId"], QuestionCoverage().model_dump(mode="json"))
        qc["search"], qc["searchAt"], qc["searchCollections"] = rec["status"], rec["at"], rec.get("collections") or []
    invalid = await observe_freshness(hc, st, "source_gate")
    reopened = settle_claims(st, it)
    recompute_coverage(st, inputs, it)
    resolve_findings(st, it, reviewed=False)
    new_material = bool(approved_content(st, fresh & approved_refs(st)) - before)
    fp = research_fingerprint(st)
    count = compare(st["progress"], fp)
    research_left = not st["progress"].get("researchDisabled") and count < UNCHANGED_LIMIT
    if new_material or reopened:
        out, why = "usable", "new or changed approved material for the Writer"
    elif research_left and _blocking(st, inputs) and recoverable(st, inputs):
        out, why = "need_evidence", "a recoverable gap with research remaining"
    elif st.get("draft") and open_findings(st, WRITER_TYPES):
        out, why = "usable", "a pending repair on independently supported claims"
    else:
        out, why = "unresolved", "no new material and no recoverable gap with research remaining"
    if out != "usable":  # a forward to the Writer discards the provisional comparison
        _commit_progress(st, fp, count, it, "source_gate")
    st["stagedAssessments"] = None
    return Result(out, updates={k: st[k] for k in ("sourceDecisions", "findings", "coverage", "progress",
                                                   "stagedAssessments", "claimDecisions", "freshness")},
                  note=f"{why} (unchanged {count})",
                  decision={"unchanged": count, "fingerprint": fp,
                            "ids": {"evidence": final, "invalidated": invalid, "reopened": reopened}})


async def _review_gate(hc: Any) -> Result:
    st, inputs, it = copy.deepcopy(hc.state), hc.inputs, hc.iteration
    sr = _staged(hc, st, "stagedReview", "the Final Reviewer's decisions")
    draft = st.get("draft")
    if not draft or sr["draftRevision"] != draft["revision"]:
        raise _fail("invalid_output", f"the review is of draft revision {sr['draftRevision']}, not the current draft (historical)")
    claims, rev, policy = draft_claims(st), draft["revision"], sr["policy"]
    pending, reuse = review_queue(st, policy)
    decided = {v["claimId"]: v["decision"] for v in sr["decisions"]}
    if missing := [c for c in pending if c not in decided]:
        raise _fail("invalid_output", f"no decision for the changed or invalidated claims {', '.join(missing)}")
    ok, inel = approved_refs(st), {i["claimId"] for i in draft.get("ineligible") or []}
    for d in st["claimDecisions"]:
        if d["status"] == "current" and d["claimId"] in decided:
            d["status"] = "superseded"
    for cid, dec in decided.items():
        c = claims[cid]
        if dec == "approved" and (cid in inel or any(r not in ok for r in c["cites"])):
            dec = "rejected"  # a reviewer cannot override a failed citation check
            add_finding(st["findings"], "CITATION_ERROR", claimIds=[cid], evidence=[r for r in c["cites"] if r not in ok],
                        questionIds=c["questionIds"], iteration=it, draftRevision=rev)
        st["claimDecisions"].append({
            "claimId": cid, "draftRevision": rev, "decision": dec, "fingerprint": claim_fp(c), "text": c["text"],
            "questionIds": list(c["questionIds"]), "cites": list(c["cites"]),
            "dependsOn": {p: claim_fp(claims[p]) for p in c.get("dependsOnClaimIds") or []}, "policy": policy,
            "status": "current", "reused": False, "iteration": it, "reason": None})
    cur = current_claims(st)
    for cid in reuse:
        if cid not in decided:
            cur[cid]["reused"], cur[cid]["draftRevision"] = True, rev  # reuse recorded against the current draft
    for f in sr["findings"]:
        add_finding(st["findings"], f["type"], claimIds=f["claimIds"], evidence=f["evidence"], questionIds=f["questionIds"],
                    missing=f["missing"], scope=f["scope"], condition=f["condition"], iteration=it, draftRevision=rev)
    qs = st["coverage"]["questions"]
    for j in sr["coverage"]:
        qc = qs.setdefault(j["questionId"], QuestionCoverage().model_dump(mode="json"))
        qc["judgment"], qc["draftRevision"] = j["judgment"], rev
    invalid = await observe_freshness(hc, st, "review_gate")
    reopened = settle_claims(st, it)
    recompute_coverage(st, inputs, it)
    resolve_findings(st, it, reviewed=True)
    recompute_coverage(st, inputs, it)
    alive = surviving(st)
    if st.get("submission") is not None:  # a research round: compare against the last committed fingerprint
        fp = research_fingerprint(st)
        _commit_progress(st, fp, compare(st["progress"], fp), it, "review_gate")
    research_left = not st["progress"].get("researchDisabled")
    covered = all((qs.get(q) or {}).get("status") == "covered" for q in crit_ids(inputs))
    if covered and claims and set(alive) == set(claims) and not open_findings(st) and not st["freshness"]["failed"]:
        out, why = "approved", "every critical question is covered and every claim passed"
    elif research_left and _blocking(st, inputs) and recoverable(st, inputs):
        out, why = "need_evidence", "a recoverable source issue with research remaining"
    elif _rework(st):
        out, why = "rewrite", "a repairable writing issue"
    else:
        out, why = "unresolved", "no recoverable source issue or repairable writing issue remains"
    st["stagedReview"] = None
    return Result(out, updates={k: st[k] for k in ("claimDecisions", "findings", "coverage", "progress", "stagedReview",
                                                   "sourceDecisions", "freshness")},
                  note=why, decision={"unchanged": st["progress"]["unchanged"], "ids": {
                      "draft": rev, "claims": {cid: list(c["cites"]) for cid, c in claims.items()},
                      "approved": sorted(alive), "reopened": reopened, "invalidated": invalid,
                      "findings": sorted({f"{f['type']}:{','.join(f['evidence'] or f['questionIds'] or f['claimIds'])}"
                                          for f in open_findings(st)})}})


# --------------------------------------------------------------------------- writing and final review
def dependency_problems(claims: list[dict[str, Any]]) -> list[str]:
    """Unique claim IDs and an acyclic dependency graph with existing targets."""
    probs: list[str] = []
    ids = [c["claimId"] for c in claims]
    probs += [f"duplicate claim ID {c}" for c in sorted({c for c in ids if ids.count(c) > 1})]
    deps = {c["claimId"]: list(c.get("dependsOnClaimIds") or []) for c in claims}
    for cid, ds in deps.items():
        probs += [f"{cid} depends on {d}, which is not a claim of the draft" for d in ds if d not in deps]
    state: dict[str, int] = {}

    def visit(n: str, path: list[str]) -> list[str] | None:
        state[n] = 1
        for d in deps.get(n, []):
            if d not in deps:
                continue
            if state.get(d) == 1:
                return path + [n, d]
            if not state.get(d):
                if (cyc := visit(d, path + [n])) is not None:
                    return cyc
        state[n] = 2
        return None

    for n in deps:
        if not state.get(n) and (cyc := visit(n, [])) is not None:
            probs.append("dependency cycle " + " → ".join(cyc[cyc.index(cyc[-1]):]))
            break
    return probs


def _check_write(hc: Any, outcome: str, out: DraftOut) -> list[str]:
    crit = set(crit_ids(hc.inputs))
    claims = [c.model_dump(mode="json") for c in out.claims]
    probs = dependency_problems(claims)
    for c in claims:
        probs += [f"{c['claimId']}: {q!r} is not a critical question ID" for q in c["questionIds"] if q not in crit]
    probs += [f"uncovered {q!r} is not a critical question ID" for q in out.uncovered if q not in crit]
    return probs


def _run_write(hc: Any, outcome: str, out: DraftOut) -> Result:
    st = hc.state
    prev = st.get("draft") or {}
    claims = [c.model_dump(mode="json") for c in out.claims]
    known, ok = set(ev_index(st)), approved_refs(st)
    inel = [{"claimId": c["claimId"], "cite": r, "reason": "unknown" if r not in known else "unapproved"}
            for c in claims for r in c["cites"] if r not in ok]  # flagged before the Final Reviewer is invoked
    addressed = {q for c in claims for q in c["questionIds"]}
    uncovered = [q for q in crit_ids(hc.inputs) if q in set(out.uncovered) or q not in addressed]
    draft = {"revision": int(prev.get("revision") or 0) + 1, "iteration": hc.iteration, "claims": claims,
             "uncovered": uncovered, "ineligible": inel}
    return Result("done", updates={"draft": draft}, note=f"draft revision {draft['revision']}: {len(claims)} claims",
                  decision={"ids": {"draft": draft["revision"], "claims": {c["claimId"]: c["cites"] for c in claims},
                                    "uncovered": uncovered}})


def _check_final_review(hc: Any, outcome: str, out: FinalReviewOut) -> list[str]:
    st = hc.state
    if not st.get("draft"):
        return ["there is no draft to review"]
    claims, inventory = draft_claims(st), set(ev_index(st))
    crit, vocab = crit_ids(hc.inputs), _vocab(hc.inputs)
    pending, _ = review_queue(st, _policy(hc, hc.node))
    probs: list[str] = []
    ids = [v.claimId for v in out.decisions]
    probs += [f"duplicate decision for {c}" for c in sorted({c for c in ids if ids.count(c) > 1})]
    probs += [f"decision for {c}, which is not a claim of the draft" for c in ids if c not in claims]
    probs += [f"missing decision for the changed or invalidated claim {c}" for c in pending if c not in ids]
    qs = [j.questionId for j in out.coverage]
    probs += [f"missing coverage judgment for {q}" for q in crit if q not in qs]
    probs += [f"coverage judgment for {q!r}, which is not a critical question" for q in qs if q not in crit]
    probs += [f"more than one coverage judgment for {q}" for q in sorted({q for q in qs if qs.count(q) > 1})]
    for f in out.findings:
        if f.condition not in CONDITIONS:
            probs.append(f"finding {f.type}: {f.condition!r} is not a registered acceptance condition")
        probs += [f"finding {f.type}: {c} is not a claim of the draft" for c in f.claimIds if c not in claims]
        probs += [f"finding {f.type}: {r} is not a submitted evidence revision" for r in f.evidence if r not in inventory]
        probs += [f"finding {f.type}: {q!r} is not a critical question" for q in f.questionIds if q not in crit]
        probs += [f"finding {f.type}: scope {s!r} is not in the run's scope vocabulary" for s in f.scope if s not in vocab]
    return probs


def _run_final_review(hc: Any, outcome: str, out: FinalReviewOut) -> Result:
    d = out.model_dump(mode="json")
    rev = hc.state["draft"]["revision"]
    staged = {"op": hc.op_id, "node": hc.node, "attempt": hc.op_attempt, "policy": _policy(hc, hc.node),
              "draftRevision": rev, **d}
    return Result("done", updates={"stagedReview": staged}, note=f"reviewed draft revision {rev}",
                  decision={"ids": {"draft": rev, "decisions": {v["claimId"]: v["decision"] for v in d["decisions"]},
                                    "coverage": {j["questionId"]: j["judgment"] for j in d["coverage"]}}})


# --------------------------------------------------------------------------- the sealed result
def snapshot(st: dict[str, Any], inputs: dict[str, Any], reason: str) -> dict[str, Any]:
    """§5.3: only current approved claims with intact dependencies and exact citations, plus the unresolved question
    IDs (applied to every exit)."""
    alive, idx = surviving(st), ev_index(st)
    qs = (st.get("coverage") or {}).get("questions") or {}
    crit = crit_ids(inputs)
    status = {q: question_status(st, inputs, q, alive)[0] for q in crit}
    claims = []
    for c in (st.get("draft") or {}).get("claims") or []:
        if c["claimId"] not in alive:
            continue
        claims.append({"claimId": c["claimId"], "text": c["text"], "questionIds": list(c["questionIds"]),
                       "dependsOnClaimIds": list(c.get("dependsOnClaimIds") or []),
                       "citations": [{"evidence": r, "sourceRef": idx[r]["sourceRef"], "sourceRevision": idx[r]["sourceRevision"],
                                      "locator": dict(idx[r]["locator"]), "quote": idx[r]["quote"]} for r in c["cites"]]})
    fr = st.get("freshness") or {}
    return {"reason": reason, "question": inputs.get("question"), "draftRevision": (st.get("draft") or {}).get("revision"),
            "claims": claims, "coveredQuestions": [q for q in crit if status[q] == "covered"],
            "unresolvedQuestions": [q for q in crit if status[q] != "covered"],
            "judgments": {q: (qs.get(q) or {}).get("judgment") for q in crit},
            "freshness": {"observedAt": fr.get("at"), "gate": fr.get("gate"), "sources": dict(fr.get("sources") or {}),
                          "failed": list(fr.get("failed") or [])}}


def _seal(hc: Any, reason: str) -> dict[str, Any]:
    st, inputs = hc.state, hc.inputs
    snap = snapshot(st, inputs, reason)
    if reason == "approved":  # the privileged exit: verify the concrete records again
        claims = draft_claims(st)
        probs = [f"question {q} is not covered" for q in snap["unresolvedQuestions"]]
        if not claims or {c["claimId"] for c in snap["claims"]} != set(claims):
            probs.append("not every claim of the draft survives")
        probs += [f"finding {f['findingId']} ({f['type']}) is open" for f in open_findings(st)]
        if probs:
            raise _fail("invalid_output", "a full release needs every question covered: " + "; ".join(probs))
    return snap


def _render(hc: Any, sealed: dict[str, Any]) -> Result:
    claims = {c["claimId"]: [x["evidence"] for x in c["citations"]] for c in sealed["claims"]}
    return Result(hc.reason, output={"answer": sealed},
                  note=f"{len(claims)} claims; unresolved: {', '.join(sealed['unresolvedQuestions']) or 'none'}",
                  decision={"ids": {"claims": claims, "unresolved": sealed["unresolvedQuestions"]}})


def _historical(run: Any, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """§5.2 rule 5: an older asynchronous review result is acknowledged as historical only."""
    cur = (run.state.get("draft") or {}).get("revision")
    return (f"historical review {payload.get('reviewId')} of draft revision {payload.get('draftRevision')} "
            f"(current revision {cur}) acknowledged as historical: no decision changed, the invalidation stands",
            {"historical": True, "reviewId": payload.get("reviewId"), "draftRevision": payload.get("draftRevision")})


# --------------------------------------------------------------------------- registration
QIN = {"question": "input.question", "criticalQuestions": "input.criticalQuestions", "scope": "input.scope"}


def register(r: Registry) -> None:
    for v in VIEWS:
        r.view(v)
    r.event(EventSpec("wiki.review_result", ("runId",), ("runId", "reviewId"), acknowledge=_historical))
    r.add(Handler("wiki.research", "agent", "Research", "Find and submit evidence for the critical questions.",
                  inputs={**QIN, "sourceCollections": "input.sourceCollections", "brief": "view.researchBrief"},
                  writes=("evidence", "submission", "coverage"), outcomes=("done",), role=RESEARCHER,
                  output=ResearchOut, run=_run_research, check=_check_research))
    r.add(Handler("wiki.source_review", "agent", "Source review", "Verify every submitted evidence revision independently.",
                  inputs={**QIN, "sourceCollections": "input.sourceCollections", "evidence": "view.submittedEvidence"},
                  writes=("stagedAssessments",), outcomes=("done",), role=SOURCE_REVIEWER, output=SourceReviewOut,
                  run=_run_source_review, check=_check_source_review))
    r.add(Handler("wiki.source_gate", "task", "Source gate",
                  "Check the assessments against the audit records and sources, observe freshness and route (§5.3).",
                  inputs={"criticalQuestions": "input.criticalQuestions", "scope": "input.scope",
                          "submission": "state.submission", "assessments": "state.stagedAssessments",
                          "evidence": "state.evidence", "sourceDecisions": "state.sourceDecisions",
                          "claimDecisions": "state.claimDecisions", "findings": "state.findings",
                          "coverage": "state.coverage", "progress": "state.progress", "draft": "state.draft"},
                  writes=("sourceDecisions", "findings", "coverage", "progress", "stagedAssessments", "claimDecisions",
                          "freshness"), outcomes=("usable", "need_evidence", "unresolved"), run=_source_gate))
    r.add(Handler("wiki.write", "agent", "Write", "Write a versioned, cited draft from the approved evidence.",
                  inputs={**QIN, "styleGuide": "input.styleGuide", "draft": "state.draft",
                          "evidence": "view.checkedEvidence", "findings": "view.openFindings",
                          "claimStatus": "view.claimStatus"},
                  writes=("draft",), outcomes=("done",), role=WRITER, output=DraftOut, run=_run_write,
                  check=_check_write, optional=("styleGuide",)))
    r.add(Handler("wiki.final_review", "agent", "Final review", "Decide every changed claim and judge every question.",
                  inputs={**QIN, "draft": "state.draft", "evidence": "view.checkedEvidence", "queue": "view.reviewQueue",
                          "findings": "view.openFindings"},
                  writes=("stagedReview",), outcomes=("done",), role=FINAL_REVIEWER, output=FinalReviewOut,
                  run=_run_final_review, check=_check_final_review))
    r.add(Handler("wiki.review_gate", "task", "Review gate",
                  "Apply the review to the current draft, invalidate dependants, observe freshness and route (§5.3).",
                  inputs={"criticalQuestions": "input.criticalQuestions", "scope": "input.scope",
                          "review": "state.stagedReview", "draft": "state.draft", "submission": "state.submission",
                          "evidence": "state.evidence", "sourceDecisions": "state.sourceDecisions",
                          "claimDecisions": "state.claimDecisions", "findings": "state.findings",
                          "coverage": "state.coverage", "progress": "state.progress"},
                  writes=("claimDecisions", "findings", "coverage", "progress", "stagedReview", "sourceDecisions",
                          "freshness"), outcomes=("approved", "need_evidence", "rewrite", "unresolved"),
                  grants={"approved": (FULL_RELEASE,)}, run=_review_gate))
    r.add(Handler("wiki.result", "end", "Result", "Render exactly the sealed answer snapshot.",
                  inputs={"question": "input.question", "criticalQuestions": "input.criticalQuestions",
                          "draft": "state.draft", "evidence": "state.evidence", "sourceDecisions": "state.sourceDecisions",
                          "claimDecisions": "state.claimDecisions", "coverage": "state.coverage",
                          "findings": "state.findings", "freshness": "state.freshness"},
                  outcomes=("approved", "unresolved_evidence", "budget_exhausted"),
                  statuses={"approved": "completed", "unresolved_evidence": "partial", "budget_exhausted": "partial"},
                  privileged={"approved": FULL_RELEASE}, seal=_seal, run=_render))
