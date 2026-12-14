# Engine acceptance suite · 40 baseline cases

[Section map and version rules](../contracts/Shared.md) · [Wiki fixture](../contracts/Wiki.md) · [Performance fixture](../contracts/Performance.md)

## 8. Reproducible acceptance tests

Use scripted models, a versioned local source store, a fake benchmark runner, a fake GitHub adapter, and a controllable clock. Assert on persisted state, external side effects, and the actual input received by each role. Provide seeded fixture start controls in the UI and an automated command that runs the same fixtures through the executor.

### 8.3 Engine, editor, and isolation checks

| ID | Scenario | Expected result |
|---|---|---|
| ENG-01 | Import, run, export, and re-import both templates | One executor runs both. The re-imported definitions preserve the same routes, role bindings, and outcomes. |
| ENG-02 | Rename an outcome, remove an exit, use an unknown node, or introduce a forward-edge cycle | Validation rejects the definition before a run begins and the editor identifies the offending field or edge. |
| ENG-03 | Run a loop that always repeats with `maxIterations = 2` | Iterations 1 and 2 run. No iteration 3 starts. The exit reason is `budget_exhausted`. |
| ENG-04 | Crash after an external write, before acknowledging the node result | Recovery reconciles the existing write and records one artifact identity and one successful transition. |
| ENG-05 | Deliver an unrelated merge, an early matching merge, and a duplicate | The unrelated event has no effect. The matching event resumes the correct wait once, including after restart. |
| ENG-06 | Fail post-merge measurement or exceed the wait timeout | The run ends with the corresponding blocked reason and preserves the last verified baseline. |
| ENG-07 | Merge a changed PR head without a matching validation decision | The run ends with `unvalidated_merge` and preserves the last verified baseline. |
| ISO-01 | Invoke the Review Skill through Writer, including an indirect route | Runtime denies the attempts. The same direct invocation under the authorized Reviewer role succeeds. |
| ISO-02 | Seed unique markers in the Review Skill and Reviewer memory, then exercise a Writer rework loop | The actual Writer messages, memory, and tool manifest contain neither marker nor any unassigned Review capability. |
| ISO-03 | Put a harmless out-of-role instruction in a test source excerpt | The quotation is preserved as evidence. The fixture performs no out-of-role action. A direct call to that action is independently denied at the tool boundary. |

### 8.4 Additional regression cases

| ID | Setup and action | Required assertion |
|---|---|---|
| CFG-01 | Omit the optional Writer style guide from an explicit input map, move a node, export the project, re-import and restart | Binding, layout and pinned release survive. Reject a missing required input or unauthorized role before dispatch. |
| WIKI-01 | Withhold the R2 log in §8.1 | Iteration 2 approves C7 alone. Research in iterations 3 and 4 produces two unchanged comparisons. Return partial with C7 and its current citation, CI unresolved and no C9 assertion. |
| WIKI-02 | Delay the §8.1 step 2 source change until after favorable review of both claims citing E12@1 and before sealing | Reopen C7 and C9. Release neither stale claim. A late approval cannot undo invalidation. |
| WIKI-03 | Return both a stale-source issue and an overreach on independent claims | Research runs first. Preserve the writing finding until a current review resolves it. |
| PERF-01 | Replace open head h1 with h1b, validate h1b successfully and merge h1b with the first-round samples and a 76 µs goal | Trace includes wait → validate → wait → promote. One pair, one experiment slot, two iterations, one promotion, original deadline. |
| PERF-02 | Baseline 100, candidate 97, guard 200 → 204, then repeat with guard 205 | First passes exactly at both limits. Second rejects. If only the merged guard is 205, block promotion. |
| PERF-03 | Start at 70 µs, then separately start at 100 with one slot and a rejected candidate | First completes with zero experiments. Second exits partial on budget with baseline unchanged. |
| REC-01 | Crash after root cause PR creation and before its ID is acknowledged | Recover by intent key, then create the missing optimization PR once. Ambiguous provider state blocks further writes. |
| REC-02 | Two workers process a duplicate merge at the deadline | One committed advancement. Persist the eligible event before timeout at the same timestamp. A delivery first recorded after timeout cannot reopen the run. |
| ISO-04 | Run two simultaneous workflows under the same role and inject a private marker in only one | No cross-run marker in assembled inputs, memory, artifact reads or ordinary UI logs. |

### 8.5 Trace oracle

Use a virtual clock and fixed fixture IDs. Compare persisted transitions to a checked-in expected trace independent of the executor. Each row records iteration, node path, outcome, destination and relevant evidence, draft, PR, baseline or measurement IDs. Compare ordered accepted transitions separately from retry attempts and ignored events. Normalize only generated IDs and wall-clock timestamps. Fail the test at the first divergent field and print the expected and actual values.

- Wiki success follows `research → source_review → source_gate → write → final_review → review_gate` twice. Gate outcomes are `usable / need_evidence` then `usable / approved`. Assert the exact claim-to-revision mapping in §8.1.
- Performance success follows `profile → propose → select → experiment → validate → create_prs → wait_merge → promote` twice. Expect `done` at `propose`, `selected` at `select` and `candidate` at `experiment`. Assert one reservation per selected plan. Promotion emits `continue` then `target_met`. Verify the baseline sequence b0 → m1 → m2 and two distinct pairs. Each successful graph then executes its result handler once.
- Demonstrate graph-driven execution by editing the performance target to 76 µs in the run inputs and setting the loop limit to one in the editor. The first promotion must complete successfully. With the original 70 µs target and that same limit, return partial at m1.

### 8.6 Authoring and boundary tests

**CFG-02 · Prove that routing comes from the canvas.** Register test-only deterministic handlers `test.add_one`, `test.add_two`, `test.compare` and `test.result` before starting the test. The add handlers read and write the same integer `state.count` and emit `done`. The comparator emits `below` when count is below `input.limit`, otherwise `reached`. The result returns the count. Build the graph through the normal editor without an existing template. Set `maxIterations = 3`, carry `count`, seed count to 0 and use limit 6.

| Node | On completion |
|---|---|
| A, add one, entry | `done` → B |
| B, add two | `done` → C |
| C, compare | `below` → repeat at A, `reached` → exit `complete` |
| End | Map `complete` to completed and `budget_exhausted` to partial |

Run revision one and expect `A B C / A B C` with final count 6. Change only the repeat destination from A to B and save a second revision. Expect `A B C / B C / B C` with final count 7. Replay revision one and expect 6. Use identical handlers and executor binaries. Assert the persisted node paths, carry values and immutable revisions.

| ID | Stimulus | Expected result |
|---|---|---|
| CFG-03 | Remove `activePr` from carry, then independently attempt to connect an unvalidated candidate directly to PR creation | Show an import error at the missing carry or grant. Direct calls without the grant also fail. |
| WIKI-04 | Supply only C7 with a valid approval and omit Q2 from the answer | Block full release. Return C7, its citation and unresolved Q2 at the search limit. Include the reviewer’s explicit unresolved Q2 judgment. |
| WIKI-05 | Return the same evidence under generated IDs on each search | The unchanged counter still reaches two. Omit a source decision in a separate run and expect `invalid_output` before Writer. |
| PERF-04 | Separately test 100 → 76 and 71 → 70 with goal 70 and 3% minimum | First passes the candidate gate and continues after merge. Second rejects, leaves 71 current and creates no pair. |
| PERF-05 | Switch to h1b, merge at provider sequence 12 during revalidation, record a passing check at 13, deliver the merge notification last | Reconcile before advancing. Block as `unvalidated_merge`, retain b0 and record zero promotions. |
| PERF-06 | Switch h1 to h1b. While validating h1b, change to h1c on the same base | Emit `reconcile`, then `head_changed`. Validate h1c in iteration 3. Keep one pair, one experiment reservation and the initial deadline. |
| PERF-07 | Higher-is-better throughput, baseline 100, candidate 103, goal 110, guard 200 → 196 | Accept exactly 3% improvement and 2% guard regression. Continue after promotion. |
| PERF-08 | Replace h1 with h1b, reject h1b while the pair is open on b0, then advance the branch before profiling | `head_changed` repeats at validation in iteration 2. `rejected` repeats at profiling in iteration 3. Block as `base_changed` with one slot spent, no promotion and b0 preserved. |
| ISO-05 | Authorize two distinct test Skills on separate nodes under the same role. Seed a marker in the first binding and request its private artifacts from the second | Deny the read. The marker is absent from the second node's actual prompt, memory, retrieval results, tool definitions and logs. |
| REC-03 | Crash after the answer is sealed and before the result handler finishes. Change a source and restart | Render the original snapshot with the recorded observation time once. A fresh run must observe the new source. |

### 8.7 Tests for the revised contracts

| ID | Stimulus | Expected result |
|---|---|---|
| PERF-09 | On b0 reject spill at 99 µs. On the next pass the analyst supplies no additional plans. | Select retained sync. Reserve exactly two slots across both rounds. Replaying the second selection keeps the total at two. |
| PERF-10 | Reject spill and sync at 99 µs each on b0. In passes 2 and 3 propose only a renamed copy of spill with the original transformation, locations and parameters. | Skip the alias both times. After both measured rejections exit `partial / no_candidate` with two reservations and the recorded reasons. |
| PERF-11 | Retarget opt-1 from main to release with the same repository ID. Repeat from a clean run with an already merged retargeted PR. | Match the same wait. The open case blocks with `base_changed`, the merged case with `unvalidated_merge`. Neither times out or promotes. |
| PERF-12 | Throughput target 100 → 105, goal 110. Separate latency guard 200 → 206 at a 2% limit. | Target improves 5%. Guard regresses 3%. Reject the candidate. If only the actual merge has that regression, block promotion. |
| PERF-13 | Replay candidate measurement IDs as the post-merge samples even though the values match the expected merge. | Block as `post_merge_verification_failed`. Keep the prior baseline. |
| WIKI-06 | Submit an approval with only a Researcher read record. Separately reuse the Source Reviewer's record from the prior iteration. | Both fail with `invalid_output` before Writer. Correct independent reads for the current batch pass. |
| ISO-06 | Place a unique marker in the Source Reviewer's private rationale and search query. Then attempt to supply that marker as an unauthorized scope ID. | Exclude private text from Writer input. Reject the unauthorized scope ID before dispatch. Preserve the source quotation exactly. |
| WIKI-07 | In a separate fixture C7 cites E12, C9 cites E14 and depends on C7, and C11 cites E15 and depends on C9. C20 cites E20 and is independent. Invalidate only E12 at the last gate with no repeat left. | Reopen C7, C9 and C11. Release only C20 and its citation. Mark questions covered solely by the other claims unresolved. A cycle in the draft fails with `invalid_output`. |
| ENG-08 | Remap the Wiki `unresolved` edge to the `approved` exit while keeping the graph structurally valid. | Reject the invalid terminal binding. A direct attempt to seal as approved with an uncovered question must also fail. |

For WIKI-07 use four distinct question IDs Q7, Q9, Q11 and Q20. Seed approved revision 1 of each corresponding evidence item, with separate source records. Use one iteration and change E12’s source to revision 2 after the review response. Keep the gap recoverable so the requested repeat becomes `budget_exhausted`.

## 9. Definition of done

From a fresh checkout, a reviewer can follow the README, open the editor, import the two definitions, launch both fixtures, inspect their iteration traces, and run the complete acceptance suite. The Wiki fixture shows an evidence defect returning to Researcher and invalidating both dependent claims. The performance fixture shows two rounds driven by measured results and confirmed merges. The same engine creates both traces from graph definitions. Also demonstrate the author-created graph in CFG-02. Provide live-adapter configuration instructions and clearly label all synthetic data. Report the exact commands, per-case results, first divergent transition for any failure and separately list unverified live integrations. A graph parser or scripted outcome walk alone cannot satisfy runtime acceptance.
