# MS1 · Hands-on authoring MVP

**Agent Studio V15.4 · Milestone 1 of 3 · English implementation brief**

Give the owner one working local designer and debugger. The owner should be able to build a Wiki evidence workflow and a performance optimizer by hand from two empty projects, run each using an ordinary sentence and diagnose its behavior at a specific Round.

## Assignment for the implementation Agent

> Read the complete V15.4 package starting at START_AGENT.md. Execute MS1 only. Start in an empty application repository. No earlier product milestone is required. Use milestones/MS1/Tasks.csv and the acceptance steps below. Preserve every failed attempt. Stop at each checkpoint that requires a person. Do not begin L01 or any MS2 work.

**Scope** — 32 tasks, 14 acceptance groups, 22 newly due language cases. The cumulative language requirement is 22 cases (RT-01–20 and HU-01–02). The migration scope is 001, 002, 003, 004, 005, 006, 007. A group can contain multiple mandatory tests.

Use real graph execution and durable local storage with synthetic sources, measurements and merge events. Keep Design Time proposals disabled in UI and service. Defer migration 008, full evaluation, multi-generation forks, external patch flows, automated governance and the withheld third-domain test. Keep live writes disabled.

## Work sequence

| Slice | Task IDs in dependency order | Working result |
|---|---|---|
| S0 | F01 F02 | Generate only the diagnostic foundation. Confirm restart and idempotency before adding features. |
| S1 | A01 A02 A03 K01 K02 T01 A04 N01 | After storage, editor and runtime may proceed together. K01 and T01 both require A02 and A03. Join K02 and T01 at A04. Add the User Input Node and Interaction Panel. |
| S2 | C01 C02 C03 N02 C04 N03 | Build the shared call interface. Work on conversion and controls concurrently. Join the nested trial and Task Understanding Agent at N03 for durable clarification. |
| S3 | D01 D02 D03 H01 N04 | Build runtime controls and the same-canvas debugger in parallel. Join at D03, then run H01 and N04. Verify interruption, isolation and recovery. |
| S4 | B01 | After both H01 and N04 apply 007 once. Publish the descriptors for the capabilities shared by both tracks. |
| S4W | W01 W02 W03 | Implement and test the Wiki primitives. Author the evidence system from New. |
| S4P | P01 P02 P03 | In parallel with S4W, implement and test performance primitives. Author the optimizer from New. |
| S5 | N05 U01 U02 U03 | Join both tracks at N05. Freeze at U01. Stop for the independent author, then the reviewer, then the owner. |

Follow `START_AGENT.md` for the initial commands. Read `docs/Implementation.md`, `Designer.md`, `Runtime.md`, `Natural_Language.md`, `Wiki.md` and `Performance.md` under `docs/`. For the owner session use `docs/MVP_Walkthrough.md` with `docs/Author_Trial.md`. In the HTML Guide choose “MVP walkthrough”.

## What to deliver

Deliver one runnable checkout or installer, exact launch and reset steps, a frozen manifest, two clean authorized stores, raw fixtures, two author briefs, evidence registers and the reviewer’s observations. At U01 deliver the candidate even if no human is available. Leave U02, U03 and MS1 open until witnessed.

Use the stage folder in the extracted package. Copy `Evidence.csv`, `Acceptance.csv`, `NL_Acceptance.csv`, `TraceEvidence.csv` and `Decision.md` to the application's report directory for this attempt. For each earlier milestone attach fresh regression records under that earlier ID. Store every subcase separately. Use `docs/Milestones.md` for the decision procedure.

## Identity and trial data

Follow docs/Milestones.md. Freeze the application and base catalog. Record author edits, private inputs and expected outcomes in separate trial manifests. A candidate change requires a full retest. Keep evidence outside the clean handoff.

## Proof allocation

Read `docs/Traceability.md` and `docs/Evidence_Review.md` in the complete V15.4 handoff. Each case below identifies a required observation or documented profile decision. Look up its procedure in `trace/Verification.csv`. Keep all cited source subcases. A shared artifact may support several IDs if it proves each one. A case can depend on work in multiple tasks. Its named task owns integration evidence.

Use `docs/Component_Editors.md`, `docs/Historical_Fork.md` and `docs/Usage.md`. Design the 004–006 storage facts before applying the migrations. Demonstrate a seven-Round diagnostic fork separately from the two author-built projects. At U01 submit the entire 232-row form with 228 completed technical rows. Run checks/review_evidence.py MS1 --candidate-only with the build, catalog and file arguments specified in docs/Evidence_Review.md. Four human records remain for U02 and U03. No MS1 exclusion is allowed at row level.

This milestone introduces **232** trace rows. Fill all **232** rows in its cumulative TraceEvidence.csv on this build. Independently verify the source artifacts before requesting the owner’s decision.

## Acceptance session

Use the installed product. Preserve actual results, receipt identities and failed attempts. A local practice result cannot satisfy a product gate.

### MS1-A01 · Cold start and restart

**Tasks** — F01 F02

Reproduce M0 in a disposable directory. Check the submitted candidate separately. Initialize twice, restart twice, exercise CLI and browser probes, and force a failed transaction.

**Pass when** — In disposable M0, find 15 generated source files, a successful doctor check, two initializations at 002 with one store identity and eight passing tests. Separately verify the candidate at 007 for MS1 or 008 for MS2 and MS3. Never bootstrap over a candidate. Key first with 7 yields 8, a single run ID and two events across both restarts. An identical replay returns that ID. Reuse with 8 conflicts. The separate browser probe is visible through the CLI. A failed transaction leaks no partial result.

**Retain** — Separate M0 and candidate manifests, doctor results, store identities, test log, browser and CLI receipts, restart and rollback records.

**New trace IDs** — NATIVE/BOOT NATIVE/DURABLE

### MS1-A02 · Data edits and preserved inputs

**Tasks** — A01 A02 A03 A04 N01

Create text and record inputs. Add an optional field. Rewire B.width only. Relaunch with a sentence.

**Pass when** — Observe (7,2), (5,4) and (7,2) on the original revision. Preserve both input versions. Disabled Design Time cannot mutate the draft.

**Retain** — Project revisions, binding diff, two run IDs and inputs.

**New trace IDs** — NATIVE/STORE NATIVE/CANVAS NATIVE/DATA NATIVE/EXEC NATIVE/WIRE NATIVE/INPUT V13/UIX-02 V13/DAT-01 V13/DAT-02 V13/DAT-03 V13/DAT-04 V13/DAT-06 V13/DAT-07 V13/DAT-08 V13/VIS-01 V13/VIS-03 V14/A1 V14/A2 V14/A3 NL/RT-01 NL/RT-02 NL/RT-03 NL/RT-04

### MS1-A11 · Independent catalog editing

**Tasks** — K01 A02 A03 C01 C02

Author separate Model, Tool and Policy definitions. Try denied operations, archive a pin and inspect callers under different permissions.

**Pass when** — Save and reopen each type independently. Reject unsupported settings, unauthorized writes and wider grants. A restricted caller cannot leak through dependency inspection. Verify old pins after archive.

**Retain** — Drafts, envelopes, dependency views and denied writes.

**New trace IDs** — NATIVE/CATALOG NATIVE/MODEL NATIVE/TOOL NATIVE/POLICY V13/LIB-03 V13/LIB-04 V13/ADP-01 V13/ADP-02 V13/ADP-03

### MS1-A12 · Skill package integrity

**Tasks** — K02 D03 A04

Round-trip a Skill, edit one sentence, try broken references and race two saves. Verify the authorized host loads only its own package.

**Pass when** — Run E01–E05 and E25 at every editor build. Check YAML, local references, invalid paths, modes, a concurrent save and Undo. Preserve an unrelated binary and the original pin.

**Retain** — Hashes, mode comparison, diagnostics and denied reads.

**New trace IDs** — NATIVE/SKILL NATIVE/ISOLATE V13/E01 V13/E02 V13/E03 V13/E04 V13/E05 V13/E13 V13/E15 V13/E25 V13/ISO-01 V13/ISO-02 V13/ISO-03 V13/ISO-04 V13/ISO-05 V13/ISO-06 V14/C3

### MS1-A13 · Usage from the first call

**Tasks** — T01 A04

Use an opaque, zero, partial and streaming provider. Repeat the final report, retry one attempt and request an unsupported cap.

**Pass when** — Prove absence differs from zero. Show partial coverage and retries without double counting final or cumulative reports. Refuse unenforceable hard token limits. No provider billing API required.

**Retain** — Usage ledger, historical cuts and dispatch counts.

**New trace IDs** — NATIVE/USAGE V13/USG-01 V13/USG-02 V13/USG-03 V13/USG-04 V13/USG-05 V13/USG-06 V13/USG-09

### MS1-A03 · Composition and control flow

**Tasks** — C01 C02 C03 C04

Convert a leaf. Add existing, new and nested Agents. Exercise both branches, a bounded nested Loop, retry and parallel approval. Undo and Redo conversion and simulate failed persistence. Roll back one site after an unrelated edit and round-trip a native graph in this store.

**Pass when** — Configuration survives in the first child. Pins are independent. Reject a cycle. A repeated callback joins once. A retry keeps its Round. Each new inner Loop starts at 1. Restore draft, wires, selection and viewport. Failure is atomic. A new parent revision restores only the selected pin. Imported outputs agree. An invalid import adds no draft.

**Retain** — Before and after pins, both child paths, approval and Join events.

**New trace IDs** — NATIVE/AGENT NATIVE/WORKFLOW NATIVE/CONVERT NATIVE/CONTROL NATIVE/LOOP NATIVE/NEST V13/WFA-01 V13/WFA-02 V13/WFA-03 V13/WFA-04 V13/WFA-05 V13/WFA-06 V13/WFA-07 V13/WFA-08 V13/WFA-09 V13/WFA-10 V13/WFA-11 V13/WFA-12 V13/WFA-13 V13/WFA-14 V13/WFA-15 V13/UIX-01 V13/UIX-03 V13/NLP-01 V13/NLP-03 V13/NLP-05 V13/NLP-06 V13/COM-01 V13/COM-02 V13/LIB-01 V13/LIB-02 V13/AGT-01 V13/AGT-02 V13/AGT-03 V13/AGT-04 V13/VIS-02 V13/CAN-04 V13/CAN-05 V13/CAN-06 V13/CAN-07 V13/CAN-08 V13/CAN-09 V13/CAN-10 V13/CAN-11 V13/CAN-14 V13/CMP-01 V13/CMP-02 V13/CMP-03 V13/CMP-04 V13/CMP-05 V13/CMP-06 V13/CMP-07 V13/CMP-08 V13/CMP-09 V13/CMP-10 V13/CMP-11 V14/B1 V14/C1 V14/C2

### MS1-A04 · Clarification and recovery

**Tasks** — N02 N03 N04

Ask an incomplete question, restart during clarification and race two answers. Exhaust a budget in a fresh run. Revoke authority between admission and resolution of a clarification.

**Pass when** — Exactly one authorized answer wins. At most N questions and N+1 evaluations. No domain action before validation. Clarification never approves work. RT-01–20 all pass by U01. Fence the answer without a usable binding or business dispatch.

**Retain** — Field origins, wait key, dispatch counts and 20 case receipts.

**New trace IDs** — NATIVE/INTENT NATIVE/CLARIFY NATIVE/INTAKE NL/RT-05 NL/RT-06 NL/RT-07 NL/RT-08 NL/RT-09 NL/RT-10 NL/RT-11 NL/RT-12 NL/RT-13 NL/RT-14 NL/RT-15 NL/RT-16

### MS1-A05 · Debugging and isolation

**Tasks** — D01 D02 D03

Break at one call site, step in, over and out. Fail an assertion, retry, inspect a prior event and attempt an unauthorized Skill or field.

**Pass when** — Select run, call, Loop, Round, attempt and event. Explain data, control and computation. Keep failed quality, exclude future values and reject unauthorized access or duplicate effects.

**Retain** — Two event cuts, assertion verdict, worker ledger and access denials.

**New trace IDs** — NATIVE/RECOVER NATIVE/INSPECT NATIVE/STEP NATIVE/ASSERT V13/UIX-04 V13/NLP-02 V13/NLP-04 V13/TXN-01 V13/TXN-02 V13/TXN-03 V13/TXN-04 V13/BRK-01 V13/BRK-02 V13/BRK-03 V13/BRK-04 V13/BRK-05 V13/AST-01 V13/AST-02 V13/AST-03 V13/AST-04 V13/OBS-01 V13/OBS-02 V13/OBS-03 V13/TRC-01 V13/TRC-02 V13/TRC-03 V13/TRC-04 V13/TRC-05 V13/TRC-06 V13/TRC-07 V13/TRC-08 V13/TRC-09 V13/TRC-10 V13/TRC-11 V14/B2 V14/B3 V14/C4

### MS1-A14 · Historical Round fork

**Tasks** — H01 D03 T01

Run the seven-Round test. Fork before R6 unchanged, then with sample 68. Fork after R6 with goal 68. Replay the confirmation. Try a simulated edit of measured data and a cut inside a business Loop after a flat intake.

**Pass when** — In the seven-Round test, no new work in R1–5. Before R6 unchanged produces 76 then 69. Sample 68 ends at R6. After R6 goal 68 yields partial 69. Fresh work, one launch and unchanged parent are independently observed. For DAT-05, change an observed value only on a simulated copy. At U01 also fork the business Loop beneath a flat caller after clarification. Reuse the sealed binding without repeating intake or inheriting approval.

**Retain** — Prefix and suffix call ledgers, cut, parent digest, child identities, verdicts and new spend.

**New trace IDs** — NATIVE/FORK NATIVE/LEDGER V13/BRK-06 V13/USG-07 V13/DBG-01 V13/DBG-02 V13/DBG-03 V13/DBG-04 V13/DBG-05 V13/DBG-06 V13/DBG-07 V13/DBG-08 V13/DBG-09 V13/DBG-10 V13/DBG-11 V13/DBG-14 V13/DBG-15 V13/DBG-16 V13/DBG-17 V13/DBG-18 V13/DBG-19 V13/DBG-25 V13/DBG-26 V13/DBG-29 V13/DBG-30 V13/DAT-05

### MS1-A06 · Wiki evidence quality

**Tasks** — B01 W01 W02 W03

Execute the native Wiki suite and W-A through W-E. Change evidence, wording, authorization and budget separately.

**Pass when** — Review all source revisions, questions and claim links. Reopen C7 and C9, then cite E12@2 and E14@1. A wording-only repair skips research. Missing CI yields a gap. Denial is distinct.

**Retain** — Source and claim set reconciliation, Writer inputs and invocation counts.

**New trace IDs** — NATIVE/PROVIDERS NATIVE/SOURCES NATIVE/CLAIMS NATIVE/REPAIR V13/INT-01 V13/WIKI-01 V13/WIKI-02 V13/WIKI-03 V13/WIKI-04 V13/WIKI-05 V13/WIKI-06 V13/WIKI-07

### MS1-A07 · Performance feedback

**Tasks** — B01 P01 P02 P03

Execute the native performance suite and P-A through P-E. Change estimates, result, guard, target, authorization and merge events.

**Pass when** — Synthetic 100 → 76 → 69 µs, fresh ranking and exactly two promotions. Reject 99. Guard 204 passes against 200, above 204 fails. A changed head requires revalidation. Duplicate merge advances once.

**Retain** — Ranking inputs, measurements, approvals, merge IDs and replay ledger.

**New trace IDs** — NATIVE/MEASURE NATIVE/RANK NATIVE/GUARD V13/PERF-01 V13/PERF-02 V13/PERF-03 V13/PERF-04 V13/PERF-05 V13/PERF-06 V13/PERF-08 V13/PERF-09 V13/PERF-10 V13/PERF-11 V13/PERF-13

### MS1-A08 · Integrated candidate

**Tasks** — N05 U01

Run both typed baselines, both message paths and gap variants on the frozen candidate. Remove supplied projects and loaders.

**Pass when** — All technical prerequisites pass on one build. No hidden workflow or real effects. Deliver a launchable candidate, two empty stores and independent task briefs. Verify 228 technical receipts with --candidate-only. Keep exactly four unverified human rows.

**Retain** — Build manifest, launch and reset instructions, complete technical receipts.

**New trace IDs** — NATIVE/LANG NATIVE/FREEZE NL/RT-17 NL/RT-18 NL/RT-19 NL/RT-20

### MS1-A09 · Independent author trial

**Tasks** — U02

Independent author builds both systems from blank in the UI, wires both entry flows and runs HU-01. Demonstrate component editing, usage and the historical branch. Use new stores untouched by U01 diagnostic runs.

**Pass when** — Two clean origins and distinct IDs. No imported or generated routing, programmer assistance or code edits. Author explains a correction, output origin, changed binding and older trace in each. Explain exactly which suffix calls reran.

**Retain** — Human identity, observed steps, timestamps and two project histories.

**New trace IDs** — NATIVE/AUTHOR NL/HU-01

### MS1-A10 · Independent review

**Tasks** — U03

Independent reviewer runs HU-02 with hidden paraphrases and changed observations. Reconcile the full author trial.

**Pass when** — Changed inputs change the correct path. No hard-coded responses or domain-specific engine. All required subcases pass on the submitted candidate. Stop for owner review.

**Retain** — Independent oracle, mutation diffs, actual outcomes and reviewer recommendation.

**New trace IDs** — NATIVE/REVIEW NL/HU-02

## Decision at U03

Require every in-scope task, acceptance group, language case, applicable inherited test and previous milestone regression to pass on the same submitted build. The reviewer verifies the evidence. The product owner separately records **ACCEPT**, **RETURN** or **PENDING** against that build, catalog and evidence manifest. An MS1 acceptance makes MS2 eligible. Only an explicit ACCEPT closes this milestone.

On failure, retain the failed run, add a regression, repair the implementation, repeat the gate and submit a new attempt. If a human step is missing, identify the participant and next action, deliver the available candidate and keep the decision pending. Do not begin L01 or any MS2 work.

## Engineering task cards

Respect direct dependencies and milestone eligibility. Follow the complete specification for each component.

### F01 · Integration

Verify the distribution. Generate the M0 diagnostic application in a new sibling and retain the source manifest before initialization. On later gates reproduce M0 separately and check the candidate in its own store.

**Prerequisites** — Empty repository. **Evidence** — `boot-log`.

In disposable M0, find 15 generated source files, a successful doctor check, two initializations at 002 with one store identity and eight passing tests. Separately verify the candidate at 007 for MS1 or 008 for MS2 and MS3. Never bootstrap over a candidate.

### F02 · Runtime

Exercise the CLI and browser probes against a common store, then repeat on the candidate in a dedicated diagnostic store. Restart the service twice in each trial.

**Prerequisites** — F01. **Evidence** — `restart-log`.

Key first with 7 yields 8, a single run ID and two events across both restarts. An identical replay returns that ID. Reuse with 8 conflicts. The separate browser probe is visible through the CLI. A failed transaction leaks no partial result.

### A01 · Data

Implement 003_definitions and 004_runtime. Seed two synthetic scoped principals and distinct role capabilities. Preserve the probe. Add project-scoped drafts, registry pins, policy checks and frozen inputs. Include T01 dispatch and metering records in the original 004 design before applying it.

**Prerequisites** — F02. **Evidence** — `migration-tests`.

Fresh and populated installs pass. Reject a stale writer, a mutable run input and a cross-project reference. Reopen identical content by digest.

### A02 · UI

Ship the single canvas, inspector and library. Create local Agent, Skill and type revisions and multiple named data ports.

**Prerequisites** — A01. **Evidence** — `editor-recording`.

From New, add a quoted note and a record. Add an optional field. Existing projection and old revision stay unchanged. Reopen the saved draft.

### A03 · Runtime

Compile and run a flat schema 4 graph with an authorized local provider. Expose run, event, result and source reads.

**Prerequisites** — A01. **Evidence** — `api-test`.

Freeze both inputs before work. One command replay gives one operation. Reject incompatible units, unknown pins and missing sources with a location.

### K01 · Catalog

Create reusable Model, Tool and Policy definitions from empty drafts. Provide catalog search, version inspection, reverse dependencies, archive and isolated tests in the same workspace.

**Prerequisites** — A02 + A03. **Evidence** — `editor-lifecycle`.

Save and reopen each type independently. Reject unsupported settings, unauthorized writes and wider grants. A restricted caller cannot leak through dependency inspection. Verify old pins after archive.

### K02 · Skill editor

Implement the independent package editor with tree, exact byte preservation, diff, diagnostics, private drafts, safe import and explicit revision selection.

**Prerequisites** — K01. **Evidence** — `package-roundtrip`.

Run E01–E05 and E25 at every editor build. Check YAML, local references, invalid paths, modes, a concurrent save and Undo. Preserve an unrelated binary and the original pin.

### T01 · Runtime metering

Record dispatch attempts, timing and append-only usage observations in 004. Expose provenance, coverage and applicable budget checks at the selected event.

**Prerequisites** — A02 + A03. **Evidence** — `attempt-usage`.

Prove absence differs from zero. Show partial coverage and retries without double counting final or cumulative reports. Refuse unenforceable hard token limits. No provider billing API required.

### A04 · Integration

Build the two-site counter from Unified Product section 6A through step 3. Reload both histories.

**Prerequisites** — A02 + A03 + K02 + T01. **Evidence** — `two-run-diff`.

Changing only B.width changes the result from (7,2) to (5,4). The original version still returns (7,2). No template or business name controls the run.

### N01 · UI

Add User Input Node, authorized references, User Output and the Interaction Panel. Freeze the original message as a public input. Enable a direct-text workflow.

**Prerequisites** — A04. **Evidence** — `entry-bindings`.

Explicit Run Time target, idempotent launch, preserved text, accessible result and no draft writes. Design Time is visible but disabled until G1.

### C01 · Runtime

Implement 005_composition, sealed workflow calls, binding preview and atomic adoption. Author a callable child from scratch. Persist safe restart boundaries in 005 for H01.

**Prerequisites** — A04 + N01. **Evidence** — `composition-test`.

Reject A to B to A and a missing child. Two callers share one definition but have different invocation and input identities.

### C02 · UI

Convert a configured leaf in place, open the child and add an existing Agent, a new Agent and a nested Workflow Agent.

**Prerequisites** — C01. **Evidence** — `conversion-diff`.

First step keeps the entire leaf configuration. Observe equivalent results before extending. Failed adoption changes no pins. A second site stays on its earlier version. Undo and Redo restore selection, viewport, IDs, unsaved edits and wiring. A failed conversion leaves no partial change. Adopt at one site and roll back by a new parent revision. Keep the unrelated edit, running invocation and sibling pin intact (WFA-12).

### C03 · Runtime

Implement Decision, Branch, Merge, Fork, Join, bounded Loop, explicit carry, Wait, retry classification and budgets.

**Prerequisites** — C01. **Evidence** — `scheduler-tests`.

Test both cases, missing inputs, repeated callbacks and one waiting arm. Join once. Distinguish fresh Round from attempt. Reject unbounded cycles.

### N02 · Agent contracts

Add optional replaceable Task Understanding Agent, versioned TaskProposal, trusted validator and TaskSpec projections.

**Prerequisites** — C03. **Evidence** — `interpretation-cases`.

Paraphrases and corrections map to traceable fields. Ambiguity or invalid provenance cannot trigger a business action.

### C04 · Integration

Author a nested Loop through a child and a parallel check with an approval in one arm. Export native schema 4 and stage a same-store import to a new draft. Preview the closure and validate before writing.

**Prerequisites** — C02 + C03. **Evidence** — `nested-trace`.

Each inner call starts at local Round 1. Selected inner output traces to exactly one outer Round. Reject and approve reach different authored paths. An authorized round trip preserves outcomes. Reject missing pins, cycles and unauthorized dependencies atomically.

### N03 · Runtime

Compile the bounded clarification flow. Implement T13 questions and answers, explicit limits, partial returns, timeout and cancellation.

**Prerequisites** — C04 + N02. **Evidence** — `clarification-receipts`.

N replies permit N+1 evaluations. No duplicated answer, approval, child launch or premature business work.

### D01 · Runtime

Install 006_debug and expose safe commands, continuation guards and event cuts. Include H01 restart data and immutable origin links in the original 005/006 designs before use.

**Prerequisites** — C04 + N03. **Evidence** — `fault-report`.

Fault tests in Runtime pass. A duplicate resume or receipt produces no extra work. Stale attempts cannot commit.

### D02 · UI

Show the same graph in Debug. Implement selection by run, path, Round, attempt, event and version. Add watches and typed rules.

**Prerequisites** — C04 + N03. **Evidence** — `debug-recording`.

Step into, over and out, stop, pin, compare, find producer and return to draft. No future data at an earlier cut. One call site rule leaves the other untouched.

### D03 · Integration

Run the V14 section 6B counter through failed assertion, retry, partial budget exit and successful path. Enforce role isolation.

**Prerequisites** — D01 + D02. **Evidence** — `debug-and-policy`.

A at outer Round 2 sees 7 then 5. Returning (0,1) retains failed quality. Limit two returns partial (3,2). Copied Skill marker, forbidden field and ungranted tool are blocked.

### H01 · Debugger

Fork a recorded outer Round in the same workspace. Preview the precise restart boundary, validate an override and launch an isolated child run using the ordinary scheduler.

**Prerequisites** — D03 + T01. **Evidence** — `historical-branch`.

In the seven-Round test, no new work in R1–5. Before R6 unchanged produces 76 then 69. Sample 68 ends at R6. After R6 goal 68 yields partial 69. Fresh work, one launch and unchanged parent are independently observed. For DAT-05, change an observed value only on a simulated copy. At U01 also fork the business Loop beneath a flat caller after clarification. Reuse the sealed binding without repeating intake or inheriting approval.

### N04 · QA

Verify interaction recovery, policy checks, linked field origins and immutable event cuts.

**Prerequisites** — D03. **Evidence** — `interaction-recovery`.

All documented failure points pass. One authorized answer survives restart, historical inspection sends nothing, and the local and root budgets are distinct.

### B01 · Data

Apply 007_domains once. Register local data, policies, adapter descriptors, typed task and End signatures for both labs. Keep the author catalog free of prepared graphs.

**Prerequisites** — D03 + N04 + H01. **Evidence** — `catalog-digest`.

Freeze descriptor interfaces only. Unimplemented handlers cannot run. No seeded roles with graph wiring. Disable external writes.

### W01 · Wiki

Implement independent local search, versioned reads, four role contracts, source audit and claim gate using the Wiki authoring lab.

**Prerequisites** — B01. **Evidence** — `wiki-coverage`.

All submitted evidence revisions, claims and questions are checked. Writer sees only eligible evidence. A missing verdict and borrowed read each fail closed.

### W02 · Integration

Author the native Wiki project from New. Introduce the documented R2 correction during review.

**Prerequisites** — W01. **Evidence** — `wiki-trace`.

Both C7 and C9 reopen. Round 2 cites E12@2 and E14@1. No stale claim, late approval or unverified text escapes.

### W03 · QA

Mutate evidence, wording, grants and available sources independently.

**Prerequisites** — W02. **Evidence** — `wiki-negative`.

Writer-only repair skips research. Mixed findings go to Researcher first. Two unchanged searches end at Round 4 with C7 only. Denial fails with access_denied. A capped repeat yields partial budget_exhausted. Re-test isolation on actual role bindings. Trace an exact claim back to a versioned source.

### P01 · Performance

Implement pinned local profiles, reservations, matched measurements, validation, two linked local PR artifacts, Wait and simulated merge receipts.

**Prerequisites** — B01. **Evidence** — `performance-gate`.

Independently check scores, exact cutoffs, phase and identities. No real PR, repository, hardware or provider action.

### P02 · Integration

Author the native performance project from New. Approve a local subject and replay duplicate merge after restart.

**Prerequisites** — P01. **Evidence** — `performance-trace`.

100 to 76 to 69 microseconds. Profile m1 afresh. Two linked pairs, two promotions and a 31 percent latency reduction. Each accepted merge advances once.

### P03 · QA

Mutate a candidate, guard, measured commit, estimate, budget and authorization.

**Prerequisites** — P02. **Evidence** — `performance-negative`.

Reject 99, keep b0 and reserve sync. A guard above 204 rejects without promotion. A changed head requires validation. Missing merge proof cannot promote. Empty inventory ends with a reason.

### N05 · Integration

Manually wire both natural-language entry graphs and run the typed baselines on the integrated application.

**Prerequisites** — W03 + P03. **Evidence** — `two-language-runs`.

Complete both labs and corresponding gap variants. Demonstrate no automatic device substitution or authorization. Retain evidence for RT-01 through RT-20.

### U01 · Integration

Freeze the common executable and provider catalog, preinstall only authorized primitives and raw observations. Re-run both tracks at this digest.

**Prerequisites** — W03 + P03 + N05. **Evidence** — `frozen-build`.

Clean stores and fresh IDs. One build. Both technical suites and all prior V15 slice tests pass. Record the actual evidence bundle and a first-run record using only permitted synthetic data. Include RT-01 through RT-20 evidence on this exact build. Verify every due non-human trace row and the seven-Round fork fixture on this frozen build. On the unchanged candidate run the MS1 candidate-only check with 228 technical rows and four untouched human rows. Record the checker output. Prepare two new, isolated author stores outside all technical tests.

### U02 · Independent author

Have a person independent of implementation construct the two systems in the UI under the owner trial protocol. No graph imports, generated routing, code edits or developer intervention. Use one fresh store per project. Neither store may contain a technical, rehearsal or seven-Round diagnostic project.

**Prerequisites** — U01. **Evidence** — `author-trial`.

Two separate blank origins. Author can alter one binding or condition, explain the result through the debugger, recover a prior trace and reuse a child. Capture identity and observations. Verify distinct author and reviewer sessions. HU-01 requires two manual message entry flows and ordinary-language operation, with design assistance disabled. Demonstrate a shared component edit, fork an earlier Round and explain new versus inherited work.

### U03 · Reviewer

Change both test observations without telling implementers the expected routes. Review the evidence and exclusions.

**Prerequisites** — U02. **Evidence** — `review-verdict`.

Independent outcomes match. No name switch, hidden flow or replay substitution. Pass HU-02 with withheld paraphrases. Attach U02 observations and the independent review. Stop for the MS1 owner decision.

## Language cases first due here

Use a separate observation for each variation in a row. Record build, run or draft, expected and observed results, and evidence reference. Keep these results separate from the earlier case registers required for regression.

| ID | Exercise | Pass condition | Evidence |
|---|---|---|---|
| RT-01 · N01 | In a blank graph wire User Input directly to a text Agent and User Output. Submit Chinese and English text, a newline and Unicode punctuation. | One run for each intentional send. Exact message survives. No interpretation node is required. The displayed result links to the matching operation. | Input versions and response event IDs |
| RT-02 · N01 | Submit whitespace only to a text-required port, then a permitted attachment plus text. Try an oversize file, revoked context and an ungranted URL. | Invalid entries enqueue no work. Valid content is frozen with its authorized digest. No automatic URL fetch, code execution or unrelated history. | Draft diagnostics and dispatch ledger |
| RT-03 · N01 | Switch projects while typing and select an older revision. Attempt a Design Time submission during MVP. | The original Run Time buffer survives. No silent target switch. Both UI and service prevent early proposals. Nothing is reinterpreted as a Run Time instruction. | Before and after project heads and run counts |
| RT-04 · N01 | Lose the launch response, resend the exact request, then reuse its key with changed content. Start a deliberate second run. | One launch and immutable input binding for the retry. Changed reuse conflicts. A distinct request creates an independent run. The original cut is unchanged. | Request receipts and launch IDs |
| RT-05 · N02 | Ask a complete question with explicit release, then paraphrase it. Replace the understanding leaf with a compatible Workflow Agent. | Both phrasings yield equivalent typed facts. No unnecessary question. Each valid submission has one business invocation. No engine edit or prompt lookup table. | Two proposals, pins and mapped input |
| RT-06 · N02 | Submit two releases without precedence, then an explicit correction. Submit a bare goal of 70 with no metric or unit in a separate trial. | Ask about ambiguity. Preserve prior message versions. Resolve an explicit correction once. Do not silently invent units or override policy. | Validation differences and field origins |
| RT-07 · N02 | Make the Agent claim complete with a required field absent. Forge a measurement or grant in text. Return a malformed proposal separately. | Trusted checks keep gaps open. No trusted value or permission is manufactured. Reject malformed technical output as a fault, never an empty valid task. | Validation reasons and zero prohibited operations |
| RT-08 · N03 | Set reply limit two. Supply two partial replies whose combination is sufficient. In a second run supply all missing fields in one answer. | First run evaluates three times, asks twice and calls the domain once. Second asks only once. Both keep the same root run within their turns. No experiment or research charge during intake. | Turn sequence, Loop path and reservation counters |
| RT-09 · N03 | Use zero allowed replies on an incomplete input. Then exhaust two replies on a fresh run. Test a final complete answer separately. | No question when N is zero. At most N questions and N+1 evaluations. Unresolved runs return partial clarification_limit with explicit gaps and zero business calls. Final success wins. | Wait count, final result and typed exit |
| RT-10 · N03 | Race two respondents. Retry the accepted key with identical content and then changed content. Address the wrong question or run. | One admission, Answer and continuation. Same key reuses one receipt. Changed reuse conflicts. Stale or foreign requests have no effect. | T13a, T13b and T13c receipts |
| RT-11 · N03 | Force both commit orders at the deadline and send a late reply. Cancel a separate waiting run. | First eligible admission committed in time wins. Timeout first yields partial clarification_timeout. Neither late reply nor a cancelled token restarts work. | Database order, deadlines and cancellation fence |
| RT-12 · N04 | Inject each crash in Runtime §7. Repeat in a waiting child with another independent arm active. | Restore the same question and deadline. The second arm may progress. One accepted reply produces one repeat. Downstream scheduling and child consumption occur once. | Recovery log, held activation and child seals |
| RT-13 · N04 | Answer a clarification with an approval payload. Target an approval with free text. Try Step, Continue and a provider callback as substitutes. | Wrong purposes cannot advance the target. Debug controls have no review authority. A valid plain-text answer can supply data only. Display separately scoped actions. | Denials and unchanged pending records |
| RT-14 · N04 | Revoke access during a wait. Try a foreign session, an unapproved attachment and text asking to expose another Agent's Skill. In a separate run, revoke authority after answer admission at T13b but before resolution. | No disclosure, privileged dispatch or permission expansion. Recheck already-visible history, clear cached fields and deny protected access. No fallback using stale context. Fence the admitted slot at T15 with access_denied unless a stronger blocked reason applies. No usable binding or business dispatch. | Redacted UI and server-side access receipts |
| RT-15 · N04 | Select an answer, a normalized field, an older event cut and the source of a response. Replay. Submit a post-dispatch correction. | Trace every visible field to permitted versions. No later reply appears at the old cut. Replay sends nothing. A correction creates a new run only on explicit submission. | Event cuts, navigation recording and dispatch count |
| RT-16 · N04 | Set a tight root activation budget during clarification. Separately exercise a local repeat cap. | Root budget exhaustion blocks with root_budget_exhausted. A denied local repeat publishes its partial budget result. No phantom Round or extra business call. | Shared budget ledger and effective route |
| RT-17 · N05 | Run the Wiki question without a release, restart, answer R2 and introduce the stale source. Withhold the new CI log on another run. | No search until ready. One Wiki invocation starts its own Round 1. Corrected C7 cites E12@2 and C9 cites E14@1. Missing verification leaves C7 and an explicit Q2 gap. | Source receipts, task version, claims and two response cuts |
| RT-18 · N05 | Use the authorized fake profile and ask for optimization without a goal. Answer 70 microseconds, then repeat with 80. Try to approve via ordinary text. | No premature work or text approval. The 70 run produces verified synthetic results 100 to 76 to 69. The 80 run stops after 76. No earlier result changes. | Task parameters, subject receipts and matched measurements |
| RT-19 · N05 | Request RMSNorm on BMG without an authorized BMG profile. Provide FP16, shape and target over two replies. | Trace the requested fields and sources. Return partial profile_unavailable and keep the optimizer undispatched. Never substitute fake-gpu-0. A separate forbidden profile test fails access checks. | Typed gaps and zero optimizer dispatches |
| RT-20 · N05 | Rerun both original typed exercises and a direct-text graph without any task interpreter. | Existing input names, contracts, results and applicable entry permissions are preserved. Only user-wired graphs perform interpretation. | Typed and direct control runs |
| HU-01 · U02 | An independent person manually builds the two entry graphs and both domain workflows in clean stores, then uses ordinary sentences and follows the trace. | No template, generated wiring, raw graph input or programmer help. The person identifies one missing field, a later correction and a result source in each project. | Human observation and permitted recording |
| HU-02 · U03 | An independent reviewer changes one field or external observation per system and tests a withheld paraphrase after the freeze. | One integrated build passes both paths. Human evidence is separate from automation and owner confirmation. No hard-coded message or output substitution. | Reviewed trial record and disclosure of open items |
