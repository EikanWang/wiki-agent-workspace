"""Wiki evidence review: the handlers of the `wiki-evidence-review` template (docs/WORKFLOWS.md).

Researcher → Source Reviewer → source gate → Writer → Final Reviewer → review gate, in one bounded loop. The gates
are deterministic code: they decide admissibility from the Source Reviewer's decisions, close findings when their
acceptance condition holds, invalidate evidence revisions and reopen every claim that depends on them, reuse an
earlier claim approval only when text, cited revisions and review policy are identical, route findings by owner
(evidence before writing) and stop after two consecutive research passes that change nothing.
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from .fields import (Claim, ClaimDecision, ClaimReview, ClaimVerdict, Closed, Coverage, Draft, Evidence, Finding,
                     ResearchPass, SearchCoverage, SourceDecision)
from .registry import EventSpec, Handler, Registry, Result, Role, View

RESEARCH_TYPES = ("SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT")
WRITER_TYPES = ("CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR")
INVALIDATING = ("SOURCE_INVALID", "SOURCE_STALE")
REVIEW_RESULT = "wiki.review_result"


# --------------------------------------------------------------------------- reply contracts
class ResearchOut(Closed):
    submitted: list[Evidence] = Field(default_factory=list)
    searchCoverage: SearchCoverage


class SourceReviewOut(Closed):
    decisions: list[SourceDecision]


class WriteOut(Closed):
    claims: list[Claim]
    uncovered: list[str] = Field(default_factory=list)


class FinalReviewOut(Closed):
    decisions: list[ClaimVerdict]
    findings: list[Finding] = Field(default_factory=list)


# --------------------------------------------------------------------------- reading the state
def _list(hc, name: str) -> list:
    return list(hc.get(name) or [])


def _invalid(hc) -> set[str]:
    cov: Coverage | None = hc.get("coverage")
    out = set(cov.invalidated) if cov else set()
    return out | {d.evidence for d in _list(hc, "sourceDecisions") if d.status == "invalidated"}


def _decision_of(hc) -> dict[str, SourceDecision]:
    """The latest decision per evidence revision."""
    out: dict[str, SourceDecision] = {}
    for d in _list(hc, "sourceDecisions"):
        out[d.evidence] = d
    return out


def _approved(hc) -> list[tuple[Evidence, SourceDecision]]:
    dec, bad = _decision_of(hc), _invalid(hc)
    return [(e, dec[e.ref]) for e in _list(hc, "evidence")
            if e.ref in dec and dec[e.ref].decision == "approved" and dec[e.ref].status == "current" and e.ref not in bad]


def _applicable(hc, d: SourceDecision) -> bool:
    want = hc.get("scope")
    return not (want and want.release) or d.verifiedScope.release == want.release


def _covered(hc) -> set[str]:
    return {sq for e, d in _approved(hc) if _applicable(hc, d) for sq in e.addresses}


def _policy(hc) -> str:
    r = hc.run.resolved.get("wiki.final_review") or {}
    return f"{r.get('skill', '?')}#{str(r.get('skill_sha256', ''))[:12]}"


def _reusable(hc, c: Claim, decisions: list[ClaimDecision], policy: str) -> ClaimDecision | None:
    for cd in reversed(decisions):
        if (cd.claimId == c.claimId and cd.decision == "approved" and cd.status == "current" and cd.text == c.text
                and cd.cites == c.cites and cd.policy == policy):
            return cd
    return None


def _open(hc, types: tuple[str, ...]) -> list[Finding]:
    return [f for f in _list(hc, "findings") if f.status == "open" and f.type in types]


def _dump(xs: list) -> list[dict[str, Any]]:
    return [x.model_dump(mode="json") for x in xs]


# --------------------------------------------------------------------------- views (runtime-computed handoffs)
def v_approved(hc) -> list[dict[str, Any]]:
    return [{"evidence": e.model_dump(mode="json"), "verifiedScope": d.verifiedScope.model_dump(mode="json"),
             "applicable": _applicable(hc, d)} for e, d in _approved(hc)]


def v_index(hc) -> list[dict[str, Any]]:
    dec, bad = _decision_of(hc), _invalid(hc)
    return [{"evidenceId": e.evidenceId, "revision": e.revision, "sourceRef": e.sourceRef, "sourceRevision": e.sourceRevision,
             "decision": dec[e.ref].decision if e.ref in dec else None, "invalidated": e.ref in bad} for e in _list(hc, "evidence")]


def v_research_findings(hc) -> list[dict[str, Any]]:
    return _dump(_open(hc, RESEARCH_TYPES))


def v_writer_findings(hc) -> list[dict[str, Any]]:
    return _dump(_open(hc, WRITER_TYPES))


def v_open_findings(hc) -> list[dict[str, Any]]:
    return _dump(_open(hc, RESEARCH_TYPES + WRITER_TYPES))


def v_previous(hc) -> dict[str, Any] | None:
    d: Draft | None = hc.get("draft")
    if d is None:
        return None
    reopened = sorted({cd.claimId for cd in _list(hc, "claimDecisions") if cd.status == "reopened" and cd.draftRevision == d.revision})
    return {"revision": d.revision, "claims": _dump(d.claims), "reopened": reopened, "uncovered": d.uncovered}


def _to_review(hc) -> list[Claim]:
    d: Draft | None = hc.get("draft")
    if d is None:
        return []
    decisions, policy = _list(hc, "claimDecisions"), _policy(hc)
    return [c for c in d.claims if _reusable(hc, c, decisions, policy) is None]


def v_to_review(hc) -> list[dict[str, Any]]:
    return _dump(_to_review(hc))


def v_cited(hc) -> list[dict[str, Any]]:
    d: Draft | None = hc.get("draft")
    refs = {r for c in (d.claims if d else []) for r in c.cites}
    dec = _decision_of(hc)
    return [{"evidence": e.model_dump(mode="json"), "decision": dec[e.ref].model_dump(mode="json") if e.ref in dec else None}
            for e in _list(hc, "evidence") if e.ref in refs]


def v_rules(hc) -> list[str]:
    ok = [e.ref for e, d in _approved(hc) if _applicable(hc, d)]
    rules = ["Every substantive factual claim cites at least one evidence revision.",
             "Cite only these approved revisions, within their verified scope: " + (", ".join(ok) or "(none)") + "."]
    bad = sorted(_invalid(hc))
    if bad:
        rules.append("Never cite these invalidated revisions: " + ", ".join(bad) + ".")
    return rules


def v_gaps(hc) -> list[str]:
    cov: Coverage | None = hc.get("coverage")
    return list(cov.gaps) if cov else []


# --------------------------------------------------------------------------- research
def research_check(hc, outcome: str, out: ResearchOut) -> list[str]:
    have = {e.ref for e in _list(hc, "evidence")}
    top: dict[str, int] = {}
    for e in _list(hc, "evidence"):
        top[e.evidenceId] = max(top.get(e.evidenceId, 0), e.revision)
    problems, seen = [], set()
    cols = hc.inputs.get("sourceCollections") or []
    for e in out.submitted:
        if e.ref in have or e.ref in seen:
            problems.append(f"{e.ref} was already submitted")
        seen.add(e.ref)
        if e.revision != top.get(e.evidenceId, 0) + 1:
            problems.append(f"{e.ref}: the next revision of {e.evidenceId} is {top.get(e.evidenceId, 0) + 1}")
        top[e.evidenceId] = max(top.get(e.evidenceId, 0), e.revision)
        if e.sourceRef.split("/", 1)[0] not in cols:
            problems.append(f"{e.ref}: {e.sourceRef} is outside the permitted collections")
        bad = [q for q in e.addresses if q not in {s.id for s in hc.get("subquestions")}]
        if bad:
            problems.append(f"{e.ref}: unknown subquestion {bad[0]}")
    return problems


def research_run(hc, outcome: str, out: ResearchOut) -> Result:
    ev = _list(hc, "evidence") + out.submitted
    return Result(outcome, {"submitted": _dump(out.submitted), "searchCoverage": out.searchCoverage.model_dump(mode="json"),
                            "evidence": _dump(ev)},
                  note=f"submitted {', '.join(e.ref for e in out.submitted) or 'nothing new'}",
                  decision={"submitted": [f"{e.ref} ← {e.sourceRef}@{e.sourceRevision}" for e in out.submitted],
                            "queries": out.searchCoverage.queries})


# --------------------------------------------------------------------------- source review
def source_precheck(hc) -> Result | None:
    if not _list(hc, "submitted"):
        return Result("done", {"reviewDecisions": []}, note="no new evidence revision to review")
    return None


def source_check(hc, outcome: str, out: SourceReviewOut) -> list[str]:
    want = [e.ref for e in _list(hc, "submitted")]
    got = [d.evidence for d in out.decisions]
    problems = []
    if sorted(want) != sorted(got) or len(set(got)) != len(got):
        problems.append(f"give exactly one decision for each submitted revision: {', '.join(want)}")
    return problems


def source_run(hc, outcome: str, out: SourceReviewOut) -> Result:
    old = [d for d in _list(hc, "sourceDecisions")]
    return Result(outcome, {"reviewDecisions": _dump(out.decisions), "sourceDecisions": _dump(old + out.decisions)},
                  note=", ".join(f"{d.evidence} {d.decision}" for d in out.decisions),
                  decision={d.evidence: {"decision": d.decision, "checkedSourceRevision": d.checkedSourceRevision,
                                         "verifiedScope": d.verifiedScope.model_dump(exclude_none=True)} for d in out.decisions})


# --------------------------------------------------------------------------- source gate
def _blocking_keys(findings: list[Finding], uncovered: list[str]) -> list[str]:
    keys = {f"missing:{sq}" for sq in uncovered}
    for f in findings:
        if f.type == "EVIDENCE_MISSING":
            keys |= {f"missing:{sq}" for sq in (f.subquestions or [f.missing or f.findingId])}
        else:
            keys |= {f"{f.type}:{r}" for r in (f.evidence or [f.findingId])}
    return sorted(keys)


async def source_gate(hc) -> Result:
    findings = _list(hc, "findings")
    approved = _approved(hc)
    admissible = sorted(e.ref for e, _ in approved)
    covered = _covered(hc)
    sqs = [s.id for s in hc.get("subquestions")]
    uncovered = [s for s in sqs if s not in covered]
    newest: dict[str, int] = {}
    for e, _ in approved:
        newest[e.evidenceId] = max(newest.get(e.evidenceId, 0), e.revision)
    closed = []
    for f in findings:
        if f.status != "open" or f.type not in RESEARCH_TYPES:
            continue
        if f.type == "EVIDENCE_MISSING":
            done = bool(f.subquestions) and all(s in covered for s in f.subquestions)
        else:
            done = bool(f.evidence) and all(newest.get(r.split("@")[0], 0) > int(r.split("@")[1]) for r in f.evidence)
        if done:
            f.status, f.closedBy = "closed", f"source_gate#{hc.iteration}"
            closed.append(f.findingId)
    blocking = _blocking_keys([f for f in findings if f.status == "open" and f.type in RESEARCH_TYPES], uncovered)
    cov: Coverage = hc.get("coverage") or Coverage()
    passes = [p for p in cov.passes if p.iteration != hc.iteration] + [ResearchPass(iteration=hc.iteration, admissible=admissible, blocking=blocking)]
    cov = Coverage(passes=passes, invalidated=cov.invalidated, gaps=uncovered)
    unresolved = [d for d in _list(hc, "reviewDecisions") if d.decision == "unresolved"]
    updates = {"findings": _dump(findings), "coverage": cov.model_dump(mode="json")}
    decision = {"admissible": admissible, "covered": sorted(covered), "uncovered": uncovered, "blocking": blocking,
                "closedFindings": closed}
    if unresolved:
        return Result("unresolved", updates, note="unresolved source conflict: " + ", ".join(d.evidence for d in unresolved),
                      decision=decision)
    if len(passes) >= 2 and blocking and passes[-2].admissible == admissible and passes[-2].blocking == blocking:
        return Result("unresolved", updates, decision=decision,
                      note="two consecutive research passes with unchanged admissible evidence and blocking findings")
    if covered:
        return Result("usable", updates, decision=decision,
                      note="approved evidence covers " + ", ".join(sorted(covered)) + (f"; gaps: {', '.join(uncovered)}" if uncovered else ""))
    return Result("need_evidence", updates, decision=decision, note="no approved evidence applies to the question yet")


# --------------------------------------------------------------------------- write
def write_check(hc, outcome: str, out: WriteOut) -> list[str]:
    ok = {e.ref for e, d in _approved(hc) if _applicable(hc, d)}
    problems = []
    ids = [c.claimId for c in out.claims]
    if len(set(ids)) != len(ids):
        problems.append("claim ids must be unique")
    problems.extend(f"{c.claimId} cites {r}, which is not an approved revision in the question's scope"
                    for c in out.claims for r in c.cites if r not in ok)
    prev = v_previous(hc)
    if prev:
        touched = set(prev["reopened"]) | {cid for f in _open(hc, WRITER_TYPES) for cid in f.claims}
        mine = {c.claimId: c for c in out.claims}
        for pc in prev["claims"]:
            if pc["claimId"] in touched or not all(r in ok for r in pc["cites"]):
                continue
            c = mine.get(pc["claimId"])
            if c is None or c.text != pc["text"] or c.cites != pc["cites"]:
                problems.append(f"{pc['claimId']} is unaffected by this rework: keep it unchanged, with the same id")
    return problems


def write_run(hc, outcome: str, out: WriteOut) -> Result:
    prev: Draft | None = hc.get("draft")
    d = Draft(revision=(prev.revision + 1) if prev else 1, claims=out.claims, uncovered=out.uncovered)
    return Result(outcome, {"draft": d.model_dump(mode="json")}, note=f"draft revision {d.revision}: "
                  + ", ".join(f"{c.claimId} → {'+'.join(c.cites)}" for c in d.claims),
                  decision={"draftRevision": d.revision, "cites": {c.claimId: c.cites for c in d.claims}, "uncovered": d.uncovered})


# --------------------------------------------------------------------------- final review
def final_precheck(hc) -> Result | None:
    d: Draft | None = hc.get("draft")
    if d is not None and not _to_review(hc):
        return Result("done", {"claimReview": {"draftRevision": d.revision, "decisions": [], "findings": []}},
                      note="every claim's earlier approval is reused (same text, citations and policy)")
    return None


def final_check(hc, outcome: str, out: FinalReviewOut) -> list[str]:
    want = sorted(c.claimId for c in _to_review(hc))
    got = [v.claimId for v in out.decisions]
    problems = []
    if sorted(got) != want:
        problems.append(f"decide each claim to review exactly once: {', '.join(want)}")
    d: Draft = hc.get("draft")
    claims = {c.claimId for c in d.claims}
    refs = {e.ref for e in _list(hc, "evidence")}
    used = {f.findingId for f in _list(hc, "findings")}
    for f in out.findings:
        if f.findingId in used:
            problems.append(f"finding id {f.findingId} is already used")
        used.add(f.findingId)
        if any(c not in claims for c in f.claims):
            problems.append(f"{f.findingId} names a claim that is not in draft revision {d.revision}")
        if any(r not in refs for r in f.evidence):
            problems.append(f"{f.findingId} names an evidence revision that does not exist")
    return problems


def final_run(hc, outcome: str, out: FinalReviewOut) -> Result:
    d: Draft = hc.get("draft")
    r = ClaimReview(draftRevision=d.revision, decisions=out.decisions,
                    findings=[f.model_copy(update={"draftRevision": d.revision, "status": "open"}) for f in out.findings])
    return Result(outcome, {"claimReview": r.model_dump(mode="json")},
                  note=", ".join(f"{v.claimId} {v.decision}" for v in out.decisions) + "".join(
                      f"; {f.type} {'/'.join(f.evidence or f.claims or f.subquestions)}" for f in out.findings),
                  decision={"draftRevision": d.revision, "decisions": {v.claimId: v.decision for v in out.decisions},
                            "findings": [f.findingId + ":" + f.type for f in out.findings]})


# --------------------------------------------------------------------------- review gate
async def review_gate(hc) -> Result:
    d: Draft = hc.get("draft")
    review: ClaimReview = hc.get("claimReview")
    policy = _policy(hc)
    decisions = _list(hc, "claimDecisions")
    findings = _list(hc, "findings")
    decision: dict[str, Any] = {"draftRevision": d.revision, "policy": policy}
    notes = []
    verdicts = {}
    if review.draftRevision != d.revision:
        notes.append(f"the review of draft revision {review.draftRevision} is historical (current: {d.revision})")
        decision["historicalReview"] = review.draftRevision
    else:
        verdicts = {v.claimId: v for v in review.decisions}
        findings += list(review.findings)
    for cd in decisions:  # approvals of other draft revisions are history; never used for this draft
        if cd.draftRevision != d.revision and cd.status == "current":
            cd.status = "stale"
    reused, current = [], []
    for c in d.claims:
        v = verdicts.get(c.claimId)
        if v is not None:
            current.append(ClaimDecision(claimId=c.claimId, draftRevision=d.revision, decision=v.decision, text=c.text,
                                         cites=c.cites, policy=policy))
            continue
        prev = _reusable(hc, c, [x for x in _list(hc, "claimDecisions")], policy)
        if prev is not None:
            current.append(prev.model_copy(update={"draftRevision": d.revision, "status": "current"}))
            reused.append(c.claimId)
    decisions = [cd for cd in decisions if cd.draftRevision != d.revision] + current
    # invalidate evidence revisions, and reopen every claim that cites them (unchanged wording included)
    sdecs = _list(hc, "sourceDecisions")
    cov: Coverage = hc.get("coverage") or Coverage()
    bad = ({r for f in review.findings if f.type in INVALIDATING for r in f.evidence}
           if review.draftRevision == d.revision else set())
    for sd in sdecs:
        if sd.evidence in bad:
            sd.status = "invalidated"
    invalidated = sorted(set(cov.invalidated) | bad)
    reopened = sorted({c.claimId for c in d.claims if set(c.cites) & set(invalidated)})
    for cd in decisions:
        if cd.draftRevision == d.revision and cd.claimId in reopened:
            cd.status = "reopened"
    cov = cov.model_copy(update={"invalidated": invalidated})
    ok = {cd.claimId for cd in decisions if cd.draftRevision == d.revision and cd.status == "current" and cd.decision == "approved"}
    for f in findings:
        if f.status == "open" and f.type in WRITER_TYPES and f.claims and all(c in ok for c in f.claims):
            f.status, f.closedBy = "closed", f"review_gate#{hc.iteration}"
    open_research = [f for f in findings if f.status == "open" and f.type in RESEARCH_TYPES]
    open_writer = [f for f in findings if f.status == "open" and f.type in WRITER_TYPES]
    updates = {"claimDecisions": _dump(decisions), "findings": _dump(findings), "sourceDecisions": _dump(sdecs),
               "coverage": cov.model_dump(mode="json")}
    decision |= {"approved": sorted(ok), "reused": reused, "invalidated": sorted(bad), "reopened": reopened,
                 "openFindings": [f"{f.findingId}:{f.type}" for f in open_research + open_writer]}
    if bad:
        notes.append(f"invalidated {', '.join(sorted(bad))}; reopened {', '.join(reopened)}")
    if reused:
        notes.append(f"reused the approval of {', '.join(reused)}")
    known_conflicts = {sd.evidence for sd in sdecs if sd.conflicts and sd.decision != "approved"}
    if any(f.type == "SOURCE_CONFLICT" and set(f.evidence) & known_conflicts for f in open_research):
        return Result("unresolved", updates, note="; ".join(notes + ["a known source conflict remains unresolved"]), decision=decision)
    if open_research:
        return Result("need_evidence", updates, decision=decision, note="; ".join(
            notes + ["evidence findings go to the Researcher first" + (" (writer findings kept)" if open_writer else "")]))
    covered = _covered(hc)
    if open_writer:
        need = {sq for f in open_writer for c in d.claims if c.claimId in f.claims for sq in c.subquestions}
        if need <= covered:
            return Result("rewrite", updates, note="; ".join(notes + ["claim findings go to the Writer"]), decision=decision)
        return Result("need_evidence", updates, decision=decision,
                      note="; ".join(notes + ["the approved evidence cannot support the corrected claims"]))
    if cov.gaps:
        return Result("need_evidence", updates, decision=decision, note="; ".join(notes + [f"uncovered: {', '.join(cov.gaps)}"]))
    if d.claims and all(c.claimId in ok for c in d.claims):
        return Result("approved", updates, decision=decision, note="; ".join(notes + [f"draft revision {d.revision} passes"]))
    return Result("rewrite", updates, decision=decision, note="; ".join(notes + ["rejected claims go back to the Writer"]))


# --------------------------------------------------------------------------- result
async def result(hc) -> Result:
    d: Draft | None = hc.get("draft")
    decisions = _list(hc, "claimDecisions")
    ev = {e.ref: e for e in _list(hc, "evidence")}
    dec = _decision_of(hc)
    bad = _invalid(hc)
    sources = hc.adapters.sources
    published, held = [], []
    for c in (d.claims if d else []):
        cd = next((x for x in reversed(decisions) if x.claimId == c.claimId and x.draftRevision == d.revision), None)  # type: ignore[union-attr]
        why = None
        if cd is None or cd.decision != "approved" or cd.status != "current":
            why = "not approved for the current draft" if cd is None or cd.decision != "approved" else f"approval is {cd.status}"
        elif cd.text != c.text or cd.cites != c.cites:
            why = "the approval was for other text or citations"
        else:
            for r in c.cites:
                e = ev.get(r)
                if e is None or r in bad or dec.get(r) is None or dec[r].decision != "approved":
                    why = f"{r} is not current approved evidence"
                    break
                if sources is not None:  # checked again at publication time
                    latest = await sources.read(e.sourceRef)
                    if str(latest["revision"]) != str(e.sourceRevision) and e.quote not in latest["text"]:
                        why = f"{e.sourceRef} changed after {r} was approved"
                        break
        cites = [{"ref": r, "sourceRef": ev[r].sourceRef, "sourceRevision": ev[r].sourceRevision, "quote": ev[r].quote,
                  "locator": ev[r].locator} for r in c.cites if r in ev]
        (held if why else published).append({"claimId": c.claimId, "text": c.text, "cites": cites, "subquestions": c.subquestions,
                                             **({"reason": why} if why else {})})
    answered = {sq for c in published for sq in c["subquestions"]}
    unresolved_q = [{"id": s.id, "text": s.text} for s in hc.get("subquestions") if s.id not in answered]
    open_f = [f.model_dump(mode="json", exclude_none=True) for f in _list(hc, "findings") if f.status == "open"]
    content = {"question": hc.inputs.get("question"), "draftRevision": d.revision if d else None,
               "claims": published, "unresolved": {"questions": unresolved_q, "claims": held}}
    arts = []
    pub = hc.adapters.publisher
    if pub is not None:
        got = await hc.once("publish", lambda: pub.publish(hc.run.id, content, f"{hc.op_id}/publish"),
                            lambda: pub.find(f"{hc.op_id}/publish"))
        arts.append({"kind": "answer", "ref": got["ref"], "url": got.get("url"), "data": {"claims": [c["claimId"] for c in published]}})
    out = {**content, "openFindings": open_f, "iteration": hc.iteration,
           "evidenceUsed": sorted({x["ref"] for c in published for x in c["cites"]}),
           "lastVerifiedState": {"approvedEvidence": sorted(e.ref for e, _ in _approved(hc))}}
    return Result(hc.run.exit_reason or "approved", output=out, artifacts=arts,
                  note=f"published {', '.join(c['claimId'] for c in published) or 'no claim'}"
                       + (f"; unresolved: {', '.join(q['id'] for q in unresolved_q)}" if unresolved_q else ""),
                  decision={"published": {c["claimId"]: [x["ref"] for x in c["cites"]] for c in published},
                            "held": {c["claimId"]: c["reason"] for c in held}})


# --------------------------------------------------------------------------- late asynchronous review results
def acknowledge_review(run, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A review result that arrives outside the final_review node (e.g. a late reviewer of an earlier iteration) is
    recorded as history: it never closes findings, approves claims or publishes."""
    st = run.state
    draft = st.get("draft") or {}
    cur = draft.get("revision")
    invalid = set((st.get("coverage") or {}).get("invalidated") or [])
    reasons = []
    rev = payload.get("draftRevision")
    if rev != cur:
        reasons.append(f"draft revision {rev} is not the current draft ({cur})")
    stale_cites = sorted({r for c in draft.get("claims") or [] for r in c.get("cites") or [] if r in invalid})
    if stale_cites:
        reasons.append(f"it approves claims citing invalidated {', '.join(stale_cites)}")
    reopened = sorted({cd["claimId"] for cd in st.get("claimDecisions") or [] if cd.get("status") == "reopened"})
    if reopened:
        reasons.append(f"{', '.join(reopened)} are reopened")
    if not reasons:
        reasons.append("reviews of record come only from the final_review node")
    return ("historical only: " + "; ".join(reasons),
            {"historical": True, "draftRevision": rev, "currentDraftRevision": cur, "iteration": payload.get("iteration"),
             "reasons": reasons})


# --------------------------------------------------------------------------- registration
RESEARCHER = Role("wiki.researcher", "Researcher", "You gather evidence for the question from the permitted sources.",
                  "wiki-research", 1, ("skills.load", "sources.search", "sources.read"), ("sources:run",))
SOURCE_REVIEWER = Role("wiki.source_reviewer", "Source Reviewer",
                       "You independently verify each submitted evidence revision against its original source.",
                       "wiki-source-review", 1, ("skills.load", "sources.search", "sources.read"), ("sources:run",))
WRITER = Role("wiki.writer", "Writer", "You write the answer from approved evidence only, citing exact revisions.",
              "wiki-write", 1, ("skills.load",))
FINAL_REVIEWER = Role("wiki.final_reviewer", "Final Reviewer",
                      "You check each claim of the draft against its cited evidence and the question's scope.",
                      "wiki-final-review", 1, ("skills.load", "sources.search", "sources.read"), ("sources:run",))
ASKED = {"question": "question", "subquestions": "subquestions", "scope": "scope"}


def register(r: Registry) -> None:
    for v in (View("approvedEvidence", "ApprovedEvidence[]", "Approved, current evidence revisions with their verified scope.", v_approved),
              View("evidenceIndex", "EvidenceIndex[]", "Every evidence revision submitted, its decision and invalidation.", v_index),
              View("researchFindings", "Finding[]", "Open findings the Researcher owns.", v_research_findings),
              View("writerFindings", "Finding[]", "Open findings the Writer owns.", v_writer_findings),
              View("openFindings", "Finding[]", "Every open finding.", v_open_findings),
              View("previousDraft", "DraftContext", "The current draft and its reopened claims.", v_previous),
              View("claimsToReview", "Claim[]", "Claims without a reusable approval (changed, new or reopened).", v_to_review),
              View("citedEvidence", "CitedEvidence[]", "The evidence revisions the draft cites, with their decisions.", v_cited),
              View("citationRules", "text[]", "The citation constraints that apply to the draft.", v_rules),
              View("coverageGaps", "text[]", "Subquestions no approved evidence covers.", v_gaps)):
        r.view(v)
    r.add(Handler("wiki.research", "agent", "Research", "Submit versioned evidence revisions, search coverage and gaps.",
                  {**ASKED, "sourceCollections": "sourceCollections", "findings": "view:researchFindings",
                   "known": "view:evidenceIndex"},
                  writes=("submitted", "searchCoverage", "evidence"), outcomes=("done",), role=RESEARCHER, output=ResearchOut,
                  run=research_run, check=research_check))
    r.add(Handler("wiki.source_review", "agent", "Source review", "One decision per submitted evidence revision.",
                  {**ASKED, "sourceCollections": "sourceCollections", "submitted": "submitted", "findings": "view:researchFindings"},
                  writes=("reviewDecisions", "sourceDecisions"), outcomes=("done",), role=SOURCE_REVIEWER, output=SourceReviewOut,
                  run=source_run, check=source_check, precheck=source_precheck))
    r.add(Handler("wiki.source_gate", "task", "Source gate",
                  "Admissible evidence, coverage and research passes; closes satisfied evidence findings.",
                  {**ASKED, "evidence": "evidence", "sourceDecisions": "sourceDecisions", "reviewDecisions": "reviewDecisions",
                   "findings": "findings", "coverage": "coverage"},
                  writes=("findings", "coverage"), outcomes=("usable", "need_evidence", "unresolved"), run=source_gate))
    r.add(Handler("wiki.write", "agent", "Write", "A versioned draft of cited claims from approved evidence.",
                  {**ASKED, "approved": "view:approvedEvidence", "findings": "view:writerFindings", "previous": "view:previousDraft",
                   "citationRules": "view:citationRules", "gaps": "view:coverageGaps"},
                  writes=("draft",), outcomes=("done",), role=WRITER, output=WriteOut, run=write_run, check=write_check))
    r.add(Handler("wiki.final_review", "agent", "Final review", "Per-claim decisions and structured findings.",
                  {**ASKED, "draft": "draft", "claimsToReview": "view:claimsToReview", "evidence": "view:citedEvidence",
                   "findings": "view:openFindings"},
                  writes=("claimReview",), outcomes=("done",), role=FINAL_REVIEWER, output=FinalReviewOut, run=final_run,
                  check=final_check, precheck=final_precheck))
    r.add(Handler("wiki.review_gate", "task", "Review gate",
                  "Claim decisions, invalidation of dependencies, routing of findings by owner.",
                  {**ASKED, "draft": "draft", "claimReview": "claimReview", "claimDecisions": "claimDecisions",
                   "findings": "findings", "sourceDecisions": "sourceDecisions", "coverage": "coverage"},
                  writes=("claimDecisions", "findings", "sourceDecisions", "coverage"),
                  outcomes=("approved", "need_evidence", "rewrite", "unresolved"), run=review_gate))
    r.add(Handler("wiki.result", "end", "Result", "Publishes verified claims whose dependencies are current; flags the rest.",
                  {**ASKED, "draft": "draft", "claimDecisions": "claimDecisions", "evidence": "evidence", "findings": "findings"},
                  statuses={"approved": "completed", "unresolved_evidence": "partial", "budget_exhausted": "partial"},
                  run=result, external=("publish",)))
    r.event(EventSpec(REVIEW_RESULT, ("runId",), ("runId", "reviewId", "draftRevision"), acknowledge=acknowledge_review))
