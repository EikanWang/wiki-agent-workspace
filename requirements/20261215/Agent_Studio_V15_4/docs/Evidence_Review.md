# Review a milestone submission

**Agent Studio V15.4 · Product evidence**  
Run this check after the independent human exercises and reviewer reconciliation, before the product owner decides. The integrator can deliver U01 while the human steps are still pending. An incomplete U01 submission cannot clear MS1.

## Prepare the evidence

1. Keep the extracted handoff unchanged. Verify the package first with `python3 -B checks/verify.py --full`. Read the [milestone policy](Milestones.md).
2. Make a new directory in the application at `var/reports/<build>/milestones/<MS>/<attempt>/`. Copy the current stage's `TraceEvidence.csv` from `milestones/MS1/`, `milestones/MS2/` or `milestones/MS3/`. Each stage's trace register includes earlier cases due for regression. Record fresh observations on the submitted build, including human exercises. Keep previous attempts.
3. Use CSV with a comma delimiter and UTF-8 encoding. Preserve quoted multiline text and the original header. Retain every ID exactly once, including conditional cases. Leave the first seven columns unchanged. A case's `firstDue` and original task and group remain stable in later registers.
4. Keep the other task, acceptance group, language and inherited evidence records. A trace row can point to a local receipt that indexes several artifacts. Identify each subcase, its expected and actual observation, authorized actor, invocation or test, event location and underlying evidence digest. For restricted evidence, save a sanitized receipt containing an immutable, access-controlled reference. Verify the original separately under the reviewer's permissions.

| Field | Submission rule |
|---|---|
| `status` | Use `pass` only after review. A `human` row requires a real participant and observer evidence. A `conditional` row may use `excluded` only under the source's documented applicability rule. Required or human rows cannot be excluded. Any other status keeps the gate open. |
| `actual` | Record what happened. For an exclusion, identify the unclaimed profile and explain why the rule applies. |
| `buildSha256`, `catalogSha256` | Copy the two exact SHA-256 values from the frozen candidate manifest. The reviewer supplies these independently on the command line. Use 64 hexadecimal digits for each digest. |
| `evidenceRef`, `artifactSha256` | Supply a local JSON index such as `receipts/observations.json` and the SHA-256 of its exact bytes. Paths are relative to the filled CSV's directory. Use forward slashes. Links, junctions, remote locations, parent traversal and references to the submission itself are rejected. |
| `reviewer`, `observedAtUtc` | Identify the reviewer and record the observation time in UTC, for example `2026-12-14T09:30:00Z`. Fractional seconds and a zero offset of `+00:00` are allowed. |
| `exclusionRef` | Leave empty for a pass. For an exclusion, cite the exact rule and section. Supply every other result field and a hashed receipt documenting the exclusion. |

## Assemble the local index

One UTF-8 JSON index can cover the whole attempt. Separate indexes are also valid. Each index must name the selected milestone, build and catalog. Its `rows` object contains exactly the IDs pointing to that file. Duplicate keys are invalid. Copy `status`, `actual`, `reviewer`, `observedAtUtc` and `exclusionRef` exactly from each filled CSV row. For a human check, include distinct opaque participant and observer references. Keep the authorized identity mapping and signatures separate.

This example shows a single human entry. Replace all angle-bracket placeholders with the actual 64-digit hex digests. A real submission must cover the whole stage.

```json
{
  "milestone": "MS1",
  "buildSha256": "<build digest>",
  "catalogSha256": "<catalog digest>",
  "rows": {
    "NL/HU-01": {
      "status": "pass",
      "actual": "The participant identified the missing field, correction and source in both manually built projects.",
      "reviewer": "reviewer-03",
      "observedAtUtc": "2026-12-14T09:30:00Z",
      "exclusionRef": "",
      "participantRef": "participant-17",
      "observerRef": "observer-05",
      "artifacts": [
        {"path": "reports/session.json", "sha256": "<report digest>", "locator": "exercises/1-2"}
      ]
    }
  }
}
```

Each entry, including exclusions, needs at least one nonempty local supporting file. Use paths relative to the **filled CSV directory** for both indexes and supporting files. Neither the CSV nor any index can serve as a supporting file. A shared report can cover multiple IDs when their observations remain individually identifiable. When multiple IDs share file content, each reference to those bytes must include a nonempty `locator` such as a test name, event range or section. Renaming a copy cannot remove this requirement. For single-ID content the field is optional. A human verifies that the cited location actually exists and proves the observation, including its variations.

First redact the reports and summaries. Omit private data, credentials and signed URLs. For restricted originals, the hashed local file can be a sanitized record with an opaque reference to the authorized original. Hash the exact submitted bytes of each local report, finish the index, then put the index hash into `artifactSha256` on every referencing row. The checker reads local files only. For an executable synthetic example see `attach_index` and the cumulative template test in [the test suite](../checks/test_review_evidence.py).

## Check the U01 technical candidate

At MS1 only, retain all 232 rows. Complete the 228 technical rows and leave all four human rows exactly as distributed with `status=unverified` and all later fields blank. Include only the technical IDs in the indexes. Check this separate attempt from the handoff root.

```sh
python3 -B checks/review_evidence.py MS1 --candidate-only --build "$BUILD_SHA256" --catalog "$CATALOG_SHA256" --file "$ATTEMPT_DIR/TraceEvidence.csv"
```

A zero exit here leaves U02, U03 and the owner decision pending. MS2 stays locked. Preserve the U01 submission. For the complete attempt on that same frozen candidate, copy the technical evidence, complete all four human rows, create a separate human index or update the consolidated index and its hashes, and rerun without the flag. A candidate change requires fresh observations.

## Check the completed register

From the extracted handoff root, replace the three environment variables with values from the candidate manifest and submission. Choose the milestone being reviewed.

```sh
python3 -B checks/review_evidence.py MS1 --build "$BUILD_SHA256" --catalog "$CATALOG_SHA256" --file "$ATTEMPT_DIR/TraceEvidence.csv"
```

```powershell
py -3.12 -B checks/review_evidence.py MS1 --build $env:BUILD_SHA256 --catalog $env:CATALOG_SHA256 --file "$env:ATTEMPT_DIR/TraceEvidence.csv"
```

The checker compares the copy with the chosen stage's original template and checks its cumulative scope against the verification register. It rejects missing, duplicate and unexpected rows, changed metadata, nonpassing mandatory entries, mismatched digests, invalid timestamps and missing or altered local files. A nonzero exit identifies an incomplete submission. Preserve the original failure, resolve the issue and check the new attempt. Use `python3 -B checks/test_review_evidence.py` to test the checker with disposable synthetic records.

## Make the decision separately

Exit zero confirms the register structure and its links to consistent local indexes and matching artifact hashes only. The checker does not establish whether an observation is true, verify identity or independence, examine restricted originals, decide conditional applicability or validate the owner's authority. The reviewer must check those facts and all other mandatory evidence. Bind the final CSV, indexes and supporting files to the evidence manifest. Obtain an attributable product-owner decision on that candidate and bundle. Leave the successor locked until the owner explicitly accepts.
