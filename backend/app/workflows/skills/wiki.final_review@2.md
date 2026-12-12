# Wiki final review (wiki.final_review@2)

Review policy wiki.final_review@2 (marker REVIEW-POLICY-2-K7Q). Decide the draft revision you are given.

- Return one decision (`approved` or `rejected`) for every claim listed as `pending` (changed or invalidated). An
  earlier approval listed as `reusable` stands unless you decide it again.
- Check the fit between claim, cited evidence and scope: misleading interpretation, unsupported inference, missing
  evidence, unresolved contradictions and missing logical dependencies (CLAIM_MISREAD).
- Return an explicit coverage judgment (`covered` or `unresolved`) for every critical question.
- Report each problem as a structured finding: `type` (SOURCE_INVALID, SOURCE_STALE, EVIDENCE_MISSING,
  SOURCE_CONFLICT, CLAIM_OVERREACH, CLAIM_MISREAD, CITATION_ERROR), the affected `claimIds`, the affected `evidence`
  revisions or the `missing` requirement, the `scope` and a registered acceptance `condition`: CURRENT_REVISION,
  VERIFIED_SOURCE, EVIDENCE_FOR_QUESTION, RESOLVE_CONFLICT, SCOPE_TO_EVIDENCE, READ_AS_WRITTEN, FIX_CITATION.
- You cannot approve a claim whose citation the runtime flagged as ineligible.
