# Visual Debugger | V13.0

Read the five debugger sections in [Product requirements](../Product_Requirements.md) and the [trace contract](08-Inspection.md). Apply the [release tests](../acceptance/Debugger.md). Extend module 07 delivered in M1–M2. Do not add a second graph interpreter to the product. The standalone lab is a synthetic reference only.

## Implement in this order

1. Extend the run store with sealed boundaries and a dependency ledger. Index by run, outer loop invocation and next iteration. Backfill no inferred edges. Existing runs lacking state remain inspectable.
2. Project authorized prefix and suffix as one paged history. Bound each ancestor by its own cutoff. Use the inherited event's original owner for provenance. Redact on every request. A failed access check must not expose event counts or branch differences.
3. Add preview, confirmation and dispatch. Use the transactional outbox built in 07. Block unsafe boundaries with pending external writes, active joins, in-flight children or unresolved waits. Offer the closest earlier safe entry explicitly.
4. Add isolated patch and mock adapters. Disable production write capabilities at credential and provider boundaries, including subprocesses. Keep simulation identities out of production selectors and webhooks.
5. Add comparison, recovery and fault tests. Preserve schema 4 graphs. Debug metadata belongs to runs, never to executable graph JSON.

## Logical interfaces

| Operation | Inputs | Result and guarantees |
|---|---|---|
| history | Run, authorized cursor, focus, page size | Authorized events up to cursor, producer links and next page. No executor access. |
| preview | Source run, outer invocation, iteration, before/after, typed overrides, mode | Normalize after N to before N+1 only if committed. Return cutoff, snapshot digest, next path, pins, overrides, balances, blockers and expiring preview token. |
| launch | Preview token, actor-scoped request ID | Check authorization, snapshot, schema and policy again. Atomically insert lineage, new run and first job. Same ID and payload return the same run. Changed payload with same ID conflicts. |
| compare | Two run IDs, scope and cursor pair | Align logical paths, show mismatches and evidence references after intersecting permissions. No mutation. |
| cancel | Child run and expected version | Idempotent stop, reconcile pending job, preserve committed data. Parent remains independent. |

## Boundary example

```json
{"parent":"A","outer":"optimize/tune","nextIteration":6,"prefixThrough":5,
 "entry":"round","snapshotRef":"fixture:A:before6","verifiedUs":80,
 "remainingIterations":2,"overrides":[{"port":"sampleUs","scope":"iteration:6","value":68}],
 "mode":"patch","reuse":"prefix_only"}
```

The example uses a fixture-only provider input. Production measurement records are immutable. A replacement sample is always simulated. Bind real snapshots by content digest. A branch-local goal persists from the boundary, a sample override expires after its selected iteration. A changed Skill pin applies only at the selected call site from the boundary onward. The historical input object stays immutable. Disallow arbitrary state writes and policy, budget, credential, evidence or approval overrides.

## Dependency record

Store producer occurrence, output port, version, digest, consumer occurrence, input port, mapping pin, edge kind, availability and sensitivity. Edge kinds include read, write, carry, predicate, call, return, join, external observation and effect. Preserve ordered collections and alias mappings. Record model and environment references separately. Track completeness per operation as complete, partial or unknown. All three states dispatch fresh suffix work. A future cache must independently prove its eligibility.

## Recovery and retention

Use snapshot references with retention leases, periodic full snapshots and optional deltas. Limit reconstruction to durable state operations. Never invoke handlers to rebuild a prefix. Resolve active branch retention independently from parent UI deletion within host policy. If required state becomes unavailable before launch, fail closed. After launch preserve lineage and honor revocations. A new branch never rewinds external time. Use remaining virtual wait time for simulation and reject expired live authorizations. Distinguish transport retry from new experiment in all counters.

## Scope of the lab

Try [the branching example](../../pages/D35.html) and [Studio](../../pages/Studio.html). Both use synthetic inputs. Confirm real dispatch, access controls and effect receipts in the application.

## V13.0 integration | Live controls

Implement BRK-01 through BRK-06. Persist rules, hit sets, held continuations, steps and receipts. Keep read navigation independent of live control. A historical selection conveys no dispatch authority.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M3 implements pause, stepping, assertions, historical selection and safe forks against the scheduler developed in M1 and M2.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Leave boundary checks on the public result. Rebind private probes explicitly. Debug Continue cannot approve a human Wait.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
