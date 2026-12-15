# Usage at dispatch and across historical forks

**V15.4 · MS1/S1/T01** is the metering task after both A02 and A03 and before A04. **Execution/T01** is the existing launch transition. Keep those identifiers separate. This chapter applies [module 10](../reference/baseline/V13/modules/10-Evaluation.md), R26 and [the evaluation cases](../reference/baseline/V13/acceptance/Evaluation.md) to the shared [runtime](Runtime.md).

## 1. Deliver in dependency order

| Work | Required result |
|---|---|
| MS1 · A01 and A03 | Include attempt observations and resource reservations in the initial 004 design. Connect the worker and both opaque and reporting local adapters. |
| MS1 · T01 | Capture attempted work and actual reports, enforce supported limits and expose authorized subtotals in the inspector. Close USG-01–06 and USG-09 on an installed host before A04. |
| MS1 · H01 | Use the same ledger for historical forks. Close USG-07 with the unchanged seven-Round branch. Recheck the full MS1 set on the U01 candidate. |
| MS2 · L01, Q01 | Verify retained facts after restart and populated upgrade. Q01 installs 008 and builds reporting records from the original facts. Keep their identity and original scope. |
| MS2 · Q02, L02 | At Q02 close USG-08 and USG-10, exercise paired comparisons and test applicable resource projections. At L02 repeat for M5 integration and the pilot. |
| MS3 · L04 | Repeat applicable cases on the release digest. Disclose verified adapter profiles and unavailable measurements. |

## 2. Keep three counts separate

- **Logical work.** A root activation and a performance experiment each use their own reservation key. Reserve an experiment once for the selected plan. Neither a transport retry nor a head revalidation consumes another experiment slot. Interpretation can use a model call before clarification finishes, while business experiments and research passes remain at zero.
- **Host attempts.** Keep every dispatch attempt and disposition under the original operation, including failed retries. A workflow wrapper can add scheduler work without calling a model. Static validation, a paused Wait or a historical read adds no model request. An [isolated component check](Component_Editors.md) that invokes a model uses a fresh test execution and the same ledger rules.
- **Provider requests.** Count only requests whose scope the adapter exposes. One opaque host invocation can contain an unknown number of model calls. Show the host count and leave the request denominator unknown. Preserve session and account charges at the reported scope.

## 3. Storage and transaction boundaries

Apply [Greenfield §6](../reference/baseline/V13/Greenfield.md) and [Execution §4](../reference/baseline/V13/contracts/Execution.md). In 004_runtime.sql store attempt facts, reservations and append-only observations using the attempt, event and ledger records or indexed child rows. Reserve the reporting relation named `usage` for 008_evaluation.sql. Never rewrite an applied migration. For a populated store keep its checksums and original events. Where historical fields were never captured, return unknown. Do not synthesize request histories from invoices.

| Record | Required fields and constraints |
|---|---|
| Attempt | Project, run, invocation, site, enclosing Loop and Round path when present, operation, attempt ordinal, lease epoch, adapter pin, parent span, reservation references, work origin, start and end timestamps, elapsed time when measurable, exposure and outcome. Unique attempt ordinal within operation. |
| Observation | Scoped provider namespace, subject kind and identity, metric, unit, source revision, delivery kind, value or missing reason, provenance, observed time, source reference and durable receipt position. Require a stable subject for deduplication. Use host attempt IDs only for host observations. |
| Reservation | Root ledger, resource, enforceable bound, unique reservation key, amount held, amount settled and outstanding exposure. One effective debit per reservation. Retain settlement history. |

1. **Before launch**, validate requested hard limits against the pinned adapter and policy. Reject an unsupported strict token ceiling with a localized 422 diagnostic and zero dispatches. Offer enforceable attempt or time limits for explicit user selection. Do not silently downgrade a cap.
2. **At Execution/T03**, recheck current authority, cancellation, deadline and remaining shared limits. Atomically claim the epoch, create the attempt and hold its potential incremental exposure. Preserve earlier logical reservations. Multiple workers competing for the last unit can admit at most one. A strict token budget requires a proven maximum including all covered inputs and outputs. For each applicable scope and resource require settled consumption plus outstanding exposure plus the proposed bound to fit the cap. Count outstanding exposure once, including unresolved attempts. A physical retry needs its own bound. If the remaining bound cannot be guaranteed, deny further dispatch.
3. **Outside the transaction**, invoke the approved adapter. A claim alone cannot establish a completed call. On uncertainty retain potential exposure. At Execution/T04, T05 or the applicable terminal transition, record the attempt disposition and available observations in the worker's fenced commit. Preserve failed attempts. Resolve lost acknowledgements by receipt. A stale worker cannot publish an outcome or launch a continuation. Record settlement against the original reservation. Move proven consumption from held to settled and release only the proven unused remainder. A confirmed unsent claim may release its provider hold. An expired lease alone proves no such absence.
4. **On delayed delivery**, authenticate the source. Deduplicate by namespace, subject scope and identity, metric, unit and source revision. An identical delivery reuses its receipt. Quarantine conflicting content at the same key. Use the provider’s documented revision ordering within each subject and metric. Preserve out-of-order older reports without regressing the projection. A newer verified correction replaces the projected value while preserving both records and settling only the difference. An intermediate snapshot cannot replace a final report. If order or attribution cannot be established, retain disputed observations separately and mark the affected amount unresolved. A late accounting receipt cannot alter a business decision, resume a run or reopen a terminal operation. Settle only proven exposure. An absent report never establishes a zero charge.

## 4. Inspector and aggregation

Show **Usage** in the existing inspector for the selected run, invocation, Round, operation or attempt. Reuse the authenticated history cursor. Bind the execution cut and metering high-water mark to one read snapshot. Only include authorized work visible at that cut and observations admitted by that high-water mark. A new read can show a later correction. Keep a pinned view and its export stable, subject to current access. On revocation remove restricted evidence and derived counts or timings that could disclose it.

Return one projection per metric, unit, scope and work origin. Include `subtotal`, `covered`, `eligible`, `total`, provenance and missing reasons. Separate reported usage, estimates and unknowns. For known request boundaries, count distinct fresh eligible requests, including exposed failures and separately dispatched retries. A duplicated receipt is one observation. An unstarted job contributes none. A fully opaque wrapper yields four nulls for request coverage. If a scope also contains opaque work, label any known subset separately and suppress the overall request total.

- Use exact nonnegative integers for counts. Reject Boolean, negative and fractional counts. A reported zero counts as covered. Distinguish absent, delayed, incomplete, unsupported and restricted values where disclosure is permitted.
- Sum final, compatible, nonoverlapping reported values. Keep the subtotal null when nothing is covered. Show a total only when the eligible scope is known, nonempty and fully covered. Never add cumulative snapshots or overlapping cached and reasoning subsets to the total.
- Estimate visible text only with an authorized, matching tokenizer. Record method, tokenizer revision, covered segments, serialization assumptions and omissions. Retain no extra raw text for metering. Keep estimates outside official totals. Label a rate-card estimate with currency and rate revision, separate from invoices.
- For [historical forks](Historical_Fork.md), show inherited work at each ancestor's recorded cutoff separately from the new run. Deduplicate by original owner and request. Charge only fresh work to the branch. Preserve the fork's authorized remaining limits. A historical read dispatches nothing.
- Compare costs only for complete and equivalent scopes. Keep correctness, attempt counts and elapsed times available when permitted. Distinguish device time, active time, waits and elapsed wall time. Missing ordering evidence leaves the critical path unknown.

## 5. Acceptance evidence

Run the [reference calculation](../reference/baseline/V13/tools/check_usage.py) on the supplied [six fixtures](../reference/baseline/V13/fixtures/usage.json). Independently inject observations through the installed adapters. Match the worker ledger, authorized inspector and exported records. Preserve digests, scope, selections, run and attempt IDs, covered values and missing reasons. The helper validates arithmetic only.

| Case | Intervention and expected result |
|---|---|
| USG-01 | Opaque provider. Show one host call, duration and result. Internal request count and tokens stay unknown. |
| USG-02 | Six of ten report 8,000 tokens. Show `[8000,6,10,null]` in the four-field order above. A single missing report gives `[null,0,1,null]`. |
| USG-03 | Supply a visible-only tokenizer. Display its revision and omissions. Keep provider total unknown. Check that metering retained no prompt copy. |
| USG-04 | Deliver cumulative 10, 25, then final 30 twice, including a retry after restart. Count 30 once. Two distinct final requests of 10 and 20 also total 30, with two covered requests. |
| USG-05 | An exposed failed request has no usage. Its separate retry reports 42. Expect `[42,1,2,null]`, one logical operation and unresolved first exposure. |
| USG-06 | Explicit zero gives `[0,1,1,0]`. Separately omit a value and supply overlapping subcounts. Preserve unknowns and avoid double counting. |
| USG-07 | Read Rounds 1–5, then fork unchanged before Round 6 as in DBG-03. Only Rounds 6–7 incur fresh branch work. Compare actual dispatch identities, including any retry. |
| USG-08 | Apply a delayed account invoice. Keep it account-scoped. The pinned earlier snapshot remains unchanged. |
| USG-09 | Request a strict token limit on an incapable adapter. Verify launch rejection, zero dispatches and explicit alternatives. |
| USG-10 | Compare a complete arm and a partially covered arm. Show comparable quality and time, with no token-based cost winner. |
| CST-01, CST-02 | For applicable P2 claims, two fully overlapping ten-second jobs on separate devices yield ten wall seconds and twenty device-seconds. Exclude the parent envelope. Missing spans or incompatible price scopes cannot establish a path or bill. |

At T01 race two authorized attempts for one remaining bound. Verify exactly one funded claim. Lose its worker after possible provider exposure, restart and try a retry with no remaining headroom. Expect no extra dispatch. Deliver an authenticated final report twice, then an older cumulative report. Assert one settlement, no replaced final, and no change to the earlier pinned view. Test a conflicting same-revision report separately and inspect the quarantined receipt.

At Q02 also verify EXP-03 with competing variants and unresolved exposure. A rejected admission creates no provider request. Keep the applicable P2 evidence in the release register. Record the source rule for any exclusion.
