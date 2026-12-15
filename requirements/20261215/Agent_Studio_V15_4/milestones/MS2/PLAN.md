# MS2 · Assisted design and evaluation

**Agent Studio V15.4 · Milestone 2 of 3 · English implementation brief**

Let an author request a graph change in natural language, review it and decide whether to apply it. Evaluate a revised component against a control, adopt it at a chosen site and restore the previous behavior. Keep manual authoring intact.

## Assignment for the implementation Agent

> Read the complete V15.4 package starting at START_AGENT.md. Execute MS2 only. Require a verifiable MS1 ACCEPT decision. Start from the accepted revision, preserve its evidence and use a copy of the populated store for upgrade testing. Use milestones/MS2/Tasks.csv and the acceptance steps below. Preserve every failed attempt. Stop at each checkpoint that requires a person. Do not begin L03 or reveal the withheld task.

**Scope** — 6 tasks, 8 acceptance groups, 7 newly due language cases. The cumulative language requirement is 29 cases (DT-01–07 plus MS1 regression). The migration scope is 008. A group can contain multiple mandatory tests.

Use migration 008 after M0–M4. Keep authoring proposals separate from Run Time questions and from adoption approval. Reserve the third-domain challenge for MS3. Neither a profile switch nor a proposed change authorizes an external effect.

## Work sequence

| Slice | Task IDs in dependency order | Working result |
|---|---|---|
| G1 | L01 | Close M0–M4 in order. Keep the original tests, add migration and debugger coverage and preserve loaded histories. |
| G1 | Q01 | Install 008 once. Save independent expectations and regression cases. |
| G1 | Q02 | Run paired trials and align first divergence, usage and scope. |
| G1 | Q03 | Review one-site adoption, rollback, verification and CI. |
| G1 | L02 | Reconcile M5, joint checks and Pilot-42. |
| G1 | N06 | Implement proposal editing. Freeze the combined build and repeat the earlier checks after the editor changes. |

Read `docs/Legacy_Map.md`, `docs/Design_Time.md` and `docs/NL_Acceptance.md`. Use `reference/baseline/V13/Greenfield.md` §7 for application verification and the evidence validators. Test the disabled profile separately from the enabled one.

## What to deliver

Deliver an upgradeable build, upgrade and recovery instructions, both profile configurations, the proposal editor, evaluation and adoption records, reviewed pilot evidence, all MS1 regression receipts and the M5 report on the latest candidate.

Use the stage folder in the extracted package. Copy `Evidence.csv`, `Acceptance.csv`, `NL_Acceptance.csv`, `TraceEvidence.csv` and `Decision.md` to the application's report directory for this attempt. For each earlier milestone attach fresh regression records under that earlier ID. Store every subcase separately. Use `docs/Milestones.md` for the decision procedure.

## Identity and trial data

Follow docs/Milestones.md. Freeze the application and base catalog. Record author edits, private inputs and expected outcomes in separate trial manifests. A candidate change requires a full retest. Keep evidence outside the clean handoff.

## Proof allocation

Read `docs/Traceability.md` and `docs/Evidence_Review.md` in the complete V15.4 handoff. Each case below identifies a required observation or documented profile decision. Look up its procedure in `trace/Verification.csv`. Keep all cited source subcases. A shared artifact may support several IDs if it proves each one. A case can depend on work in multiple tasks. Its named task owns integration evidence.

Use `docs/Evaluation.md` after L01. Prove V14/A4 on a second authorized store. L02 must also reconcile the historical conversion and integration sets with the Pilot. Repeat everything at the final N06 digest.

This milestone introduces **125** trace rows. Fill all **357** rows in its cumulative TraceEvidence.csv on this build. Independently verify the source artifacts before requesting the owner’s decision.

## Acceptance session

Use the installed product. Preserve actual results, receipt identities and failed attempts. A local practice result cannot satisfy a product gate.

### MS2-A01 · Upgrade and compatibility

**Tasks** — L01

On a clean checkout and a populated MS1 copy, exercise the complete M0–M4 sequence. Repeat V14 §6A step 4 in a second authorized store.

**Pass when** — Compatibility loaders, original schema 2 fixtures, conversion and advanced debugger tests pass. Inspect R6/R5 attempt 2 at commits 50 and 53. Restart yields one R7. Verify (7, 2) with separate invocations and preserved outcome mapping.

**Retain** — Cumulative reports, loaded history, snapshot comparisons and fault receipts.

**New trace IDs** — NATIVE/LOAD NATIVE/PATCH V13/WFA-16 V13/TXN-05 V13/TXN-06 V13/TXN-07 V13/INT-02 V13/DBG-12 V13/DBG-13 V13/DBG-20 V13/DBG-21 V13/DBG-22 V13/DBG-23 V13/DBG-24 V13/DBG-27 V13/DBG-28 V13/RUN-01 V13/RUN-02 V13/RUN-03 V13/TRC-12 V13/TRC-13 V13/TRC-14 V13/E06 V13/E10 V13/E11 V13/E12 V13/E14 V13/E19 V13/E20 V13/E22 V13/ENG-01 V13/ENG-02 V13/ENG-03 V13/ENG-04 V13/ENG-05 V13/ENG-06 V13/ENG-07 V13/CFG-01 V13/REC-01 V13/REC-02 V13/CFG-02 V13/CFG-03 V13/PERF-07 V13/REC-03 V13/PERF-12 V13/ENG-08 V13/CAN-01 V13/CAN-02 V13/CAN-03 V13/CAN-12 V13/CAN-13 V13/CMP-12 V14/A4

### MS2-A06 · Feedback and saved tests

**Tasks** — Q01

Save one historical fault as a regression. Test a deliberate failure and an unknown expected observation.

**Pass when** — A reviewed failure is reproducible. Missing evidence cannot pass, a failed result cannot approve itself and a changed dependency cannot silently update the expected value.

**Retain** — Feedback IDs, reviewed fixtures and verdicts.

**New trace IDs** — NATIVE/FEEDBACK V13/EVO-01 V13/REG-01 V13/REG-02 V13/REG-03

### MS2-A07 · Paired trials and comparison

**Tasks** — Q02

Run paired changes with an incomplete pair, changed control path, delayed bill and overlapping spans.

**Pass when** — Differentiate elapsed and device time, inherited and fresh work, and missing and partial pairs. Show the first change in input or route. Enforce shared budgets. Test declared P2 scope.

**Retain** — Pair ledger, first difference and coverage.

**New trace IDs** — NATIVE/PAIR NATIVE/DIFF NATIVE/METER V13/EVO-02 V13/USG-08 V13/USG-10 V13/EXP-01 V13/EXP-02 V13/EXP-03 V13/EXP-04 V13/EXP-05 V13/DIF-01 V13/DIF-02 V13/DIF-03 V13/CST-01 V13/CST-02 V13/E09 V13/E16 V13/E26 V13/E27

### MS2-A08 · Governance and rollback

**Tasks** — Q03

Race adoption and approval. Retry a lost commit. Fail verification and restore one site.

**Pass when** — Reject stale or widened approvals. Retry a lost receipt. Reopen failed verification. Restore a site through a new revision while preserving unrelated edits. A deterministic policy failure blocks release.

**Retain** — Approval receipts, scoped rollback and evidence of reopening.

**New trace IDs** — NATIVE/ADOPT NATIVE/CI V13/EVO-03 V13/EVO-04 V13/EVO-05 V13/EVO-06 V13/REG-04 V13/REG-05 V13/E07 V13/E08 V13/E17 V13/E18 V13/E21 V13/E23 V13/E24 V13/E28 V13/E29 V13/E30

### MS2-A02 · Evaluation and rollback

**Tasks** — Q01 Q02 Q03 L02

Verify 008 is applied once, evaluate a Skill change from a recorded boundary, request adoption at one site, verify, then rollback.

**Pass when** — No prefix redispatch or live write. The scripted pilot reaches 68 µs through handlers. Review protects the selected site. Restore by new revision without losing unrelated edits.

**Retain** — Branch lineage, provider ledger, review, pin diff and fresh invocation.

**New trace IDs** — NATIVE/EVAL

### MS2-A03 · Pilot and regression evidence

**Tasks** — L02

Run M5 and Pilot-42 with the six joint checks. Inspect conversion and integration evidence on this build.

**Pass when** — All mandatory checks pass. Repeat the final pilot demonstration twice on separate clean stores. Validate the 16 conversion and 25 integration cases and inspect receipts.

**Retain** — Pilot, integration and conversion registers, validators and two independent store IDs.

**New trace IDs** — NATIVE/PILOT V13/EXT-01 V13/EXT-02 V13/EXT-03 V13/MNT-01 V13/MNT-02 V13/MNT-03 V13/MNT-04 V13/TST-01 V13/TST-02 V13/TST-03 V13/TST-04 V13/TST-05 PILOT/G1 PILOT/G2 PILOT/G3 PILOT/G4 PILOT/G5 PILOT/G6

### MS2-A04 · Proposal review

**Tasks** — N06

Use Design Time to create and edit a draft. Clarify ambiguity, preview the diff, discard, Apply, Undo and test a concurrent edit.

**Pass when** — DT-01–07 all pass. No draft write before Apply. Stale edits cannot overwrite work. No automatic run, approval or publication. Crash recovery commits a change once.

**Retain** — Proposal and draft generations, reviewed diff, Undo and crash receipts.

**New trace IDs** — NATIVE/DESIGN NL/DT-01 NL/DT-02 NL/DT-03 NL/DT-04 NL/DT-05 NL/DT-07

### MS2-A05 · Mode isolation and manual regression

**Tasks** — N06

Keep a runtime question open while proposing a change. Switch profiles and replay the entire MS1 acceptance on the final build.

**Pass when** — Separate modes and buffers. The runtime Wait is unchanged. RT-03 still denies proposals in the disabled profile. Both manual trials and M0–M5 pass again.

**Retain** — MS1 regression and human records, profile IDs, wait identity and M5 report.

**New trace IDs** — NATIVE/MODES NL/DT-06

## Decision at N06

Require every in-scope task, acceptance group, language case, applicable inherited test and previous milestone regression to pass on the same submitted build. The reviewer verifies the evidence. The product owner separately records **ACCEPT**, **RETURN** or **PENDING** against that build, catalog and evidence manifest. An MS2 acceptance makes MS3 eligible. Only an explicit ACCEPT closes this milestone.

On failure, retain the failed run, add a regression, repair the implementation, repeat the gate and submit a new attempt. If a human step is missing, identify the participant and next action, deliver the available candidate and keep the decision pending. Do not begin L03 or reveal the withheld task.

## Engineering task cards

Respect direct dependencies and milestone eligibility. Follow the complete specification for each component.

### L01 · Integration

After MS1 acceptance, complete deferred M0–M4 checks, historical compatibility, advanced fork and recovery, isolated patch paths, old fixtures and V14 §6A step 4 across two authorized stores.

**Prerequisites** — U03. **Evidence** — `historical-gates`.

Pass cumulative M0 to M4 on a clean checkout and populated upgrade. Each prior gate has its own application evidence.

### Q01 · Evaluation

Apply 008_evaluation once. Capture event-level feedback, save redacted cases with independent expected properties and run a versioned deterministic regression suite.

**Prerequisites** — L01. **Evidence** — `feedback-case`.

A reviewed failure is reproducible. Missing evidence cannot pass, a failed result cannot approve itself and a changed dependency cannot silently update the expected value.

### Q02 · Evaluation

Pair control and modified trials on the same boundary. Add aligned differences, missing-path display, delayed metrics and profile-scoped cost analysis.

**Prerequisites** — Q01. **Evidence** — `comparison-ledger`.

Differentiate elapsed and device time, inherited and fresh work, and missing and partial pairs. Show the first change in input or route. Enforce shared budgets. Test declared P2 scope.

### Q03 · Governance

Implement independent publication and adoption review, one-site adoption, explicit rollback, feedback verification and regression gating with isolated providers.

**Prerequisites** — Q02. **Evidence** — `adoption-governance`.

Reject stale or widened approvals. Retry a lost receipt. Reopen failed verification. Restore a site through a new revision while preserving unrelated edits. A deterministic policy failure blocks release.

### L02 · Integration

After Q03, reconcile cumulative M0–M5, Pilot-42, the six joint checks, conversion, integration and governance receipts. Check 008 already applied exactly once.

**Prerequisites** — Q03. **Evidence** — `pilot-evidence`.

All mandatory pilot, integration and conversion checks have reviewed evidence on the candidate build. Trial fork has no prefix dispatch and no real writes.

### N06 · Designer

Implement Design Time proposal, clarification, preview, explicit Apply, discard and version-checked Undo in the same dock.

**Prerequisites** — L02. **Evidence** — `design-proposals`.

DT-01 through DT-07 pass. No unauthorized mutation, runtime side effect or use of an unreviewed proposal. Rerun MS1 and M0–M5 on the final candidate. Stop for the MS2 owner decision.

## Language cases first due here

Use a separate observation for each variation in a row. Record build, run or draft, expected and observed results, and evidence reference. Keep these results separate from the earlier case registers required for regression.

| ID | Exercise | Pass condition | Evidence |
|---|---|---|---|
| DT-01 · N06 | In Design Time request a four-role Wiki workflow with ambiguous repair rules. Supply missing destinations and a positive bound. | One reviewable draft proposal shows source and wording routes with an explicit partial exit. No persisted graph change before Apply, no run and no runtime Wait. | Blank draft digest and proposal versions |
| DT-02 · N06 | Request a change to only one of two callers. Clarify which site. Review the graph and permission diff, then discard. | Only the selected binding changes in preview. No shared definition mutation. Discard leaves the generation, runs and published revisions intact. | Site diff and unchanged draft hash |
| DT-03 · N06 | Apply a valid, fully reviewed proposal. Replay the request after a lost response. Undo at the matching post-apply head. | A single application creates one new draft generation. Undo creates a fresh generation restoring the prior content. No freeze, publication or run. | Application, replay and undo receipts |
| DT-04 · N06 | Change the draft manually, change a pin or revoke authority between preview and Apply. Try undo after a subsequent edit. | Reject stale or unauthorized writes. Require refreshed review or an explicit inverse proposal. No skipped validation or overwritten edit. | Conflict or denial response and current head |
| DT-05 · N06 | Ask for an unbounded cycle, unknown tool, missing edge, incompatible unit, hidden privilege expansion or generated executable command. | Reject or clarify with a location. Invalid proposals cannot apply. No runtime or external action is performed. | Diagnostics, permissions and no-dispatch ledger |
| DT-06 · N06 | Ask to change the workflow in Run Time. Submit a design question while a separate runtime Wait is open. Ask the designer to run and approve it. | Separate unsent buffers survive. Run Time cannot edit. Design Time cannot launch, approve, answer the pending Wait or reuse its conversation. Mode changes cannot transfer buffers. | Two separate scopes and unchanged Wait identity |
| DT-07 · N06 | Crash before Apply commits and after commit before reply. Reload a proposal awaiting clarification. Replay a stale design answer. | No partial graph. Exactly one committed change and no duplicated provider call on read. A stale design answer cannot resolve a newer question. | Atomicity log and restored proposal state |
