# MS3 · General-purpose product release

**Agent Studio V15.4 · Milestone 3 of 3 · English implementation brief**

Demonstrate that the same environment can solve an unfamiliar problem after the product and component catalog are frozen. Verify that approved users can move the result between stores, inspect its history and reproduce both outcomes.

## Assignment for the implementation Agent

> Read the complete V15.4 package starting at START_AGENT.md. Execute MS3 only. Require a verifiable MS2 ACCEPT decision and its MS1 chain. Start from the accepted upgrade. Reserve a new domain brief and independent oracle before freezing the release. Use milestones/MS3/Tasks.csv and the acceptance steps below. Preserve every failed attempt. Stop at each checkpoint that requires a person. Do not claim release or live provider support outside the signed scope.

**Scope** — 2 tasks, 5 acceptance groups, 1 newly due language case. The cumulative language requirement is 30 cases (GX-01 plus MS1 and MS2 regression). The migration scope is revalidation through 008. A group can contain multiple mandatory tests.

Add no release-only migration. Use the existing capabilities. If a genuinely missing capability blocks the challenge, end that attempt, record the gap and submit a corrected candidate with a fresh withheld brief. Never retrofit the answer to the revealed problem.

## Work sequence

| Slice | Task IDs in dependency order | Working result |
|---|---|---|
| G2 | L03 | Freeze first. Prove manual generalization, then assisted authoring separately. Verify authorized transfer. |
| G2 | L04 | Close M6. Reconcile earlier milestones, mandatory cases, profile limits and the release manifest. |

Read `docs/Legacy_Map.md`, `docs/Author_Trial.md`, `reference/docs/Unified_Product.md` §6C and `reference/baseline/V13/acceptance/Plan.md`. Check the historical execution matrix before reporting overall coverage.

## What to deliver

Deliver the release candidate, source revision and exact launch commands, repeatable store upgrade and restore steps, authorized export, independent manual and assisted trials, cumulative test bundle and a statement of verified and unverified environments.

Use the stage folder in the extracted package. Copy `Evidence.csv`, `Acceptance.csv`, `NL_Acceptance.csv`, `TraceEvidence.csv` and `Decision.md` to the application's report directory for this attempt. For each earlier milestone attach fresh regression records under that earlier ID. Store every subcase separately. Use `docs/Milestones.md` for the decision procedure.

## Identity and trial data

Follow docs/Milestones.md. Freeze the application and base catalog. Record author edits, private inputs and expected outcomes in separate trial manifests. A candidate change requires a full retest. Keep evidence outside the clean handoff.

## Proof allocation

Read `docs/Traceability.md` and `docs/Evidence_Review.md` in the complete V15.4 handoff. Each case below identifies a required observation or documented profile decision. Look up its procedure in `trace/Verification.csv`. Keep all cited source subcases. A shared artifact may support several IDs if it proves each one. A case can depend on work in multiple tasks. Its named task owns integration evidence.

Use a newly withheld problem and an independent oracle. Reproduce all earlier gates and profiles on the frozen release digest. Keep the three LAB rows outside product credit.

This milestone introduces **12** trace rows. Fill all **369** rows in its cumulative TraceEvidence.csv on this build. Independently verify the source artifacts before requesting the owner’s decision.

## Acceptance session

Use the installed product. Preserve actual results, receipt identities and failed attempts. A local practice result cannot satisfy a product gate.

### MS3-A01 · Frozen release

**Tasks** — L03

Freeze the release and catalog before revealing a third problem. Repeat both original author trials with assistance off.

**Pass when** — Original blank-canvas proofs and language cases still pass. No code, new entries, imported project or populated example has aided the author.

**Retain** — Freeze timestamp and hashes, clean starts and independent manual observations.

**New trace IDs** — NATIVE/FROZEN

### MS3-A02 · Unseen manual workflow

**Tasks** — L03

Give a separate tester the withheld brief in a fresh store. Build it manually. Run both branches, change one wire and repeat.

**Pass when** — Both outputs and the mutation match an independent oracle. No platform, registry, custom page or debugger change. A renamed project still runs.

**Retain** — Sealed brief, oracle, revisions, both branch traces and one-wire diff.

**New trace IDs** — NATIVE/UNSEEN V14/C5

### MS3-A03 · Assisted design

**Tasks** — L03

For GX-01, open another blank project in the withheld domain with assistance enabled. Create a draft and request one targeted edit.

**Pass when** — Review and Apply are explicit. The application stays idle until a separate launch. Record assisted and manual outcomes independently.

**Retain** — Proposal, reviewed diff, Apply receipt, zero-run check and later run.

**New trace IDs** — NATIVE/ASSIST NL/GX-01

### MS3-A04 · Portability and recovery

**Tasks** — L03 L04

Export, authorize import into a second store, inspect and repeat. Test upgrade, interrupted migration, restart and old history.

**Pass when** — Authorized imports preserve reproducible behavior and restrictions. Reject unauthorized access. Original schemas 1–3 and new schema 4 work under their specified mappings.

**Retain** — Store IDs, export digest, replay, permission checks and upgrade logs.

**New trace IDs** — NATIVE/PORT

### MS3-A05 · Release coverage

**Tasks** — L04

Rerun MS1, MS2, all 30 language cases and cumulative M0–M6. Reconcile inherited coverage and declared release profiles.

**Pass when** — Account for 266 inherited IDs including 3 research cases. All mandatory cases pass. Recheck joint tests, conversion and integration. Only tested profiles enter the release statement.

**Retain** — M6 report, applicability register, independent review and release manifest.

**New trace IDs** — NATIVE/RELEASE V13/EXT-04 V13/COM-03 V13/COM-04 V13/EVO-07 V13/MNT-05

## Decision at L04

Require every in-scope task, acceptance group, language case, applicable inherited test and previous milestone regression to pass on the same submitted build. The reviewer verifies the evidence. The product owner separately records **ACCEPT**, **RETURN** or **PENDING** against that build, catalog and evidence manifest. An MS3 acceptance covers the listed release profiles. Only an explicit ACCEPT closes this milestone.

On failure, retain the failed run, add a regression, repair the implementation, repeat the gate and submit a new attempt. If a human step is missing, identify the participant and next action, deliver the available candidate and keep the decision pending. Do not claim release or live provider support outside the signed scope.

## Engineering task cards

Respect direct dependencies and milestone eligibility. Follow the complete specification for each component.

### L03 · Independent author

After MS2 acceptance, have the reviewer commit privately to an unseen brief and its oracle, then freeze the release build and catalog. Repeat both manual MS1 trials before revealing the third problem. Verify the commitment privately and disclose only the brief and permitted inputs. Exercise manual and assisted construction separately, then export and import into another authorized store. Open the oracle after capturing the outcomes. A changed candidate needs a fresh unseen challenge.

**Prerequisites** — L02 + N06. **Evidence** — `unseen-evidence`.

Both unseen outcomes and a one-wire mutation match an independent oracle. Repeat both S5 scenarios. Old histories and permissions survive. No extension of core or test catalog. Repeat the manual trial and pass GX-01 for a separate assisted design.

### L04 · Release

Close M6. Recheck migrations, restart, identity, all applicable cases, trace exports and explicit deployment boundaries.

**Prerequisites** — L03. **Evidence** — `release-report`.

All mandatory gates pass on the release digest. Document tested profiles and unresolved optional integrations separately. No claims about live providers without evidence. Stop for the MS3 owner decision. Reconcile every mandatory trace ID on the release digest, with substantiated exclusions only under explicit conditions.

## Language cases first due here

Use a separate observation for each variation in a row. Record build, run or draft, expected and observed results, and evidence reference. Keep these results separate from the earlier case registers required for regression.

| ID | Exercise | Pass condition | Evidence |
|---|---|---|---|
| GX-01 · L03 | Repeat the manual trial with assisted design disabled. Then demonstrate creation and a targeted edit on a separate withheld third domain with assistance enabled. | Both tests pass independently on the frozen build. No new core code, fixed responses or hard-wired templates. Applying the proposal still requires separate launch. | Independent manual and assisted evidence on the release build |
