# Three product milestones

**Agent Studio V15.4 · Delivery and acceptance policy · 14 December 2026**

The first decision for the product owner is whether one person can design and debug both systems from a blank canvas. Keep the general product as the destination. Spend the first implementation cycle on the shortest complete product that makes that decision possible.

| Milestone | What the owner can demonstrate | New work | Decision and unlock |
|---|---|---|---|
| [MS1 · Hands-on MVP](../milestones/MS1/PLAN.md) | Build the Wiki and performance workflows from blank projects. Run, clarify, change one input and explain the results in one workspace. | 32 tasks, S0–S5, migrations 001–007, RT-01–20 and HU-01–02 | After U03, accept the local product to unlock MS2. |
| [MS2 · Assisted design and evaluation](../milestones/MS2/PLAN.md) | Ask for a graph change, inspect the diff, discard or apply it, evaluate a change at one site and restore it. | L01, Q01–Q03, L02, N06 in G1, migration 008, DT-01–07, cumulative M0–M5 | After N06 and regression, accept the upgraded build to unlock MS3. |
| [MS3 · General product release](../milestones/MS3/PLAN.md) | Freeze the product, solve an undisclosed third problem, change a wire and reproduce the result in another authorized store. | L03, L04 in G2, GX-01, cumulative M0–M6 | After L04, accept the exact release and list the profiles actually covered. |

The counts allocate each of 40 tasks and 30 language cases once by its first due date. The later milestones repeat earlier proof. The cases in the native author trials, inherited suites and technical contracts remain mandatory wherever applicable. A count of passed rows is never sufficient on its own.

Scope and acceptance follow [the complete trace](Traceability.md). MS1 adds independent component editing, historical branching and attempt metering. The later milestones repeat the whole earlier trial on the later candidate. The 14, 8 and 5 stage groups own their newly due rows. Their numbers are stable identifiers. Follow dependency order in PLAN.md.

## One active milestone

1. Begin MS1 from an empty application repository. For MS2 or MS3, verify the preceding accepted decision, restore that revision, confirm the database history and branch from it. Preserve prior evidence. Never start the bootstrap again on a working application.
2. Read the current PLAN and use only its Tasks register for scheduling. A task is eligible when the milestone is active and all listed dependencies have evidence. Cross-milestone dependencies also require the prior accepted decision. Independent work may run in parallel only inside the current milestone. Keep future work in the backlog.
3. At the submission boundary freeze the candidate. Supply reproducible launch and test commands, reset instructions for disposable stores, versioned test inputs, a runnable build, receipts and known limitations. Hand the independent author a clean workspace and task briefs. Keep hidden mutations and answer keys with the reviewer.
4. Complete the required human exercises, technical checks and reviewer reconciliation on that exact candidate. Record any missing test as open. A reviewer's recommendation cannot sign for the product owner. The owner may also be the independent author if uninvolved in implementation. Keep the reviewer distinct from the author and implementers.
5. Stop at the milestone decision. Only an explicit **ACCEPT** by the product owner on a complete submission unlocks the next plan. Finish the current assignment with the signed decision or list the missing evidence and the next human action. A new assignment targets just the unlocked milestone.

## How to use the registers

Keep the supplied package unchanged. Work in the application under `var/reports/<build>/milestones/<MS>/<attempt>/` with a unique attempt ID. Copy the relevant templates from `milestones/<MS>/`. Attach a manifest of relative evidence paths and SHA-256 digests. Use immutable references to restricted artifacts in place of secrets. Do not include the decision itself in the manifest it signs.

| File | Who records what |
|---|---|
| `PLAN.md` and `Tasks.csv` | Integrator follows dependencies, owners and tests. Use `plans/Build_Order.json` for automation. The milestone rule is additional to each task's prerequisites. |
| `Evidence.csv` | Task owner records actual results, build, catalog, test or run reference, artifact digest and defect. Preserve separate attempts and detailed subcase receipts. |
| `Acceptance.csv` | Reviewer records every milestone demonstration and attaches its independent observations. One unchecked subcase keeps its row open. |
| `NL_Acceptance.csv` | QA and participants record each newly due case. For later milestones also make new copies of prior registers under their original milestone IDs for regression. |
| `TraceEvidence.csv` | Record each cumulative check and link a local receipt. Use [Evidence Review](Evidence_Review.md) and keep the task and language registers in agreement. Only the four explicitly conditional checks allow a documented exclusion. |
| `Decision.md` | Reviewer identifies the complete evidence set. Owner records the exact candidate, scope, disposition, name, date and attributable approval reference. A filled template without a verifiable decision cannot release work. |

Set evidence rows to **unverified**, **pass**, **fail** or **blocked**. All supplied rows begin unverified. Record a concrete reason for each failure or blocker. Resolve all mandatory failures and missing results before acceptance. Use excluded only on the conditional trace rows identified in Traceability. All other cases follow the required profile and source rules. Unsupported external profiles must be named and excluded from release claims.

## Decision rules

| Disposition | Required action | Successor |
|---|---|---|
| **PENDING** | Candidate, unobserved human step, missing evidence or no owner decision. Supply what is ready. Work only on open items in this milestone. | Locked |
| **RETURN** | Owner or reviewer identifies a defect. Preserve the failing observation, locate the first divergence and add a regression. Fix the shared component or adapter, rebuild and resubmit. | Locked |
| **ACCEPT** | All required current and cumulative observations pass. Independent review and an attributable owner decision refer to the same bundle and candidate. | Eligible for the next assignment, or release for MS3 |

## What a candidate freezes

Use two independent SHA-256 digests in each receipt. Hash the exact bytes of versioned UTF-8 manifests kept with the evidence. In each manifest identify every frozen file by stable relative path, byte size and SHA-256. Record the manifest format and save the originals for independent verification.

| Identity | Fixed for a gate | Allowed trial changes |
|---|---|---|
| buildSha256 | Source revision, executable, UI, migrations, dependencies, launch settings, deterministic harness, public baseline fixtures and input protocol | Fresh installations and store identities from the same files |
| catalogSha256 | Host capabilities, adapter binaries and versions, enabled profiles, policy ceilings, declared language support and allowed fixture providers | Different approved selections and narrower grants within the ceiling |
| Trial manifest | Store, draft revisions, component pins, effective restrictions, actor references, actual input bytes and authorized variations per trial | New field, wiring, edited Skill, user clarification, blind observation or source correction creates a new trial record. Keep lineage to its predecessor. |

Preserve a separate digest for every trial manifest. Index it in the evidence bundle. UI-authored revisions use only the frozen base capabilities. Prevent unannounced host changes, new parser rules or adapter code during a trial. A temporary fault injection or observation must use a declared test input path. Keep technical stores separate from both empty author stores and from the author’s later diagnostic fixture.

**Blind release exercise.** Before the MS3 freeze an independent reviewer seals the private brief, permitted inputs, two expected outcomes, the mutation and its outcome. Publish only the digest of a high-entropy random nonce followed by the exact opaque bundle bytes. Record nonce length and encoding. Keep nonce and contents private. After freeze, first repeat both independent manual trials. Then the reviewer verifies the commitment privately and reveals only the brief and necessary inputs. Record manual and separate assisted outputs before disclosing the expected results. Release nonce and bundle to the authorized evaluator for independent verification. A mismatch blocks L03. A changed platform or a leaked challenge requires a fresh unseen exercise and commitment.

**Resubmission.** A change to a bound artifact creates a new candidate. Rerun the affected checks immediately and repeat the full gate on the final digest, including human trials. A documentation-only correction to evidence can reuse still-valid receipts for the identical candidate. Record a new bundle digest and obtain a new decision. Preserve older accepted baselines. If an earlier guarantee fails on a later build, block that later gate and prove the fix across both scopes. If an earlier receipt itself becomes invalid, suspend dependent decisions until the missing proof and approvals are restored.

## Which names govern delivery

**MS1–MS3** are the only owner acceptance milestones. **S0–S5**, including S4W and S4P, and **G1–G2** are engineering slices. **U01, U03, N06 and L04** identify evidence checkpoints. **M0–M6** are cumulative historical application checks. Pilot G1–G6 are separate joint tests. Use names such as `V15.4/MS1/S4W/W01` and `Pilot/G1`. The [crosswalk](Legacy_Map.md) defines prior obligations. The [walkthrough](MVP_Walkthrough.md) guides the first owner session.

A milestone decision authorizes the delivery sequence only. It grants no runtime permissions, repository access, external publication or real hardware execution.
