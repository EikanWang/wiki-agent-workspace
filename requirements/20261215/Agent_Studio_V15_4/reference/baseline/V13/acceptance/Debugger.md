# DBG release suite

Run through the product UI and instrument scheduler, adapter, GPU and write calls independently. Use seven synthetic rounds from the PRD. The two-round composition project retains its original limits. Each row is a release requirement. Browser checks cover a subset only.

| ID | Action | Expected evidence |
|---|---|---|
| DBG-01 | Scrub backward and jump through rounds 1-5 twice. | Stable values, zero provider calls, no mutation or new work. |
| DBG-02 | Fork before 6 with sample 68. | Prefix 1-5 inherited, 80 carried, 6 accepted, 7 absent, parent unchanged. |
| DBG-03 | Fork before 6 unchanged. | Fresh invocation IDs for every reached operation in 6 and 7. Same 76 and 69. |
| DBG-04 | Fork after 6 with goal 68. | Six rounds inherited. Only 7 executes. Partial 69, budget_exhausted, no 8. |
| DBG-05 | Fork before 1. | Empty prefix. Seven rounds execute for original inputs. |
| DBG-06 | Select after a terminal round. | No continuation. Offer its start. No job queued. |
| DBG-07 | Select local Round 2 in a nested loop. | Preview enclosing outer start. Confirm reruns all reached children including local Round 1. |
| DBG-08 | Set sample 79 at 6 with one local Round allowed. | 1.25 percent gain rejected. Preserve 80, partial round_exhausted. No parent compare. |
| DBG-09 | Set next goal 85 before 6. | Prior rounds immutable, first new comparison uses 85. Whole-run option starts at 1. |
| DBG-10 | Change one Skill at one call site. | New compatible revision from boundary only. Other call sites retain pins and execute anew. |
| DBG-11 | Keep independent sibling inputs identical. | Sibling still dispatched in suffix. No cache reads. |
| DBG-12 | Fork an unchanged child before 7. | A owns 1-5, child owns 6, grandchild owns 7. No duplicate charges. |
| DBG-13 | Start two sibling branches concurrently. | Isolated trees and event namespaces. Cancel one without affecting others. |
| DBG-14 | Retry launch after lost response. | Same request and body create one run and first job. Mutated body conflicts. |
| DBG-15 | Crash while committing a boundary. | No partial snapshot visible. Recovery yields one committed boundary. |
| DBG-16 | Lose a required snapshot blob. | Fork blocked. No automatic replay by execution. Available history readable. |
| DBG-17 | Preview while a write or join is unresolved. | Unsafe boundary disabled. No implicit earlier start. |
| DBG-18 | Revoke access after preview. | Launch denied. Comparison and exports suppress restricted derived values. |
| DBG-19 | Inject bad port type, invalid Skill or budget override. | Validation failure before scheduling, no state changes. |
| DBG-20 | Generate a patch on an isolated base. | Apply cleanly to matching base. Mismatch blocked. Zero remote writes. |
| DBG-21 | Reach a required merge gate in patch mode. | Block until a permitted simulation is chosen. No fabricated merge. |
| DBG-22 | Send duplicate mock merges and a parent event. | One child advancement for matching head. Parent and duplicate ignored. |
| DBG-23 | Reject a mock PR and update its head. | Old approvals invalid, revalidate current head, original experiment count retained. |
| DBG-24 | Run an authorized GPU benchmark with mock review. | Separate hardware and simulated provenance. Recheck quota. No real publication. |
| DBG-25 | Follow a carried value through nested calls. | Producer, mapping, child, predicate and selected path resolve across cutoff. |
| DBG-26 | Omit an external dependency version. | Unknown visible to permitted viewer. No inferred purity or suffix reuse. |
| DBG-27 | Resume at a revalidation entry. | Exact saved destination and remaining deadline, no new experiment slot. |
| DBG-28 | Open a legacy trace without snapshots. | Inspection still works. Fork disabled with reason. |
| DBG-29 | Pin history while the parent advances. | Cursor and sealed prefix stable until explicit follow. |
| DBG-30 | Compare different path lengths and equal latencies. | Distinguish missing nodes, first changed operand, requested repeat and forced exit. |
