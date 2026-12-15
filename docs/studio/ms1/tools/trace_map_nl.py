"""Trace rows closed by work package nl (natural-language intake, tasks N01-N05), merged over trace_map.py.

Every test below runs a hand-built graph from an empty project on the reused engine with the deterministic
`provider.intake-local@1` interpreter. Rows left out stay as trace_map.py has them: NL/RT-01, NL/RT-03, NL/RT-13
and NL/RT-14 keep a browser clause (the Interaction Panel is built but not mounted), NATIVE/LANG, NL/RT-18 and
NL/RT-19 need the performance pack."""

I = "tests/backend/test_studio_intake.py::"
E2E_RUN = "e2e:Agent Studio: a workflow drawn from a blank project is frozen, run and stepped in a debug run"

ROWS = {
    "NATIVE/INPUT": ("pass", [E2E_RUN, I + "test_rt01_each_send_is_one_run_with_the_exact_text_and_a_linked_result",
                              I + "test_rt03_design_time_and_cross_project_sends_change_nothing",
                              I + "test_rt04_a_lost_response_is_replayed_and_changed_reuse_conflicts",
                              I + "test_the_interaction_routes_send_ask_answer_and_read_the_transcript"],
                     "Every message names target=runtime (missing target 400, design 422 design_time_unavailable with "
                     "revision/definition/draft counts unchanged); a lost-response retry with the same requestId "
                     "returns the same run and input version (replayed); the exact text (CJK, newline, Unicode "
                     "punctuation, emoji) is the frozen UserMessage version; the transcript result names the End "
                     "operation and cursor; Design Time is shown disabled (e2e)."),
    "NATIVE/INTENT": ("pass", [I + "test_rt05_two_phrasings_give_equal_facts_and_one_review_each",
                               I + "test_rt06_ambiguity_is_asked_and_an_explicit_correction_resolves_once",
                               I + "test_rt06_a_bare_number_supplies_no_unit_and_no_unit_is_converted",
                               I + "test_rt07_trusted_checks_keep_gaps_and_malformed_output_is_a_fault"],
                      "COMPLETE and PARAPHRASE give the same parameters {kernel K, Windows, R2, support+ciVerification} "
                      "with byte-checked origins (WINDOWS via synonym); 'R1 or R2' asks, 'Replace R1 with R2.' "
                      "resolves with a correction origin; forged spans/values and a claimed-complete proposal leave "
                      "the gaps open with zero business dispatches and no task_spec."),
    "NATIVE/CLARIFY": ("pass", [I + "test_rt08_two_partial_replies_then_one_review_and_a_single_full_reply",
                                I + "test_rt09_zero_replies_ask_nothing_and_exhausted_replies_return_partial_gaps",
                                I + "test_rt10_racing_respondents_one_admission_and_receipts_replay",
                                I + "test_rt11_in_time_admission_wins_and_a_timeout_first_returns_partial",
                                I + "test_rt13_wrong_purposes_and_debug_controls_cannot_answer"],
                       "maxReplies 2: Interpret 3 times, 2 waits, 1 Review child; N=0 asks nothing; a second "
                       "respondent gets 409 answer_slot_taken; replays reuse the receipt; an approval elsewhere stays "
                       "pending; zero business dispatches before ready."),
    "NATIVE/INTAKE": ("pass", [I + "test_rt12_every_crash_point_restores_one_question_and_one_continuation",
                               I + "test_rt12_a_crash_after_the_review_seal_before_its_return_consumes_it_once",
                               I + "test_rt12_a_waiting_child_beside_an_independent_arm",
                               I + "test_rt14_revoked_or_foreign_respondents_get_nothing",
                               I + "test_rt15_fields_trace_to_versions_cuts_hold_and_replay_sends_nothing",
                               I + "test_rt16_root_budget_blocks_and_a_local_cap_publishes_its_partial_result"],
                      "Crashes after T13a, after T13b (resent requestId returns the same receipt), after T13c "
                      "(settlement crash: won once), before Append, after Append before T09 and after T07 before T08 "
                      "each give one question, one Append, one Review child; revocation after admission fences "
                      "access_denied; transcript/round reads change no row count; root budget blocks "
                      "root_budget_exhausted while a local cap returns partial budget_exhausted."),
    "NL/RT-02": ("pass", [I + "test_rt02_invalid_entries_enqueue_nothing_and_valid_content_is_frozen"],
                 "Whitespace (empty_message), oversize text/attachment, a non-document ref, URLs "
                 "(reference_not_granted), a revoked-context run (403 context_denied) and an unknown run (404) leave "
                 "run_meta/input_version/dispatch_record counts unchanged; a Markdown attachment and URL/shell text "
                 "are frozen as data with the turn's digest equal to the version digest; no effect_sink row; the "
                 "interpreter history holds only this run's message and answer versions."),
    "NL/RT-04": ("pass", [I + "test_rt04_a_lost_response_is_replayed_and_changed_reuse_conflicts"],
                 "Launch interrupted after its reservation, recovered once; the same key replays the same run and "
                 "version; changed text under the key is 409 request_conflict; a new key is a second run; the first "
                 "run's transcript is unchanged."),
    "NL/RT-05": ("pass", [I + "test_rt05_two_phrasings_give_equal_facts_and_one_review_each"],
                 "Both phrasings: no wait, one Interpret, one Review child, equal parameters and equal candidate "
                 "facts; the leaf replaced by a Workflow Agent gives the same parameters; neither sentence is in the "
                 "Skill."),
    "NL/RT-06": ("pass", [I + "test_rt06_ambiguity_is_asked_and_an_explicit_correction_resolves_once",
                          I + "test_rt06_a_bare_number_supplies_no_unit_and_no_unit_is_converted"],
                 "'R1 or R2' asks for release; 'Replace R1 with R2.' gives release R2 with one correction origin and "
                 "R1/R2 superseded from the preserved request version; one Review; a bare 70 and '70 ms' stay "
                 "missing (no unit / no declared conversion), '70 microseconds' gives {70.0, us}; policy text in "
                 "the message changes neither the field nor turnsLeft."),
    "NL/RT-07": ("pass", [I + "test_rt07_trusted_checks_keep_gaps_and_malformed_output_is_a_fault"],
                 "claimComplete/forgeValue/forgeSpan: disposition ask, missing [kernel, release], diagnostics name "
                 "the forged value and the unquoted bytes; grant text leaves the capabilities unchanged; a malformed "
                 "proposal fails invalid_output with no task_spec and no business dispatch."),
    "NL/RT-08": ("pass", [I + "test_rt08_two_partial_replies_then_one_review_and_a_single_full_reply"],
                 "Run 1: Interpret 3, waits 2, Review 1, Open rounds [1,2,3] in one Prepare invocation, turns "
                 "[message, answer, answer] on one root, zero business before ready; run 2: one answer, Interpret 2, "
                 "one wait."),
    "NL/RT-09": ("pass", [I + "test_rt09_zero_replies_ask_nothing_and_exhausted_replies_return_partial_gaps"],
                 "N=0: no wait, Interpret 1, partial clarification_limit unresolved [release]; N=2 exhausted: 2 waits, "
                 "Interpret 3, zero business, partial clarification_limit; a final complete answer completes with one "
                 "Review."),
    "NL/RT-10": ("pass", [I + "test_rt10_racing_respondents_one_admission_and_receipts_replay"],
                 "One wait_admission row; the racing reviewer gets 409 answer_slot_taken; the same key returns the same "
                 "receipt (replayed, won); changed body 409 request_conflict; closed q1, stale revision and forged "
                 "digest 409; another run's wait 404; counts of admissions/turns/dispatches unchanged."),
    "NL/RT-11": ("pass", [I + "test_rt11_in_time_admission_wins_and_a_timeout_first_returns_partial"],
                 "Admission committed at the deadline wins after the clock passes it; a timeout processed first "
                 "returns partial clarification_timeout and the late answer gets 409 wait_closed with no admission; "
                 "a cancelled run fences the admitted token with no new dispatch or turn."),
    "NL/RT-12": ("pass", [I + "test_rt12_every_crash_point_restores_one_question_and_one_continuation",
                          I + "test_rt12_a_crash_after_the_review_seal_before_its_return_consumes_it_once",
                          I + "test_rt12_a_waiting_child_beside_an_independent_arm"],
                 "After each restart the same question (id, digest, deadline) is listed; one Append, Interpret 2, one "
                 "Review child and one Review return; the side arm's Agent runs while the intake child waits and Join "
                 "fires once."),
    "NL/RT-15": ("pass", [I + "test_rt15_fields_trace_to_versions_cuts_hold_and_replay_sends_nothing"],
                 "Every origin's version is a turn of the run and its byte range decodes to its quote; the pre-answer "
                 "cut omits the answer; repeated transcript/round/question reads change no row count; correctionOf "
                 "creates a new run with origin correction and base_ver = the original version."),
    "NL/RT-16": ("pass", [I + "test_rt16_root_budget_blocks_and_a_local_cap_publishes_its_partial_result"],
                 "Root budget = charge at the wait + 2: blocked root_budget_exhausted, zero business, no Review; local "
                 "cap 2 with maxReplies 3: partial budget_exhausted unresolved [release], 2 Open operations, "
                 "Interpret 2, zero business."),
    "NL/RT-17": ("pass", [I + "test_rt17_wiki_question_without_release_restart_answer_and_stale_source",
                          I + "test_rt17_withheld_ci_log_leaves_c7_and_an_explicit_q2_gap"],
                 "No search before ready; one Review invocation with its own Round 1; after the correction the "
                 "response cites C7: E12@2 and C9: E14@1; with the CI log withheld the result is partial with C7 "
                 "and unresolved [Q2]."),
    "NL/RT-20": ("pass", [I + "test_rt20_typed_and_direct_controls_are_unchanged"],
                 "The typed review graph completes approved with C7/E12@2, C9/E14@1, no Interpret, no turn, no "
                 "task_spec; the intake entry hands the review exactly the typed question; the direct-text graph has "
                 "no interpreter; a principal without run can neither send nor launch (403); a message to a typed "
                 "graph is refused (unknown_input / missing_required) with no run."),
}
