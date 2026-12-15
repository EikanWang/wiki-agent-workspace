"""Work package dbg (the debugger, D01-D03): the rows it covers, merged by the integrator over trace_map.py. A row
marked `unverified` keeps its open clauses in the observation text; its refs show the clauses that do pass."""

T = "tests/backend/test_studio_debugger.py::"

STEP = T + "test_native_step_into_over_out_and_stop_at_the_workbench_boundaries"
SITE = T + "test_native_step_a_rule_at_one_call_site_leaves_the_other_untouched"
B2 = T + "test_v14_b2_break_assert_chain_pin_and_limit_two"
INSPECT = T + "test_native_inspect_cut_producer_and_watch_read_committed_authorized_data"
ROUTES = T + "test_debugger_routes_step_inspect_compare_and_return_to_draft"
TXN01 = T + "test_v13_txn_01_kill_on_both_sides_of_a_check_publication_and_resend"
TXN02 = T + "test_v13_txn_02_crash_after_seal_race_two_consumers_and_restart"
TXN04 = T + "test_v13_txn_04_paused_arm_duplicates_racing_arrivals_and_a_failed_group"
C4 = T + "test_v14_c4_restart_at_every_failure_point_duplicates_nothing"
BRK01 = T + "test_v13_brk_01_before_breakpoint_hits_once_and_retries_only_per_attempt"
BRK03 = [T + "test_v13_brk_03_into_over_a_retrying_leaf_and_out_across_the_return",
         T + "test_v13_brk_03_an_earlier_rule_interrupts_and_clears_the_step",
         T + "test_v13_brk_03_a_wait_suspends_the_step_keeps_its_deadline_across_restart"]
BRK04 = T + "test_v13_brk_04_competing_replayed_expired_and_revoked_commands"
BRK05 = T + "test_v13_brk_05_fork_scopes_sibling_and_the_run_wide_hold"
TRC08 = T + "test_v13_trc_08_arm_histories_wait_event_or_timeout_and_one_join"
TRC09 = T + "test_v13_trc_09_pinned_round_1_before_compare_stays_stable_then_follow"
TRC10 = T + "test_v13_trc_10_rounds_and_revisions_align_by_stable_id"
OBS02 = T + "test_v13_obs_02_the_changed_projection_and_first_differing_value"
UIX04 = T + "test_v13_uix_04_panes_agree_at_the_pinned_failed_event_while_an_arm_advances"
RECOVER = T + "test_native_recover_duplicate_resume_or_receipt_adds_no_work_and_a_stale_attempt_cannot_commit"

AST = ("Assertion results (P0c) are not built in this package: a check verdict is pass, fail or unknown only "
       "(check_result.verdict CHECK in migration 006, which the 001-007 ledger may not change), so warn, skipped, "
       "missing-versus-restricted evidence and promotion have no stored form. ")

ROWS = {
    "NATIVE/STEP": ("pass", [STEP, SITE, B2, ROUTES],
                    "A before break at Loop/A Round 2 of a loop calling W held with inputs (7,2) and Out disabled. "
                    "Into stopped at W's first activation A in the child at Loop[2]/A (phase step); Over a leaf stopped "
                    "at Pass with its committed result (5,2); Out stopped at the caller's Loop/B Round 2 after the one "
                    "return; Over the call at Loop/B held nothing inside its child and stopped at Loop/Zero; Into a "
                    "leaf stopped at Loop/Empty with {value: false}. Out at the root was 409 step_out_at_root and the "
                    "gate stayed held; Stop ended the run failed/cancelled and the step status reports ended at "
                    "Loop/Empty. Over HTTP: pin, history, compare-cuts (only events after the earlier cut), find "
                    "producer and return to draft (fromRevision = the run's revision). A pinned cut keeps no later "
                    "output after completion (B2). A rule at call path Loop[2]/A held once; Loop/B's call of the same "
                    "W never held and the run completed (0,1)."),
    "NATIVE/INSPECT": ("pass", [INSPECT, B2],
                       "At a cut, the producer of Round 1's is_zero (false) is computed from b_left 7 and zero 0, with "
                       "B's return as control cause; Round 2's rem 7 traces copy -> projection of Round 1 B -> its "
                       "sealed child result (status completed, 64-hex seal) -> the computed p_left, each 7. A watch "
                       "returned rem 7 and b_left 7 committed and o_left pending, dispatched nothing and appended no "
                       "event; an actor without read access got 404, as did a cursor past the head."),
    "V13/TXN-01": ("pass", [TXN01],
                   "A crash injected before and after the commit of W's A (with an after assertion and an after "
                   "break): before it nothing was published; after it the ports left and taken, the fail verdict, "
                   "the route to Pass and the after hold all exist. The resent command replayed its one receipt "
                   "(one request_receipt row); the same id with command stop gave 409 request_conflict and nothing "
                   "moved; the run then completed (0,1) with one fail verdict."),
    "V13/TXN-02": ("pass", [TXN02],
                   "A crash after the child's End commit left the child sealed and unconsumed. After restart two "
                   "processes delivered it concurrently: one consumed it (True/False), the stale caller view raised "
                   "Conflict. One WfReturn, one parent output set (left, taken), one return transition routed to B; "
                   "after recovery the run completed (0,1) with 6 dispatches, 6 children and 6 returns."),
    "V13/TXN-04": ("pass", [TXN04],
                   "Fork with W at L and R, R paused before its A: L completed and was consumed, the Join did not run. "
                   "Two redeliveries of L (one with a forged output 99) were counted as duplicates and l_left stayed "
                   "[9]. R's final arrival, crashed after its End and raced from two processes, was consumed once; "
                   "one Join after the last return, then the End directly after it, result (9,2). With R failing "
                   "permanently the run failed provider_failed, the paused L arm was blocked/fenced, its resume "
                   "dispatched nothing and no Join ran."),
    "V14/C4": ("pass", [C4],
               "Crashes before and after the commit at 7 points (the call of Loop/A, the child's End, the returns of "
               "Loop/A and Loop/B, the repeat, Loop/Empty and End) each restarted to completed (0,1) with 6 distinct "
               "children, 6 returns, no duplicate output version, Rounds [1,2,3], one end and no duplicate "
               "transition. Event pages of size one always end at the end of a checkpoint (one page per checkpoint) "
               "and a cut inside a checkpoint shows the whole checkpoint."),
    "V13/BRK-01": ("pass", [BRK01],
                   "A conditional before break (remaining == 7 && width == 2) at A under Loop[2]/A held once, attempt "
                   "1, inputs (7,2), zero dispatches of its operation, no output in the views; a non-matching rule at "
                   "the same site never held. With a transient fault: without perAttempt the retry was not held (one "
                   "gate); with perAttempt the retry was held again at attempt 2 after one dispatch. Attempts "
                   "transient then succeeded; result (0,1)."),
    "V13/BRK-03": ("pass", BRK03,
                   "Into a call held before the child's dispatch (0 dispatches); Over a leaf retrying once stopped at "
                   "its successor Pass with (5,2) after attempts transient/succeeded; Out held the parent's Loop/B "
                   "after one return. Over with a rule inside the child: the rule held first (interrupted: mode over, "
                   "by inner) and continuing never stopped at the aimed boundary (2 gates). Over an approval: the step "
                   "waited with no held gate, kept the Wait's deadline (start + 86400 s) across a restart, then held "
                   "at Record after the reply, or at Join after the timeout (not one second before the deadline)."),
    "V13/BRK-04": ("pass", [BRK04],
                   "Two concurrent continues of one gate: one completed with one dispatch, the other 409 "
                   "gate_consumed; the winning request replayed its receipt (replayed, same run and command) with no "
                   "second dispatch. A gate with a 30 s life commanded at exactly its expiry: 409 gate_expired (again "
                   "on resend), the gate fenced, the run failed/cancelled, 0 dispatches. A reviewer whose debug right "
                   "was revoked got 403 with no details; without any right, command, cut, step status, watch, run and "
                   "verdicts were 404 with no details and no run or gate id, and nothing moved."),
    "V13/BRK-05": ("pass", [BRK05],
                   "A break at Fork has scope invocation (depth 1); Into the Fork held arm check's A labelled {arm, "
                   "Fork, check}; Over in that arm left the sibling at its Wait and no Join ran. The run-wide hold is "
                   "labelled {kind: run} and reported the in-flight Approve (core.approval@1); a replay returned it, a "
                   "second hold was 409 hold_exists. The reply settled the Wait but nothing new dispatched (no Record, "
                   "no sink record); the hold allows continue only. Released: Record ran once, then one Join, result "
                   "(9,2) with one sink record."),
    "V13/TRC-08": ("pass", [TRC08],
                   "Fork with a computing arm and an approval arm: the waiting cut shows arm check [A done] and arm "
                   "review [wait Approve], no Join; a_left 9 traces to count and small only. The deadline start + "
                   "86400 survived a restart. By event: review [wait, resume approved, Record done]; by timeout: "
                   "[wait, timeout]; one Join after every arm event, result (9,2), one or zero sink records. The "
                   "waiting cut read again has the same versions and no reviewer, receipt, arrived or r_left."),
    "V13/TRC-09": ("pass", [TRC09],
                   "Pinned at the Round 1 compare (Loop/Zero) before it ran: rem, a_left, b_left but no is_zero or "
                   "branch case. After the worker advanced to Round 3 a command carrying the old head was 409 "
                   "stale_head (details.head newer) and moved nothing; the pinned cut kept identical events, versions, "
                   "positions, verdicts and commit and only newer > 0 changed. History next added exactly is_zero "
                   "false, prev returned to the pin, no dispatch. Follow gave live, newer 0, commit = head at Round 3 "
                   "(repeat)."),
    "V13/TRC-10": ("pass", [TRC10],
                   "Round 1 vs Round 2 of one run, by data id: rem 11 vs 7, is_zero false and false (same), no work "
                   "difference. Run A vs run B (type Plan revised, an extra Pass node, count 2): plan changes extra "
                   "added (0, an int) and gap unit s -> ms (not compared as a value); the label Steps -> Step count "
                   "is one field (path steps); work: Loop/Pass added, Loop/A Round 2 skipped in b, Loop/Empty Round 1 "
                   "route repeat -> exit empty; Round 1 is_zero false -> true, Round 2 rem removed (a: 7); the same "
                   "assertion left >= 1 was pass in A and fail in B; an unreadable side was 404."),
    "V13/OBS-02": ("pass", [OBS02],
                   "B adopted a revised Agent at Loop/B that also reads floor (L2) from a new input: the compare "
                   "lists the projection Loop/B in floor added and the handler change only; the first differing "
                   "value is Loop Round 3 b_left 0 vs 1; agent inputs at Loop/B#1 are (9,2) vs (9,2,floor 1). The "
                   "original run read after the adoption has the same versions and events as before and no floor."),
    "V14/B2": ("pass", [B2],
               "A before break on W's A only at Loop[2]/A held with inputs (7,2), no output of it visible, 2 "
               "dispatches so far. The chain from Round 2 rem 7: copy (control: repeat after Empty false) -> b_left "
               "projection of Round 1 (control: return) -> the sealed child result left 7 (completed, 64-hex seal; "
               "control: end) -> p_left computed from a_left, a_taken. Pinned there, continued: completed (0,1), "
               "verdict keep fail on left 5, one gate in total (B never triggered). The pin still lacks Round 2+ "
               "outputs, o_left/o_taken and verdicts. The limit-2 revision without rules: partial (3,2), Rounds "
               "{1,2} only."),
    "V13/UIX-04": ("unverified", [UIX04],
                   "Backend: pinned at the failed assertion of an arm, data, computation, control and check views of "
                   "the cut stayed identical after the other arm's approval and a late replayed reply; focus and cut "
                   "token unchanged, only newer grew; the live cut came back only when asked (focus none). Open: the "
                   "panes of the Studio UI agreeing, the new-activity indicator and the explicit Live control are "
                   "not observed in a browser test (the debugger panes are not in AgentStudio.tsx yet)."),
    "NATIVE/RECOVER": ("unverified", [RECOVER, TXN02, C4, BRK04],
                       "A stale worker view of Loop[1]/B raised Conflict after another worker finished: no "
                       "transition, dispatch or result added. Six redelivered child results were each counted once "
                       "as duplicates (audited only, no data, run stays (0,1)); a replayed approval reply answered "
                       "from its receipt, another was 409 wait_closed; one resume, one Record, one sink record. Open "
                       "Runtime §6 cases: depth nine with a denied sibling grant and an alias; a sibling head advance "
                       "during an adapter call and lease expiry; a pure-call timeout with a stale result and a wrong "
                       "unit; a changed approval subject and timeout at equality; denied repeat at the cap; stopping "
                       "another run while a worker is leased."),
    "V13/AST-01": ("unverified", [], AST + "No 3 percent rule or promotion of a rejected result was exercised."),
    "V13/AST-02": ("unverified", [], AST + "Missing and restricted evidence are not distinguished."),
    "V13/AST-03": ("unverified", [], AST + "A recurrence warning needs a warn verdict."),
    "V13/AST-04": ("unverified", [], AST + "A skipped verdict and a unit check of assertion operands before activation "
                                           "are not built (plan validation parses the expression only)."),
}
