# Architecture verification | V13.0

| ID | Act | Required proof |
|---|---|---|
| EXT-01 | M1. Add L2 and adopt its mapping at one Analyst site. | Only selected projection changes after reload. Supply a trace and change list. |
| EXT-02 | M1. Register a pure handler with existing port types and run from saved graph. | No change in scheduler, renderer or core schema. New handler invoked by pin. |
| EXT-03 | M1. Remove that handler and reopen a caller. | Unrelated workflows still run. Caller shows missing pin with no fallback. |
| EXT-04 | M2. Request an unsupported scheduling primitive. | Draft retained. Execution blocked with a repair action. |
| COM-01 | M1. Call one test child through two isolated bindings. | Different invocation IDs, projections and state. No access to sibling data. |
| COM-02 | M1. Attempt to widen a child permission. | Denied before external invocation. Parent authority remains intact. |
| COM-03 | M2. Execute eight levels then nine under the test depth limit. | Eight allowed. Nine rejected before work. Cycle through alias rejected. |
| COM-04 | M2. Crash after sealing a child return. | One consumption, one continuation and one charge. |
| EVO-01 | M1. Capture feedback against round 6 and review the expected plan. | Immutable source and linked regression case. Unauthorized user cannot inspect it. |
| EVO-02 | M1. Run control and modified Skill from boundary 6. | Control freshly executes 6 and 7. Candidate reads new Skill, runs 6 and ends at 68. Zero prefix calls. |
| EVO-03 | M1. Attempt adoption after a failed assertion, stale approval or missing evidence. | No head changes. Show an authorized reason for each failure. |
| EVO-04 | M1. Approve A with B sharing the old Skill and one active run. | Only A changes. New full run verifies the adopted pin. Existing run retains original pins. |
| EVO-05 | M1. Make an unrelated edit then restore A. | New revision restores s1 and retains unrelated edit. B and parent unchanged. |
| EVO-06 | M1. Fail the post-adoption check. | Feedback reopens. Prior evidence retained. No implicit external undo. |
| EVO-07 | M2. Attempt to let a diagnostic Agent approve its own change. | Rejected with no write and an audited reason. |
| MNT-01 | M1. Submit the same invalid binding via editor, import and launch. | One validator gives the same stable code and location. |
| MNT-02 | M1. Build each card in isolation with other teams replaced by fixtures. | No private peer imports, deployed peer services or shared database required. |
| MNT-03 | M1. Load prior revision, interrupt migration and reopen. | Old state and pins remain available. No partial activation. |
| MNT-04 | M1. Introduce an incompatible request in a provider change. | Consumer contract test fails. Disable only the incompatible version. |
| MNT-05 | M2. Run the supported legacy schema suite after upgrading the host. | Prior pins and authorized histories resolve or fail with explicit compatibility errors. |
| TST-01 | M1. Run the full demonstration twice on independent clean stores. | Identical normalized outcomes and no production writes. Two independent receipts. |
| TST-02 | M1. Interrupt launch and commit. Retry adoption after losing receipt. | Exactly one durable effect per logical operation. Different payload with same key conflicts. |
| TST-03 | M1. Repeat with opaque and reporting providers. | Same control decisions. Unknown usage stays null. |
| TST-04 | M1. Substitute a canned verdict for the revised Skill. | Harness rejects missing invocation evidence. A UI-only success cannot pass. |
| TST-05 | M1. Remove a mandatory test result or mark it unknown. | Release blocked with named case and responsible card. |
