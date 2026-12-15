# Evaluation and observability | V13.0

Use [the backlog](../Roadmap.md), [product specification](../Product_Requirements.md) and [acceptance scenarios](../acceptance/Evaluation.md). Build the evaluation records and local verification entry point in M5. No separate scheduler or reporting service is required.

## Adapter and persistence boundary

An adapter declares reporting scope (request, session, account, none), delivery (final, cumulative, delayed, absent), supported breakdowns and enforceable limits. Capabilities are hints. Use actual availability on each observation. Capture an append-only usage record keyed by provider namespace, request identity, metric, scope and revision. If request identity is missing use host attempt ID only for host observations. Never assign aggregate usage to individual calls. Limit raw text access to existing grants.

| Record | Required fields |
|---|---|
| Attempt | run, invocation, operation, attempt, adapter pin, parent span, monotonic start/end where available, disposition, work origin, measurement scope |
| Metric | name, unit, nullable value, provenance, scope, revision, source reference, coverage, missing reason, observed time |
| Estimate | tokenizer and revision, visible segment kinds, serialization assumptions, omissions, estimate method |
| Assertion | version, target path and phase, type, operator, expected value and unit, severity, required flag, actual reference, verdict |
| Saved case | version, fixture reference, input and environment pins, effect policy, expected properties, review record, access policy |
| Trial | experiment, arm, pair, parent snapshot digest, override digest, run, budget, execution order, verdict, metrics, evidence |
| Comparison | pinned record revisions, alignment key, first differences, unavailable fields, comparable metrics, incomplete pairs |

Use integer counts including explicit zero. Null carries absent, restricted, delayed, incomplete or unsupported reason. A missing response can still incur charges. Derive a reported total from disjoint complete provider parts only when the adapter contract certifies the sum. Cached or reasoning subcounts may overlap. Never add them blindly. Keep cost currency, rate revision and billed scope distinct. A rate-card calculation is an estimate. A late report supersedes an earlier view by revision. Preserve both historical and current totals. Redact derived values consistently.

For each metric select eligible fresh attempts, including failed dispatches with provider exposure. Exclude reads of inherited history, local checks and unstarted work from model request coverage. Report measured subtotal, eligible count, covered count and completeness. Never combine visible-only estimates with official usage in a total. No model request coverage denominator exists for a completely opaque wrapper. Label the wrapper invocation count separately. Compare per-arm totals only across complete, equivalent metric definitions. Keep time and correctness available when token or billing fields are null.

## Operations

1. AttachCheck validates a typed reference and unit, then creates a revision linked to a workflow or case. Start with numeric threshold, evidence existence and duplicate hypothesis. No arbitrary code. Evaluate checks after committed outcomes. Keep pass, fail, unknown and skipped separate. Required skipped work needs a documented applicability rule or cannot pass.
2. SaveCase takes an authorized immutable selection and a reviewed expectation. Separate recorded fixture checks from fresh agent evaluations. For Skill behavior, re-execute the chosen Skill. A stub of its own answer cannot establish improvement. Save redacted, portable fixtures only after validation. Reject cases with unsafe side effects or unmet access constraints.
3. LaunchPair verifies a preview digest and pins, reserves resources atomically for each dispatched attempt and reuses the debugger launch API. Reject a requested hard cap that cannot be enforced. Do not infer per-call caps from billing history. Missing reported usage must never release an uncertain reservation as zero. Retain pending exposure or stop when limits cannot be guaranteed.
4. ComparePairs validates matched inputs, device configuration and measurement units. For baseline b > 0 and candidate c > 0 report 100*(b-c)/b for latency. Keep all attempts in reliability counts. Exclude unmatched pairs from paired speed statistics and show why. Use median and interquartile range with a documented method. Never claim a winner when preregistered quality, sample or coverage requirements fail.
5. ReviewRegression returns per-check verdicts plus evidence and first actionable difference. If configured, trigger CI through an authorized host integration only. Keep proposed updated baselines separate from expected fixtures until independently approved. Record audit identity and revision.
6. ProjectCosts reads only authorized records, selects one span granularity, avoids nested duplication and separates inherited versus incremental work. Mark a critical path unknown if ordering is unreliable. Provide accessible row views for all overlays. A diagnostic Agent receives only a read projection and cannot launch new jobs.

## Minimum fixture

Run python3 tools/check_usage.py against [the synthetic inputs](../fixtures/usage.json). It checks a small aggregation oracle for known subtotals and missing values. Integrate the same observations via an independent adapter in the real host. This example covers only a normalized request-total metric.

## V13.0 integration | Assertion outcome

Publish check facts with the committed output. Link the rule, exact observed version and applicability. Compute the aggregate verdict independently of execution. A successful later Round cannot erase an earlier required failure.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 captures usage at dispatch. M5 implements paired trials, reviewed cases and regression checks. M6 verifies release evidence.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Compare the original and converted public outputs, grants, invocation counts and budgets. Separate wrapper overhead from model work.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
