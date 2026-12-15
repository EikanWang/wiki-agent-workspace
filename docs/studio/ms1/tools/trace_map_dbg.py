"""Work package dbg (the debugger, D01-D03): the rows it covers, merged by the integrator over trace_map.py."""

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

A = "tests/backend/test_studio_assertions.py::"
N = "tests/backend/test_studio_navigation.py::"
R = "tests/backend/test_studio_recover.py::"
E2E = "e2e:"  # tests/frontend/agentstudio_debugger.spec.ts
AST01 = A + "test_ast01_the_99_rejection_is_valid_and_a_deliberate_promotion_fails_with_exact_input_references"
AST02 = A + "test_ast02_missing_and_restricted_evidence_stay_apart_without_disclosure_or_a_green_verdict"
AST03 = A + "test_ast03_a_rejected_hypothesis_warns_on_its_first_recurrence_only_and_the_route_is_unchanged"
AST04 = [A + "test_ast04_a_skipped_optional_branch_is_recorded_and_invalid_units_are_rejected_before_activation",
         A + "test_ast04_units_of_typed_operands_and_malformed_assertions"]
NLP02 = N + "test_nlp02_outer_r6_build_r5_check_attempt_2_to_its_producer_and_back_previous_round_and_parent"
TRC03 = N + "test_trc03_the_round_2_current_76_links_to_round_1_verified_its_child_return_and_the_accepted_spill_check"
TRC04 = N + "test_trc04_the_parent_comparison_in_both_rounds_across_all_four_views_keeps_selection_and_cursor"
DBG25 = N + "test_dbg25_a_carried_value_resolves_producer_mapping_child_predicate_and_path_across_the_cutoff"
TRC11 = [N + "test_trc11_comparison_and_navigation_history_of_a_hidden_child_run_leak_nothing",
         N + "test_trc11_the_general_comparison_aligns_rounds_with_the_fork_diffs_access_rules",
         "tests/backend/test_studio_isolation.py::"
         "test_trc11_revoking_review_and_hiding_a_child_leave_no_value_outcome_name_timing_or_count"]
UIX04_UI = [E2E + "Agent Studio debugger: the panes agree at a pinned failed check while the other arm advances; a stale "
                  "reply moves nothing; Live returns only when asked",
            E2E + "Agent Studio debugger: Into / Over / Out are enabled from the server's step modes and post a step "
                  "command with its mode",
            E2E + "Agent Studio debugger: with Follow live the canvas holds its pointer at the breakpoint, then shows "
                  "the completed run, its values and outputs without a reload",
            T + "test_the_run_stream_reports_each_hold_and_release_that_moves_no_status"]
RECOVER_NEW = [R + "test_recover_depth_nine_a_denied_sibling_grant_and_an_older_ancestor_alias_are_refused_before_launch",
               R + "test_recover_a_sibling_return_during_an_adapter_call_is_revalidated_without_a_second_provider_call",
               R + "test_recover_a_result_at_lease_expiry_is_retried_and_one_answered_before_it_commits_after_a_late_"
                   "reread",
               R + "test_recover_an_error_raised_while_committing_an_answered_attempt_never_dispatches_it_again",
               R + "test_recover_a_replayed_fork_launch_and_a_recovery_racing_the_first_start_move_the_branch_once",
               R + "test_recover_a_result_in_the_wrong_unit_is_refused_without_a_retry",
               R + "test_recover_a_wait_across_restart_one_receipt_no_stale_grant_and_durable_order_picks_the_winner",
               R + "test_recover_a_repeat_requested_at_the_cap_is_shown_denied_with_explicit_exit_publications",
               R + "test_recover_a_grant_revoked_while_paused_blocks_the_read_and_the_dispatch_on_resume",
               R + "test_recover_stopping_a_run_while_its_worker_is_leased_gives_no_late_success_and_keeps_the_last_value",
               "tests/backend/test_studio_perf_recovery.py::"
               "test_a_timed_out_check_attempt_is_retried_and_its_late_result_is_discarded",
               "tests/backend/test_studio_compose.py::test_wfa14_depth_eight_runs_and_nine_is_refused_even_after_a_short_"
               "path_ran",
               "tests/backend/test_studio_control.py::test_cmp11_depth_nine_is_refused_before_launch_excess_work_blocks_"
               "and_unknown_writes_propagate"]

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
    "V13/UIX-04": ("pass", [UIX04, ROUTES] + UIX04_UI,
                   "Backend: pinned at the failed assertion of an arm, the data, computation, control and check views "
                   "of the cut stayed identical after the other arm's approval and a late replayed reply; focus and "
                   "cut token unchanged, only newer grew; the live cut came back only when asked (focus none). "
                   "Browser (Designer dock, Debugger tab): the run waited at Approve; clicking the failed check pinned "
                   "the cut at its event (every listed event at or before it, the same cursors as the server's cut, no "
                   "reviewer value); focusing value kept that cut. A pin request delayed 1.5 s and answered after a "
                   "newer click left the cut and focus unchanged. After the approval and its replay (replayed true) "
                   "the run completed and the four panes' text, the cut token and the focus were identical; only the "
                   "'N newer events' indicator appeared. Producer of value: computed. Live (explicit) showed the end "
                   "at Done and the reviewer value, no indicator, no focus. Health reports debugger.stepModes [into, "
                   "over, out]; at a root gate Into and Over are enabled, Out is disabled with step_out_at_root; "
                   "Over and Into each posted exactly {command: step, gate, mode}, Sum ran once (value 11) and the "
                   "run waited at the approval. Follow live (a + b -> Sum -> End drawn from blank, a=2 b=9, break at "
                   "Sum): held, Sum carried the pointer (held before) and its inspector showed left <- a: 2 and "
                   "right <- b: 9 committed not read, Missing inputs none, no [object Object] or iteration 0, State held "
                   "before (not pending), Control predecessor the workflow entry; after "
                   "Continue, without a reload, the replay option and banner said completed, Sum and End ran, both "
                   "output data nodes = 11, the inspector showed value -> value: 11 (State ran, predecessor the "
                   "workflow entry) and the launch line said completed; Into/Over/Out/Continue/Stop were disabled "
                   "and a hovered Stop kept the disabled border; on Sum and End the subtitle box ended left of the "
                   "state badge (End's cut with an ellipsis, whole in the node title). The run stream sent a status event for each hold (Loop/A rounds 2 and 3, status "
                   "running throughout) and completed with none held."),
    "NATIVE/RECOVER": ("pass", [RECOVER, TXN02, C4, BRK04] + RECOVER_NEW,
                       "Duplicates: a stale worker view raised Conflict with nothing added; six redelivered child "
                       "results were counted once; a replayed reply answered from its receipt. Depth nine "
                       "(published past validation) was 422 depth_exceeded after a short path to the same child ran, "
                       "an alias A r2 -> X r1 -> A r1 was 422 call_cycle, and a sibling call bound to a definition "
                       "hidden from the launching reviewer was 422 binding_denied at nodes.D.workflow naming nothing "
                       "behind it; each with 0 model calls and no run row. Two permitted sibling calls of W ran as two "
                       "invocations C (11 -> 9) and D (9 -> 7). A sibling's return delivered by a second host during "
                       "R's adapter call advanced the head; R's result was revalidated and committed once (1 attempt, "
                       "1 provider call, r_left [9]). A result at exactly the lease was discarded as a timeout "
                       "(arrivedAt = deadline): retry 1, node 2, 2 provider calls, one output version; a result "
                       "answered before the lease whose reread ended after it committed once (node 1, 1 provider "
                       "call). A TransientError, an AttemptTimeout or a defect raised while committing an answered "
                       "attempt failed the run handler_error with no retry, no output and 1 provider call, also after "
                       "driving again. A replayed launch and a recovery racing the first start moved the branch once "
                       "(one branch entry; the same rows as an undisturbed fork). A pure check that timed out "
                       "retried with the same inputs and its late "
                       "result was recorded and discarded (one accepted result). A result in ms for a µs port failed "
                       "unit_mismatch after 1 attempt with no retry and no output. A Wait survived a restart with the "
                       "same id and deadline; one reply won, its replay returned the same admission (one resume, one "
                       "Record, one sink record); the same requestId for another subject was 409 request_conflict and "
                       "recorded nothing. At deadline equality a reply committed first won (tick expired nothing), a "
                       "timeout committed first won (the reply was 409 wait_closed). A repeat at the cap of 2 showed "
                       "Empty -> repeat A, exit budget_exhausted -> End (deniedRepeat A, limit 2), End publishing "
                       "left 3, taken 2 and reason from Round 2 and no Round 3 operation or data. A read grant revoked "
                       "while paused at a break failed the resume access_denied with no invocation and no tool call. A "
                       "stop by the owner during B's adapter call failed the run cancelled; B's answer committed "
                       "nothing, driving again revived nothing, a_left 9 stayed readable and another run completed."),
    "V13/AST-01": ("pass", [AST01],
                   "Under the 3 % rule 99 against 100 was rejected (1 % gain) and the check that the rejection is "
                   "valid passed (evaluated, required); 76 was accepted. With the step's own minimum lowered to 0 % "
                   "99 was accepted and the 3 % assertion failed at Tune[1]/Engineer Build/Check, operands base 100, "
                   "sample 99, verified 99, saved 1, accepted true; each operand names the exact version it read (the "
                   "same values in the run's data), the summary's firstFailure carries those refs, the rule version "
                   "and expression."),
    "V13/AST-02": ("pass", [AST02],
                   "An author without review: evidence secret restricted and a removed citation missing, both "
                   "unknown (not pass), no confidential value in the store or the operands; the reviewer reads the "
                   "same distinction. Granted review: present and pass; revoked again: withheld (restricted, "
                   "unknown) while the reviewer still reads the recorded pass."),
    "V13/AST-03": ("pass", [AST03],
                   "A recurrence warning at Build/Check: R6 79 rejected against 80, its first recurrence failed "
                   "(severity warning, not required) referring to the first sample version, the second did not "
                   "warn; R7's new baseline 76 is a new context. The route equals the run without the rule, no gate "
                   "was opened and the summary passes with the one warning."),
    "V13/AST-04": ("pass", AST04,
                   "An optional Explain arm that never ran: its three checks are recorded skipped (stored unknown, "
                   "no operands, applicability kept); the required one without applicability keeps the verdict "
                   "unknown while the gain check passed twice. A unit mismatch (verified compared in ms) was 422 "
                   "incompatible_unit at rules[0].unit before any run, operation or check row; typed operands in µs "
                   "vs ms and a malformed operator or check are refused."),
    "V13/NLP-02": ("pass", [NLP02],
                   "Outer R6 -> Build R5 -> Check attempt 2 selected (Tune[6]/Engineer, attempts [1, 2], sample "
                   "76); producer of sample: R5 Measure (computed 76); back restored the call, Loop, Round, operation "
                   "and attempt; previous Round: R4 Check attempt 1 (sample 79); parent: outer Tune R6 Engineer; back "
                   "twice returned to R5 attempt 2; parent at the root 409 no_parent; nothing written."),
    "V13/TRC-03": ("pass", [TRC03],
                   "Round 2 base 76 is a copy of Round 1's e_verified 76, the caller's projection (Tune/Engineer "
                   "verified -> e_verified) of child R1's return, from its End result, from the accepted spill "
                   "check at Tune[1]/Engineer R2 Check (verified 76, saved 24, accepted true), each output "
                   "inspectable; back restores root, Tune R2 and the version."),
    "V13/TRC-04": ("pass", [TRC04],
                   "The Target comparison R1: 76 vs 70, false; at the pinned cursor R2 is only entered (repeat, no "
                   "69); live R2: 69 vs 70, true; Met R1 false -> repeat Engineer, R2 true -> exit target_met, one "
                   "repeat. Data, computation, control and combined views keep the selection and the pinned cut."),
    "V13/DBG-25": ("pass", [DBG25],
                   "A fork after R6 with goal 68: R7 base 76 is imported at the cutoff from the source run, then "
                   "copy (predicate Target R6 76 vs 70 false, path Met false -> repeat Engineer), the R6 projection "
                   "(mapping Tune/Engineer verified -> e_verified, child Tune[6]/Engineer), result, copy and the "
                   "computed Check R5. The general run comparison aligns the same Rounds as the fork view (first "
                   "change R7 Target right 70 vs 68); navigation crosses into the source run and back."),
    "V13/TRC-11": ("pass", TRC11,
                   "Author and reviewer read the run comparison (whole and the invocation C), cut, history, producer "
                   "and navigation with the restricted value while review is granted; after revoking review none of "
                   "them carries it and the Decision outcome is {restricted: reviewer}. With the child hidden from "
                   "the reviewer: the invocation comparison is 404, no invocation id, name, revision, node, rationale "
                   "or value in any read, only root events, the producer stops at the projection with no child, "
                   "navigating to a child event is 404; inspection dispatched nothing (with the isolation test's run, "
                   "events, data, tree, usage and export reads). The comparison's Round alignment is the fork "
                   "diff's: with review the first change is Peek R6 left (the restricted note vs the forged "
                   "override); with read only, the same Rounds and nodes, no value, no change and no first change, "
                   "nothing written; without read 403/404."),
}
