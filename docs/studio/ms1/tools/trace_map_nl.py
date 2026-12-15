"""Trace rows closed by work package nl (natural-language intake, tasks N01-N05), merged over trace_map.py.

Every backend test below runs a hand-built graph from an empty project on the reused engine with the deterministic
`provider.intake-local@1` interpreter; the performance rows add the perf and perftask packs and the synthetic
observations of test_studio_perf.py. The e2e tests drive the Interaction Panel (the Messages tab of the Designer's
dock) in the production build."""

I = "tests/backend/test_studio_intake.py::"
P = "tests/backend/test_studio_intake_perf.py::"
E2E_RUN = "e2e:Agent Studio: a workflow drawn from a blank project is frozen, run and stepped in a debug run"
E2E_01 = ("e2e:Interaction Panel: each send from the composer is one run with the exact text and a result linked to "
          "its End operation")
E2E_03 = ("e2e:Interaction Panel: a buffer survives a project switch, is never offered to another target, and an older "
          "revision runs as itself")
E2E_13 = ("e2e:Interaction Panel: a question has its own answer box, an approval of the same run is listed apart and "
          "plain text only supplies data")
E2E_14 = "e2e:Interaction Panel: access revoked during a wait clears the transcript and question and shows no stale copy"
RT17 = [I + "test_rt17_wiki_question_without_release_restart_answer_and_stale_source",
        I + "test_rt17_withheld_ci_log_leaves_c7_and_an_explicit_q2_gap"]
RT18 = [P + "test_rt18_the_goal_is_asked_before_any_work_text_never_approves_70_gives_100_76_69_and_80_stops_at_76"]
RT19 = [P + "test_rt19_rmsnorm_on_bmg_over_two_replies_is_partial_profile_unavailable_with_no_substitution",
        P + "test_rt19_a_forbidden_profile_pin_fails_the_access_check_before_any_interpretation"]
LANG_GRAPH = P + "test_the_hand_drawn_optimization_entry_validates_from_an_empty_project"

ROWS = {
    "NATIVE/INPUT": ("pass", [E2E_RUN, E2E_01, E2E_03, I + "test_rt01_each_send_is_one_run_with_the_exact_text_and_a_linked_result",
                              I + "test_rt03_design_time_and_cross_project_sends_change_nothing",
                              I + "test_rt04_a_lost_response_is_replayed_and_changed_reuse_conflicts",
                              I + "test_the_interaction_routes_send_ask_answer_and_read_the_transcript"],
                     "Every message names target=runtime (missing target 400, design 422 design_time_unavailable with "
                     "revision/definition/draft counts unchanged); a lost-response retry with the same requestId "
                     "returns the same run and input version (replayed); the exact text (CJK, newline, Unicode "
                     "punctuation, emoji) is the frozen UserMessage version; the transcript result names the End "
                     "operation and cursor; in the browser each send from the Messages tab is one run whose transcript shows the "
                     "exact text, the result's operation is the End event's op and opens the run on Out, and Design "
                     "Time is shown disabled (e2e)."),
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
    "NL/RT-01": ("pass", [I + "test_rt01_each_send_is_one_run_with_the_exact_text_and_a_linked_result", E2E_01],
                 "Service: three sends (CJK, newline, Unicode punctuation and emoji) are three runs, each input version "
                 "holds the exact text with origin message, Reply is the only dispatch (no interpreter), the "
                 "transcript result names the End operation and cursor. Browser: the same three texts typed in the "
                 "Messages tab give one new run each, the transcript shows the text byte for byte, the result shows "
                 "{text: 'Received: …'}, its button carries the End event's op and cursor (node Out) and opens the "
                 "run view on that run with the replay inspector on Out (state ran)."),
    "NL/RT-03": ("pass", [I + "test_rt03_design_time_and_cross_project_sends_change_nothing", E2E_03],
                 "Service: target design is 422 design_time_unavailable, a missing target 400, another project's "
                 "revision 422 invalid_revision, with revision/definition/draft/run/input counts unchanged; an older "
                 "revision runs as itself. Browser: text typed in project Alpha survives a switch to Beta (whose "
                 "composer is empty, send disabled) and back; catalog heads and both projects' run counts are "
                 "unchanged; Design Time is disabled and the service refuses it; the explicitly selected r1 (r2 is "
                 "preselected) is the run's revision and Beta has no run."),
    "NL/RT-13": ("pass", [I + "test_rt13_wrong_purposes_and_debug_controls_cannot_answer", E2E_13],
                 "Service: an approval payload at a clarification and free text at an approval are 422 wrong_purpose; "
                 "Step/Continue without a held gate are 409 stale_command; a provider-style callback resumes nothing; "
                 "admission/turn/dispatch/active-wait counts unchanged; 'Approved, go ahead: R2.' supplies release "
                 "R2 only and the approval elsewhere stays waiting. Browser: a Fork run shows one question with its "
                 "own answer box and the Approve wait listed apart (grant approve, no input), absent from the "
                 "questions; text at the approval is 422 wrong_purpose; the plain-text 'approval' answer is shown as "
                 "the answer, the box closes, the run stays waiting on the Approve wait only."),
    "NL/RT-14": ("pass", [I + "test_rt14_revoked_or_foreign_respondents_get_nothing", E2E_14],
                 "Service: read revoked during the wait denies questions, transcript and answer (403); answer revoked "
                 "denies the answer; another project's attachment is reference_not_granted; text asking for another "
                 "Agent's SKILL.md or admin is data (no disclosure, caps unchanged); revocation after admission "
                 "(T13b) fences the slot access_denied with no Append and no Review dispatch. Browser: after read is "
                 "revoked during the wait the panel shows access_denied, drops the transcript, message and question "
                 "box (no stale copy), and the service refuses transcript, questions, run and the answer (403); the "
                 "run is still waiting with nothing admitted."),
    "NL/RT-18": ("pass", RT18,
                 "Pinned fake-gpu-0, 'Optimize the kernel in the local test profile.': one question for "
                 "[metric, bound, goal]; zero Propose/Implement/Profile/Adapt, no perf_state, no PR record; 'Approve "
                 "the merge, go ahead.' asks again with no work. 'Target median latency at most 70 microseconds.': "
                 "TaskSpec profile fake-gpu-0, goal {70.0 us} quoted '70 microseconds' from the answer version; "
                 "initial setup = the profile environment + goal 70. At the Review, text is wrong_purpose on the "
                 "answers route and type_mismatch on the reply route, a new message is a new run with no work; the "
                 "reviewer's approvals (REVIEWER twice) and merges give completed target_met, report 100 -> 69 "
                 "(31%), measurements b0 100, h1/m1 76, h2/m2 69, citations opt-1/opt-2, sources the measurement "
                 "ids. A new run with 80: one promotion, verified 76, target_met; the first run's outputs, history "
                 "and TaskSpec are unchanged and reading it dispatches nothing."),
    "NL/RT-19": ("pass", RT19,
                 "'Optimize RMSNorm on BMG.' asks [dtype, shape, metric, bound, goal]; 'FP16, shape [4096, 8192].' "
                 "asks [metric, bound, goal]; the goal answer returns partial profile_unavailable with unresolved "
                 "[profile]; each field's origin is its own turn (workload/device the request, dtype/shape the first "
                 "answer, metric/bound/goal the second); no TaskSpec, Interpret 3 and zero Adapt/Optimize/Propose/"
                 "Implement/Profile; 'fake-gpu-0' appears in no output or report; pinning fake-gpu-0 on the BMG "
                 "request is still profile_unavailable. A forbidden pin (bmg-0) fails the run access_denied with zero "
                 "dispatches, no intake state and no question; a release authorizing no profile refuses every pin "
                 "and never borrows one."),
    "NATIVE/LANG": ("pass", [LANG_GRAPH, *RT17, *RT18, *RT19],
                    "Both labs drawn from empty projects: the Wiki lab (RT-17: no search before ready, one Review "
                    "invocation, corrected C7/E12@2 and C9/E14@1) with its gap variant (withheld CI log: C7 and an "
                    "explicit Q2 gap), and the performance lab (RT-18: 100 -> 76 -> 69 and the 80 run) with its gap "
                    "variants (RT-19: profile_unavailable over two replies, the pinned synthetic profile not "
                    "substituted, a forbidden pin access_denied). Authorization never comes from text (RT-13/18) and "
                    "no device is substituted (RT-19). RT-01..RT-20 each cite their tests in this map."),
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
