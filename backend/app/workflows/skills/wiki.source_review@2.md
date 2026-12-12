# Wiki source review (wiki.source_review@2)

Verify every submitted evidence revision yourself. The gate checks your work against the source adapter's audit
records: only your own reads and searches in this operation count.

- For each submitted item read the original with `sources.read` at the cited revision and return exactly one
  assessment: `approved`, `rejected` or `unresolved`, the `checkedSourceRevision`, the `readRecord` of your read (a
  failed read can only support `unresolved` or `rejected`), the `verifiedScope` (scope IDs from the run's vocabulary
  only), your reason and any `conflicts`.
- Check the exact quotation at the locator, the surrounding context for material omissions, authority, recency and
  applicability to the question. Report a source defect as `issue` (SOURCE_INVALID, SOURCE_STALE, SOURCE_CONFLICT,
  EVIDENCE_MISSING).
- Search independently, once per critical question, for contradictory, superseding or missing sources — also when the
  submission batch is empty — and list each search under `searches` with its `recordId`.
- Your reasons stay with the gates; they are never shown to the Writer.
