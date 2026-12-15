"""Evidence map of work package "perf" (the performance pack P01-P03 and the H01 / V13 nested Round diagnostics):
for each row, the status, the tests that show it and what was observed. A row is `pass` only when the cited tests
assert every clause on real execution; otherwise it stays `unverified` / `blocked` with the precise missing part."""

P = "tests/backend/test_studio_perf.py::"
K = "tests/backend/test_studio_perf_rounds.py::"
F = "tests/backend/test_studio_flows.py::"

SEVEN = K + "test_seven_rounds_130_to_69_with_a_retried_check_and_a_retained_failed_assertion"
SEAL = K + "test_the_r6_child_seals_before_the_parent_consumes_once_and_r7_starts_from_the_consumed_76"
SCRUB = K + "test_scrubbing_rounds_one_to_five_twice_reads_stable_values_without_calls_or_writes"
D02 = K + "test_fork_before_r6_with_sample_68_carries_80_accepts_15_percent_and_ends_at_r6"
D03 = K + "test_fork_before_r6_unchanged_reexecutes_r6_and_r7_with_fresh_operations_and_separate_usage"
D04 = K + "test_fork_after_r6_with_goal_68_runs_only_r7_and_requests_a_repeat_forced_to_budget_exhausted"
D05 = K + "test_fork_before_r1_has_an_empty_prefix_and_reruns_all_seven_rounds"
D06 = K + "test_after_the_terminal_round_there_is_no_continuation_only_its_start_and_nothing_is_queued"
D07 = K + "test_an_inner_selection_offers_the_enclosing_outer_entry_and_two_confirmations_make_one_branch"
D08 = K + "test_one_local_round_rejects_79_against_80_and_publishes_round_exhausted_without_a_parent_comparison"
D09 = K + "test_a_goal_of_85_from_r6_leaves_earlier_comparisons_and_the_first_new_one_uses_85"
D14 = K + "test_a_lost_confirmation_replays_the_same_branch_even_after_expiry_and_a_changed_body_conflicts"
D16 = K + "test_a_corrupted_boundary_version_blocks_the_fork_without_replay_and_history_stays_readable"
D18 = K + "test_revoking_run_access_after_preview_denies_the_launch_and_revoked_read_denies_comparison"
D19 = K + "test_an_invalid_override_is_refused_before_anything_is_written"
D29 = K + "test_a_pinned_history_cursor_stays_fixed_while_the_held_parent_advances_until_followed"
D30 = K + "test_comparing_runs_of_different_lengths_names_missing_rounds_the_first_changed_operand_and_both_exits"
DAT = K + "test_a_simulated_copy_has_its_own_identity_and_the_original_observation_and_verdict_stay_with_the_parent"
KRUN = K + "test_k_runs_two_outer_rounds_three_local_rounds_and_three_candidate_calls_to_69"
K99 = K + "test_k_a_rejected_99_commits_100_and_0_the_next_local_round_checks_against_100_and_the_parent_never_reads_99"
KRST = K + "test_k_both_local_round_one_entries_stay_individually_addressable_after_a_restart"
K98 = K + "test_k_two_rejected_local_rounds_return_partial_100_0_and_the_parent_exits_round_exhausted"
KGOAL = K + "test_k_goal_76_stops_after_one_round_and_goal_68_exhausts_the_outer_loop_at_69"
KMAP = K + "test_k_a_missing_feedback_mapping_fails_validation"

ROWS = {
    # ------------------------------------------------------------------ native rows
    "NATIVE/FORK": ("unverified", [D02, D03, D04, DAT, D07], (
        "observed on the seven-Round fixture: before R6 unchanged records no work in R1-5 and produces 76 then 69 with "
        "fresh operations; a simulated R6.5 sample 68 ends at R6 (target_met 68, no R7); after R6 with goal 68 only R7 "
        "runs and ends partial 69 budget_exhausted; one branch per launch request; the parent's events, data and "
        "verdicts are unchanged; a simulated copy has its own observation and version identities. Not covered: the "
        "U01 case of a business Loop beneath a flat Run Time caller after a clarification (boundaries are recorded only "
        "for the root's own Loop, so no restored caller frame or sealed-binding reuse exists).")),
    "NATIVE/LEDGER": ("pass", [SCRUB, D03], (
        "observed: scrubbing Rounds 1-5 twice leaves events, data, verdicts and every table count unchanged with zero "
        "dispatch records; an unchanged before-R6 fork records only R6 and R7 as its own operations; the lineage keeps "
        "the inherited prefix (Rounds 1-5, the boundary's charged activations, operations, attempts) apart from the "
        "fresh work, and inherited + fresh activations equal the parent's total.")),
    "NATIVE/MEASURE": ("pass", [P + "test_p01_the_measurement_gate_scores_exact_cutoffs_phases_and_identities"], (
        "observed: exact Fraction scores at the cutoffs, phases and measurement identities from project observations; "
        "no repository, device, PR or provider action.")),
    "NATIVE/RANK": ("pass", [P + "test_p02_100_76_69_two_pairs_two_promotions_31_percent_each_merge_advances_once",
                             P + "test_the_s4p_graph_validates_from_an_empty_project"], (
        "observed: 100 -> 76 -> 69 us with m1 profiled afresh (read-m1-baseline), two linked pairs, two merge receipts, "
        "-31 % and target_met; a duplicate merge delivery and a restart at Review advance nothing twice.")),
    "NATIVE/GUARD": ("pass", [
        P + "test_p03_a_99_candidate_is_rejected_b0_kept_and_the_retained_sync_is_reserved_next",
        P + "test_p03_guard_204_passes_exactly_205_rejects_and_a_merged_205_blocks_promotion",
        P + "test_perf06_a_second_replacement_during_revalidation_reconciles_then_validates_h1c_in_iteration_3",
        P + "test_a_merge_without_review_of_the_merged_head_cannot_promote",
        P + "test_an_empty_inventory_ends_partial_no_candidate"], (
        "observed: 99 rejected with b0 kept and sync reserved next; a guard of 205 rejects without promotion; a changed "
        "head is validated again; a merge without review of the merged head cannot promote; an empty inventory ends "
        "partial / no_candidate.")),
    # ------------------------------------------------------------------ nested Loops
    "V13/NLP-01": ("pass", [KRUN, F + "test_c04_nested_local_loops_start_at_round_one",
                            F + "test_c01_two_callers_share_one_definition_with_distinct_invocations"], (
        "observed: one child revision called from two sites and again in a new outer Round gets distinct invocations "
        "whose local Loops all start at Round 1; the straight-line candidate child records only Round 0 (no synthetic "
        "Round).")),
    "V13/NLP-02": ("unverified", [SEVEN], (
        "observed: the R6.5 Check operation, its two attempts and its input versions are recorded and readable. Not "
        "covered: the navigation commands (producer and back, Previous Round selecting local R4, the parent command "
        "returning to outer R6) are debugger UI features of the dbg package.")),
    "V13/NLP-03": ("unverified", [SEVEN], (
        "observed: the first R6.5 Check attempt fails transiently, attempt 2 of the same operation accepts 76; one "
        "operation, one output set (verified 76, saved 4) and one charge, no extra Round. Not covered: delivering the "
        "first attempt's result late (a synchronous task attempt that failed has no result to deliver), and the fault "
        "is a transient failure rather than an elapsed timeout.")),
    "V13/NLP-04": ("pass", [SEAL], (
        "observed: the R6 child seals (end) after the parent's call and before its return with no parent step in "
        "between (the parent still waits); the return writes e_verified and e_saved once each; the R7 slot version is "
        "a fresh 76 whose producer points back to the R6 e_verified version.")),
    "V13/NLP-05": ("pass", [KMAP, KGOAL, KRUN], (
        "observed: removing the slot's feedback mapping fails validation and freezing; goal 68 requests a repeat at "
        "the two-Round limit and exits budget_exhausted with no Round 3 entry; goal 70 reaches the goal at the limit "
        "and exits target_met.")),
    "V13/TXN-03": ("unverified", [], (
        "not exercised: no crash injection between closing R6 and inserting R7, or between commit and acknowledgement, "
        "on the nested fixture.")),
    "V13/BRK-02": ("unverified", [SEVEN], (
        "observed: the 5 % acceptance at R6.5 and the failed required `verified <= 70` assertion are separate; the run "
        "completes at 69 and retains the failure. Not covered: the output visible while a successor is held, a "
        "missing-evidence (unknown) verdict that cannot pass and a warning that cannot block.")),
    "V13/BRK-06": ("pass", [D07, SCRUB], (
        "observed: selecting local Round 2 of the R6 invocation returns no token and offers the outer R6 entry with "
        "the work it repeats; the explicit preview confirmed twice under one request id yields one branch (another "
        "request id conflicts preview_consumed); the branch reruns R6 from local Round 1 and R7, zero dispatches, the "
        "parent unchanged; historical reads make zero calls.")),
    "V13/USG-07": ("pass", [D03], (
        "observed: an unchanged before-R6 fork's own usage counts only R6 and R7 (fresh activations = its own charges); "
        "the inherited activations of Rounds 1-5 are shown separately in the lineage. The fixture dispatches no "
        "provider, so the usage is activations and attempts.")),
    # ------------------------------------------------------------------ debugger (H01)
    "V13/DBG-01": ("pass", [SCRUB], "observed: stable Round views, zero dispatch records, no row added or changed."),
    "V13/DBG-02": ("pass", [D02], (
        "observed: prefix 1-5 inherited, base 80 carried, 68 accepted at 15 %, completed target_met at R6, no R7, the "
        "parent still ends at 69 and its records are unchanged.")),
    "V13/DBG-03": ("pass", [D03], (
        "observed: every reached operation of R6 and R7 has an id the parent does not have; 76 and 69 again.")),
    "V13/DBG-04": ("pass", [D04], (
        "observed: Rounds 1-6 inherited, only R7 executes; 69, a requested repeat and the forced exit "
        "budget_exhausted ('iteration 8 of at most 7'), partial, no R8; compared with the parent's target_met at 69.")),
    "V13/DBG-05": ("pass", [D05], "observed: empty prefix, base 130, all seven Rounds execute, 69."),
    "V13/DBG-06": ("pass", [D06], (
        "observed: after the terminal R7 the preview returns terminal_round with an offer of R7's start and no token; "
        "no row is written (no preview, no run, no job).")),
    "V13/DBG-07": ("pass", [D07], (
        "observed: an inner selection previews the enclosing outer R6 entry; the confirmed branch reruns the R6 child "
        "from local Round 1 to 5.")),
    "V13/DBG-08": ("pass", [D08], (
        "observed in a separate one-local-Round fixture: a simulated 79 at R6 is rejected against 80 (5/4 % gain), "
        "the child returns partial budget_exhausted, the parent exits round_exhausted with 80 and no Target step.")),
    "V13/DBG-09": ("pass", [D09], (
        "observed: goal 85 from R6: the parent's seven comparisons keep 70, the branch's first comparison (R6) reads "
        "85 and ends target_met 76; the preview offers the whole-run option from Round 1.")),
    "V13/DBG-10": ("blocked", [D19], (
        "a fork cannot change a Skill at one call site: the preview refuses `skill` as unsupported_override. Per-site "
        "Skill revision overrides belong to the dbg package.")),
    "V13/DBG-11": ("unverified", [D03], (
        "observed: every reached operation of the suffix executes anew (no suffix reuse exists). Not covered: the "
        "fixture has no independent sibling with identical inputs, and no cache-read audit was taken.")),
    "V13/DBG-14": ("pass", [D14, D07], (
        "observed: a retried confirmation with the same request id and body returns the same branch and writes no row, "
        "also after the token expired; a changed body under that id conflicts (409) with no row written; one branch "
        "run with one start.")),
    "V13/DBG-15": ("unverified", [], (
        "not covered: the boundary row is written by runs._boundary in its own transaction after the engine commits "
        "the Round entry, not inside the entry transaction; a crash between the two leaves no boundary for that "
        "Round (no partial snapshot) but recovery does not create it.")),
    "V13/DBG-16": ("pass", [D16], (
        "observed: a corrupted version of the R6 boundary blocks both a new preview and the launch of an existing one "
        "with missing_snapshot, writes nothing and runs nothing; R2 stays readable and forkable.")),
    "V13/DBG-17": ("unverified", [], (
        "not covered: boundaries are recorded only at the root Loop's entry node, and no blocker is computed for an "
        "unresolved write, Wait or Join; the fixture has none.")),
    "V13/DBG-18": ("unverified", [D18], (
        "observed: after revoking `run` the launch of an earlier preview is denied (403) with no row written; after "
        "revoking `read` the fork diff and lineage are refused outright. Not covered: suppression of restricted derived "
        "values in a partly visible comparison and in exports.")),
    "V13/DBG-19": ("pass", [D19], (
        "observed: a wrong slot type, an unknown slot, a wrong input type, an unknown input, a budget override, a "
        "Skill override and a malformed observation row are each refused before scheduling, with no row written.")),
    "V13/DBG-25": ("unverified", [D02, SEAL], (
        "observed: imported versions record their origin (owner run, version, cut, digest) and a slot version names "
        "its producer. Not covered: a navigation that resolves producer, mapping, child, predicate and selected path "
        "across the cutoff.")),
    "V13/DBG-26": ("blocked", [], (
        "no external dependency versions are recorded for a fork; an unknown dependency cannot be shown. Belongs to "
        "the dbg package.")),
    "V13/DBG-29": ("pass", [D29], (
        "observed: while the parent is held at R4, an event page and the R1-3 Round views are taken; after it "
        "advances to completion the same page and views are identical, and only an explicit follow (after the cursor) "
        "shows R4-R7.")),
    "V13/DBG-30": ("pass", [D30, D04], (
        "observed with the fork-vs-source diff (forks.diff): a 7- vs 6-Round diff names R7 missing in the fork, the "
        "first changed operand (R6 Target left 76 / 68) and both exits; with equal latencies (69) it names the fork's "
        "requested repeat and forced budget_exhausted against the source's target_met. Comparing arbitrary runs "
        "belongs to the dbg package.")),
    "V13/DAT-05": ("unverified", [DAT], (
        "observed: the simulated R6.5 reading has its own observation id and digest and is labelled simulated; every "
        "data version of the branch is new; the project's observation rows and the parent's failed verdict stay with "
        "the original, the branch has no verdict. Not covered: the fixture has no approved claims and no live gate "
        "evidence, so their association with the original is not shown.")),
    "V13/OBS-01": ("pass", [KRUN], (
        "observed: two outer Rounds, three local Rounds, two parent comparisons (76/70 false, 69/70 true) and the exact "
        "99, 76 and 69 us observations.")),
    "V13/OBS-03": ("blocked", [], (
        "no reduced run export exists in this candidate; the 'no repeated PR or publication' clause is covered by the "
        "merge receipts of P02 but the export clause is not.")),
    # ------------------------------------------------------------------ inspection
    "V13/TRC-01": ("pass", [KRUN, KRST], (
        "observed: two outer Rounds, local Rounds 1-2 under R1 and 1 under R2, three distinct candidate invocations; "
        "both local Round 1 views are distinct and identical after a restart.")),
    "V13/TRC-02": ("pass", [K99], (
        "observed: 99 rejected at 1 % against the 3 % minimum, committed local pair 100 and 0, the next local Check "
        "reads base 100, and no root version holds 99.")),
    "V13/TRC-03": ("unverified", [KRUN], (
        "observed: the R2 slot version's producer is R1's e_verified version (from the child return, source call); 76 "
        "and 24 are inspectable. Not covered: the link to the accepted check and 'Back restores the original scope' "
        "(UI navigation).")),
    "V13/TRC-04": ("unverified", [KRUN], (
        "observed: operands 76 / 70 give false and 69 / 70 true, one repeat then target_met. Not covered: the "
        "selection and timeline cursor across focus changes (UI).")),
    "V13/TRC-05": ("pass", [KGOAL], (
        "observed: goal 68 ends partial budget_exhausted at 69 after both child Rounds completed, no third Round; as a "
        "fork of the goal-70 run before Round 1, the fork diff names the goal (R1 Target right 70 / 68), the R2 route "
        "(true / false), the requested repeat and the forced exit. A comparison of two independent launches is the "
        "dbg package's run comparison.")),
    "V13/TRC-06": ("pass", [K98], (
        "observed: 99 and 98 rejected, the second local repeat denied (iteration 3 of at most 2), the child returns "
        "partial 100 / 0, the parent exits round_exhausted with no Target or Met step, no `met` value and no R2.")),
    "V13/TRC-07": ("unverified", [], (
        "not covered on the nested fixture: two transient failures before a successful candidate, a restart after the "
        "child seal and a duplicate child return.")),
    # ------------------------------------------------------------------ performance pack
    "V13/PERF-01": ("pass", [P + "test_perf01_a_replaced_head_is_revalidated_approved_and_promoted_with_the_original_deadline"],
                    "observed: wait -> validate -> wait -> promote, one pair, one slot, two iterations, one promotion, "
                    "the original deadline (deadlineBy)."),
    "V13/PERF-02": ("pass", [P + "test_p03_guard_204_passes_exactly_205_rejects_and_a_merged_205_blocks_promotion"],
                    "observed: 204 passes exactly at both limits, 205 rejects, a merged 205 blocks promotion."),
    "V13/PERF-03": ("pass", [P + "test_p03_start_at_70_completes_with_zero_experiments_one_slot_and_a_rejection_end_partial"],
                    "observed: start at 70 completes with zero experiments; the second exits partial on budget with "
                    "the baseline unchanged."),
    "V13/PERF-04": ("pass", [P + "test_p03_100_to_76_passes_and_continues_71_to_70_rejects_and_keeps_71"],
                    "observed: 100 -> 76 passes and continues after merge; 71 -> 70 rejects, keeps 71, no pair."),
    "V13/PERF-05": ("pass", [P + "test_perf05_a_merge_during_revalidation_before_its_check_blocks_unvalidated_merge"],
                    "observed: reconciled before advancing, blocked unvalidated_merge, b0 retained, zero promotions."),
    "V13/PERF-06": ("pass", [P + "test_perf06_a_second_replacement_during_revalidation_reconciles_then_validates_h1c_in_iteration_3"],
                    "observed: reconcile then head_changed, h1c validated in iteration 3, one pair, one reservation, "
                    "the initial deadline."),
    "V13/PERF-08": ("pass", [P + "test_perf08_a_rejected_replacement_repeats_at_profiling_and_a_moved_branch_blocks_base_changed"],
                    "observed: head_changed repeats at validation (2), rejected repeats at profiling (3), blocked "
                    "base_changed with one slot, no promotion, b0 kept."),
    "V13/PERF-09": ("pass", [P + "test_p03_a_99_candidate_is_rejected_b0_kept_and_the_retained_sync_is_reserved_next"],
                    "observed: retained sync selected, exactly two slots across both Rounds, a replayed selection "
                    "keeps two."),
    "V13/PERF-10": ("pass", [P + "test_p03_an_alias_is_skipped_both_times_and_two_rejections_end_partial_no_candidate"],
                    "observed: the alias skipped both times, two measured rejections, partial / no_candidate with two "
                    "reservations and the reasons."),
    "V13/PERF-11": ("pass", [P + "test_perf11_a_retargeted_pr_matches_the_same_wait_and_blocks"],
                    "observed: the same wait matches; open blocks base_changed, merged blocks unvalidated_merge; no "
                    "timeout, no promotion."),
    "V13/PERF-13": ("pass", [P + "test_perf13_replayed_candidate_samples_as_the_merge_measurement_block_promotion"],
                    "observed: blocked post_merge_verification_failed, the prior baseline kept."),
    # ------------------------------------------------------------------ canvas / composition
    "V13/CAN-10": ("unverified", [], (
        "not covered: replaying a delayed first-Round value after entering Round 2 and a crash after the feedback "
        "commit.")),
    "V13/CMP-02": ("unverified", [KRUN], (
        "observed on a three-level fixture: parent -> Round Agent (local Loop) -> straight-line candidate; input "
        "versions across both boundaries, six invocations, 69 us target_met, the second outer call starts at local "
        "Round 1. Deviation: K3's two leaf Agents (analyst / engineer with scripted model responses) are replaced by "
        "one trusted sample task, so 'exact nesting' of K is not shown.")),
    "V13/CMP-03": ("pass", [K98], (
        "observed: second observation 98: two rejected local Rounds, partial 100 us / 0, parent round_exhausted with no "
        "comparison and no second outer call.")),
    "V13/CMP-04": ("pass", [KGOAL], (
        "observed: goal 76 stops after one parent Round (76); goal 68 exhausts the outer Loop at 69 while both child "
        "Rounds completed.")),
}
