"""The field catalogue of registry release `reference@4`: shared closed types, plus the Wiki and performance parts
(`wiki4.FIELDS`, `perf4.FIELDS`), merged by `build()`.

Every state field has an `init` (the value it starts each loop iteration with: lists and maps empty, records null) and
may name the handlers that may read or write it; engine-owned records (deadlines, reservations, sealed outputs and
intents) live outside the state in the run ledger and are not fields.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .fields import Closed, FieldSpec

# The issue types a finding may carry (§4.1: an enumerated issue type). Wiki types route by ownership (§5.2 rule 4);
# the performance types record measured or operational dispositions for the analyst's projection.
WIKI_FINDING_TYPES = ("SOURCE_INVALID", "SOURCE_STALE", "EVIDENCE_MISSING", "SOURCE_CONFLICT",
                      "CLAIM_OVERREACH", "CLAIM_MISREAD", "CITATION_ERROR")
PERF_FINDING_TYPES = ("CANDIDATE_REJECTED", "GUARD_REGRESSION", "CORRECTNESS_FAILED", "INSUFFICIENT_IMPROVEMENT",
                      "MEASUREMENT_INVALID", "BASE_DRIFT", "PR_DISPOSITION")
FINDING_TYPES = WIKI_FINDING_TYPES + PERF_FINDING_TYPES


class Finding4(Closed):
    """A structured finding (the engine-issued `findingId`; free-form prose stays with the producing role)."""

    findingId: str = Field(min_length=1, max_length=40)
    type: Literal[FINDING_TYPES]  # type: ignore[valid-type]
    claimIds: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)  # affected evidence revisions (E12@1) or plan ids
    questionIds: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)  # missing evidence requirements
    scope: list[str] = Field(default_factory=list)  # scope ids from the run's vocabulary
    condition: str = Field(min_length=1, max_length=64)  # a registered acceptance-condition code
    status: Literal["open", "resolved", "superseded"] = "open"
    iteration: int = Field(ge=0, default=0)
    draftRevision: int | None = None


def f4(name: str, t: Any, type_name: str, doc: str, *, input: bool = False, init: Any = None,
       readers: tuple[str, ...] | None = None, writers: tuple[str, ...] | None = None,
       seed: str | None = None) -> FieldSpec:
    return FieldSpec(name, t, type_name, doc, input, init, readers, writers, seed)


COMMON: dict[str, FieldSpec] = {f.name: f for f in (
    # carried by both reference loops; only the gates and the trusted validation steps commit findings
    f4("findings", list[Finding4], "Finding[]", "Structured findings and their status (engine-issued ids).", init=[],
       writers=("wiki.source_gate", "wiki.review_gate", "perf.validate_candidate", "perf.verify_and_promote",
                "perf.select_plan")),
)}


def build(*parts: dict[str, FieldSpec]) -> dict[str, FieldSpec]:
    out: dict[str, FieldSpec] = dict(COMMON)
    for p in parts:
        for k, v in p.items():
            assert k not in out or out[k] is v, f"field {k!r} is defined twice in reference@4"
            out[k] = v
    return out
