# 11 | Architectural quality and Pilot-42

The pilot sections of [the PRD](../Product_Requirements.md) define requirements. [Parallel work](../Parallel_Delivery.md) assigns individual deliverables and integration checks. [Test scenarios](../acceptance/Architecture.md) define observable outcomes. [Mandatory case IDs](../acceptance/M1.txt) are the pilot subset. Use the Greenfield stage order and demonstrate Pilot-42 at M5. The five capabilities are continuing obligations. Re-run the associated cases whenever an interface, dependency pin, runtime scope or storage format changes.

## Minimal evolution records

- Feedback revision has an immutable ID, prior revision, origin run and event reference, scope, observation, expected property, rationale, evidence references, author, disposition and timestamp. Keep states open, triaged, in validation, accepted pending verification, resolved, reopened or rejected. A rejection requires rationale. Failed validation returns to triage. Failed adoption verification reopens the issue. Never silently delete the history.
- A change request pins the feedback revision, candidate digest, site, expected caller head, prior pin, grant delta, selected case revisions and branch IDs. A reviewer receipt binds the complete change digest and authorized scope to the validation evidence. Any changed input invalidates that receipt.
- A release baseline is the approved caller revision for an explicit scope. Distinguish this from the performance baseline, which is a measured workspace and result. A branch cannot change either in its source. Adoption publishes a new caller head using the shared binding commit. Production PR publication remains a separate operation.
- Rollback compares the current head and selected site's expected binding. Require a fresh scoped approval, valid prior pin and current permissions. Preserve unrelated edits. If the selected site changed concurrently, refuse and require a new preview. Record both receipts. Keep the regression case open for review if the restored behavior reintroduces the defect.

## End-to-end fixture

Construct the seven-round baseline in the new application from the supplied domain observations. Stable inputs drive the original Analyst to propose a slow plan at baseline 80. For the revised Skill use the same observation script except that its alternative plan maps to 68. For all earlier inputs the two pins produce the same plan. Script only external responses keyed to the actual pin and plan. Inspect the real adapter envelope and work ledger. A candidate must pass the ordinary 3 percent check, the target check and a separate case requiring the fast plan at 80. The control deliberately fails this last property. The runtime owns all decisions. Synthetic patch mode cannot satisfy a production merge requirement.

## Evidence ownership

For every mandatory ID record one candidate build digest, environment, owner, setup, actual inputs, command, verdict, run IDs, evidence references and first disagreement. Retain two separate clean-store run receipts and G1-G6 sign-off. A required check without evidence is unverified. Joint checks use real endpoints on both sides. For the Pilot-42 child probe the child handler may be deterministic but the host must enforce actual isolation. Full recursive wiring and live integrations remain outside pilot claims.

## V13.0 integration | Integration decision

Preserve Pilot-42 and its six joint checks. Track INT-01 and INT-02 and collect the full additional evidence set. Require cross-module evidence before claiming integrated debugging.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 establishes shared contracts and test isolation. M5 verifies Pilot-42 and G1–G6. M6 verifies integrated behavior and fresh installation.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Verify the sixteen conversion cases on the integrated build. Preserve prior test IDs, pilot membership and independent release evidence.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
