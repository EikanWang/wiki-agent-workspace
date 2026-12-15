"""Work package "flow" (control flow C03/C04, evidence review W01-W03, usage T01, provider packs B01): the rows it
closes, merged over trace_map.py by the integrator. Every ref is a pytest node id of a test that builds its graph in
an empty project through studio_support and asserts the row's oracle on a real run of the reused engine."""

K = "tests/backend/test_studio_control.py::"
U = "tests/backend/test_studio_usage.py::"
W = "tests/backend/test_studio_wiki.py::"
F = "tests/backend/test_studio_flows.py::"

ROWS = {
    # ------------------------------------------------------------------------------------------ native features
    "NATIVE/EXEC": ("pass", [K + "test_native_exec_incompatible_units_unknown_pins_and_missing_sources_are_refused_with_a_location",
                             F + "test_a03_one_launch_per_request_id_and_frozen_inputs"],
                    "Both inputs are committed as data versions by the start transition, before A's node step, with "
                    "the frozen input-version values; a raw value is refused 422 at inputs.count and a missing one at "
                    "inputs.small with nothing written. The same launch command replayed returns the same run and "
                    "dispatch_record holds exactly one operation per site (A 1, B 1). A Millis (integer, ms) value "
                    "wired to an Integer port is refused unit_mismatch at nodes.A.in.remaining, an unknown pin "
                    "missing_pin at nodes.A.handler, a data item without a source no_producer at data.count, and a "
                    "Text input for an Integer port 422 at inputs.count; none dispatches."),
    "NATIVE/USAGE": ("pass", [U + "test_usage_reference_calculation_matches_the_six_fixture_cases",
                              U + "test_usg01_an_opaque_provider_leaves_tokens_and_request_count_unknown",
                              U + "test_usg02_six_of_ten_report_8000_and_the_full_total_stays_unknown",
                              U + "test_usg04_cumulative_10_25_then_final_30_twice_counts_30_once",
                              U + "test_usg05_a_failed_attempt_without_usage_then_a_retry_reporting_42",
                              U + "test_usg06_explicit_zero_missing_and_overlapping_subsets",
                              U + "test_usg09_an_unenforceable_token_ceiling_is_refused_before_dispatch",
                              U + "test_an_unexpected_provider_error_is_a_failed_attempt_with_its_error_class",
                              U + "test_an_attempt_that_never_reached_a_provider_has_no_dispatch_record"],
                     "Projection (subtotal, covered, eligible, total) per metric: absent usage is [null,0,1,null], "
                     "an explicit zero [0,1,1,0]; 6/10 requests report 8000 with total null; a transient attempt "
                     "without usage then a retry reporting 42 gives [42,1,2,null] with attempt 1 listed missing; "
                     "cumulative 10, 25 then final 30 delivered twice (also after a restart) counts 30 once. A "
                     "strict token limit is refused 422 unenforceable_limit at limits.tokens before any dispatch or "
                     "run. An unexpected provider error is a permanent attempt naming its class; an attempt that never "
                     "reached a provider (no implementation, a denial before the call) has no record and no usage. "
                     "Only local test providers; no billing API."),
    "NATIVE/CONTROL": ("pass", [K + "test_wfa08_can06_each_case_runs_one_arm_and_one_merge_of_that_arm",
                                K + "test_wfa08_can05_a_missing_producer_or_an_unreachable_input_is_refused_before_dispatch",
                                K + "test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order",
                                K + "test_wfa10_a_retry_in_an_inner_loop_keeps_its_operation_and_a_repeat_is_a_fresh_local_round",
                                K + "test_native_control_an_unbounded_control_cycle_is_refused"],
                       "Both Decision cases run (x=0 → T, x=5 → F) with one Merge; a missing producer and an "
                       "unreachable input are refused before dispatch with their path; with one child waiting the "
                       "other advances, a duplicate notification and a duplicate return resume nothing, and Join "
                       "fires once; a retry is attempt 2 of the same operation while a repeat is a new operation in "
                       "local Round 2; the route cycle Br → T → Dec → Br is refused at nodes.Br."),
    "NATIVE/LOOP": ("pass", [K + "test_native_loop_carried_versions_one_activation_per_retry_and_a_denied_repeat"],
                    "The Round-2 slot version records the Round-1 b_left version it was carried from (value 7) and "
                    "A of Round 2 read exactly that version; two transient faults leave the root budget's charged "
                    "operations identical to the fault-free run (4 transient attempts, one activation each); at the "
                    "denied repeat the node step records the requested route {repeat: A} and the exit the effective "
                    "route {node: End} with budget_exhausted, deniedRepeat A, limit 2."),
    "NATIVE/NEST": ("pass", [K + "test_v14_c1_nested_reuse_b_left_three_then_zero_and_a_predecessor_reopens_with_its_shape",
                             K + "test_native_nest_an_authorized_round_trip_preserves_outcomes_and_bad_dependencies_are_refused_atomically",
                             K + "test_cmp05_a_cycle_through_another_definition_is_refused_with_its_path_and_siblings_are_separate",
                             K + "test_wfa11_only_an_authorized_unexpired_decision_resumes_once"],
                    "Each of the four calls enters local Round 1 and exits at 2; each mapped a_left/b_left version "
                    "has the sha256 of its child's End output and the opId of exactly one outer Round and site; "
                    "approve and refuse take different routes. compose.export_revision (agent-studio-project@1 with "
                    "root; definitions Take skill/model/agent, W, Enclosing, Outer r1) then preview (valid, nothing "
                    "written; dependencies Loop/A and Loop/B → Enclosing r1) and import into the same project give a "
                    "workflow whose run has the same outputs {left 0, taken 0} and invocation shape. A changed or "
                    "unsigned document (digest_mismatch at digest), a missing pin (missing_pin at "
                    "nodes.Loop/A.workflow), a changed pinned revision (dependency_changed), a taken name "
                    "(name_taken), a cycle (call_cycle at nodes.Loop/A.workflow, steps Enclosing r1 at "
                    "nodes.Loop/A.workflow, W r1 at nodes.Local/W.workflow), an unreadable dependency "
                    "(unauthorized_dependency at both call sites) and a pin of another project (foreign_dependency) "
                    "are each refused 422 import_invalid with no row written, and the preview reports the same "
                    "diagnostics."),
    "NATIVE/PROVIDERS": ("pass", [U + "test_native_providers_descriptors_only_unimplemented_cannot_run_no_seeded_roles_and_writes_isolated"],
                         "Shipped packs (core, wiki) hold only types and descriptors (task/end/wait/provider/tool) and "
                         "no graph, agent, skill or model; a fresh store after install has zero definitions; an "
                         "installed descriptor is frozen by trigger; every effect: write descriptor has sink "
                         "isolated. A pack naming an unregistered impl, or a write without the isolated sink, is "
                         "refused whole (no capability row, pack not installed). A provider whose implementation is "
                         "gone fails the run provider_unavailable with no dispatch record (no provider saw it) and no output."),
    "NATIVE/SOURCES": ("pass", [W + "test_w01_sources_every_submission_is_checked_and_the_writer_sees_only_eligible_evidence",
                                W + "test_w01_a_missing_verdict_or_borrowed_read_fails_closed_before_writer"],
                       "The Checker's actual batch was E12@1 and E13@1 and its report decides both (approved, R2 and "
                       "R1) with a search per question Q1, Q2; the Reviewer judges both claims C7, C9 and both "
                       "questions; the Writer's actual request data holds only E12@1 (R2): E13@1 is approved for R1 "
                       "only. A missing verdict and a borrowed read each fail invalid_output before Write."),
    "NATIVE/CLAIMS": ("pass", [W + "test_wiki02_claims_a_favorable_review_before_sealing_cannot_release_the_stale_claims",
                               W + "test_wiki02_claims_a_late_approval_after_the_invalidation_is_refused_or_has_no_effect",
                               W + "test_w01_w02_r2_correction_reopens_both_claims_and_cites_the_current_revisions"],
                      "After the Round-1 review judged C7 and C9 supported on E12@1, the correction lands before the "
                      "gate: both claims are open, Round 1 seals need_evidence with no claims, Round 2 approves C7 "
                      "E12@2 and C9 E14@1; E12@1 appears nowhere in the result; calls Search 2, Check 2, Write 2, "
                      "Review 2."),
    "NATIVE/REPAIR": ("pass", [W + "test_w03_writer_only_repair_skips_research",
                               W + "test_wiki03_repair_mixed_findings_research_first_and_the_writing_finding_is_kept_until_reviewed",
                               W + "test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only",
                               W + "test_w03_a_denied_source_capability_fails_with_access_denied",
                               W + "test_w03_a_capped_repeat_yields_partial_budget_exhausted",
                               W + "test_int01_repair_source_defect_to_research_wording_to_writer_and_no_private_material_crosses",
                               W + "test_wiki07_invalidating_e12_reopens_its_dependent_chain_and_releases_only_c20"],
                      "Writer-only repair skips research; mixed SOURCE_STALE(C7) + CLAIM_OVERREACH(C9) runs Search "
                      "before Write in Round 2 and the Round-2 Writer's actual issues carry the overreach; two "
                      "unchanged searches end at Round 4 with C7 only; denial fails access_denied; a capped repeat "
                      "is partial budget_exhausted; each provider call carries only its own Agent's Skill and the "
                      "Final Reviewer's private Skill text reaches no other role; citations name sourceRef and "
                      "sourceRevision (C20 → wiki/e20 revision 1)."),
    # ------------------------------------------------------------------------------------------ control (C03)
    "V13/WFA-08": ("pass", [K + "test_wfa08_can06_each_case_runs_one_arm_and_one_merge_of_that_arm",
                            K + "test_wfa08_can05_a_missing_producer_or_an_unreachable_input_is_refused_before_dispatch"],
                   "Each case's node steps are exactly Dec, Br, <arm>, M; the other arm's data has no version; a "
                   "missing producer is refused unsatisfied_dependency at nodes.M.cases.false.value plus no_producer "
                   "at data.f_val with no run or dispatch; the Merge commits one m_val version (2 or 5) produced by M."),
    "V13/WFA-09": ("pass", [K + "test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order",
                            K + "test_wfa09_can07_a_failed_arm_fences_the_group_and_no_success_path_follows"],
                   "Join's 'arrived' result is ['a','b'] with output 'ship A' for both reply orders; a permanent "
                   "provider failure in one arm fails the run provider_failed, fences the waiting child "
                   "(blocked/fenced, no wait left), and a late approval reaches no Join, End or protected action."),
    "V13/WFA-10": ("pass", [K + "test_wfa10_a_retry_in_an_inner_loop_keeps_its_operation_and_a_repeat_is_a_fresh_local_round"],
                   "A transient fault in Loop[1]/A → Local[1]/W gives attempts 1 transient, 2 succeeded of one "
                   "operation with equal input digests and exactly one extra attempt; the inner repeat is local "
                   "Round 2 with a new operation (Local[2]/W); the outer events and root budget equal the "
                   "fault-free run's."),
    "V13/WFA-11": ("pass", [K + "test_wfa11_only_an_authorized_unexpired_decision_resumes_once"],
                   "After a restart a principal without the approve grant is refused 403; a valid approval "
                   "completes with one sink record, a second is 409 wait_closed; a rejection takes the refused route "
                   "with no record; at 86399 s the wait still waits, at 86401 s runs.tick takes the timeout route "
                   "and a stale approval is 409; continue at a breakpoint on the approval leaves it waiting "
                   "with no resume and no record."),
    "V13/CAN-04": ("pass", [K + "test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order"],
                   "Before any reply only start, Fork opened and the two calls are committed; each activation is one "
                   "child invocation (two in total); the Join's output version carries the Join's opId and its "
                   "route {node: End} is in the same transition."),
    "V13/CAN-05": ("pass", [K + "test_wfa08_can05_a_missing_producer_or_an_unreachable_input_is_refused_before_dispatch",
                            K + "test_wfa08_can06_each_case_runs_one_arm_and_one_merge_of_that_arm"],
                   "The inactive arm's consumer has no node step or version; End reading t_val is refused at "
                   "nodes.End.in.value naming the path Dec (done) → Br (false) → F (done) → M (done) → End, before "
                   "any run or dispatch."),
    "V13/CAN-06": ("pass", [K + "test_wfa08_can06_each_case_runs_one_arm_and_one_merge_of_that_arm"],
                   "x=0 runs T and M, x=5 runs F and M; M's step read only {value} from that arm's t_val or f_val."),
    "V13/CAN-07": ("pass", [K + "test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order",
                            K + "test_wfa09_can07_a_failed_arm_fences_the_group_and_no_success_path_follows"],
                   "No Join after the first reply; one Join after both, arrived ['a','b'] in either reply order; "
                   "with a failed arm there is no Join, End or protected action."),
    # ------------------------------------------------------------------------------------------ nesting (C04)
    "V13/CMP-05": ("pass", [K + "test_cmp05_a_cycle_through_another_definition_is_refused_with_its_path_and_siblings_are_separate"],
                   "call_cycle at the call site nodes.A.workflow with cycle steps [A r1, C r1, B r1] (each "
                   "{definition, name, revision, site nodes.A.workflow}) and message '... B (this draft) → A r1 (at "
                   "nodes.A.workflow) → C r1 (at nodes.A.workflow) → B r1 (at nodes.A.workflow)'; freeze refused; B at two sibling sites gives two invocations with their own "
                   "versions {remaining 11, left 9} and {remaining 9, left 7}."),
    "V13/CMP-07": ("pass", [K + "test_cmp07_crashes_around_a_child_reuse_its_invocation_and_map_one_output_set"],
                   "A crash after the child was created reuses the same child run; a crash after the child sealed "
                   "and before the caller consumed it dispatches only B on recovery, a duplicate return is counted "
                   "(duplicates 1) and continues nothing, one return transition and one mapped set a_left 9, "
                   "a_taken 2."),
    "V13/CMP-08": ("pass", [K + "test_wfa09_can04_can07_cmp08_join_fires_once_after_both_children_in_stable_arm_order"],
                   "Both children reach their Wait; a reply resumes only its child (the other still waits, no "
                   "Join); after a restart a duplicate event resumes nothing; Join fires once after both returns."),
    "V13/CMP-10": ("pass", [K + "test_cmp10_old_runs_keep_the_original_child_and_only_the_new_caller_uses_the_new_one"],
                   "Old caller runs (and the replayed launch command, and a fork replay of an old looped run from "
                   "Round 2) resolve child W r1 with the original digest; only the new caller uses W r2."),
    "V13/CMP-11": ("pass", [K + "test_cmp11_depth_nine_is_refused_before_launch_excess_work_blocks_and_unknown_writes_propagate"],
                   "Depth 8 runs; depth 9 is refused depth_exceeded at nodes.A.workflow before launch; a budget of 5 "
                   "blocks root_budget_exhausted with used 5 and lastVerifiedState; an ambiguous write blocks child "
                   "and caller effect_unknown and a second recovery leaves exactly one sink record."),
    "V14/C1": ("pass", [K + "test_v14_c1_nested_reuse_b_left_three_then_zero_and_a_predecessor_reopens_with_its_shape"],
               "Both outer sites call the same Enclosing revision; b_left is 3 in Round 1 and 0 in Round 2; the four "
               "calls each enter local Round 1 and exit at local Round 2 (limit 3); each selected result maps to "
               "one caller and outer Round; limit 1 gives partial budget_exhausted; the predecessor revision "
               "reopens with identical body and layout."),
    # ------------------------------------------------------------------------------------------ evidence review (W)
    "V13/INT-01": ("pass", [W + "test_int01_repair_source_defect_to_research_wording_to_writer_and_no_private_material_crosses"],
                   "The stale source reopens C7 and C9; Round 2 researches; a wording overreach in Round 2 reopens "
                   "only C7 and Round 3 is Write and Review without Search (Search 2, Check 2, Write 3, Review 3); "
                   "Round 2 seals rewrite with Q1 unresolved, Round 3 approves C7 E12@2, C9 E14@1. Each call "
                   "carries only its own Skill; the reviewer's private marker is in no other role's request or "
                   "reply; the Writer's issue has only type, questionIds, claimIds, evidence; wiring r_report into "
                   "Write.issues is refused at nodes.Loop.nodes.Write.in.issues before any provider call."),
    "V13/WIKI-01": ("pass", [W + "test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only"],
                    "Sealed candidates: Round 1 need_evidence [], Round 2 need_evidence [C7] (C7 approved alone), "
                    "Round 3 need_evidence [C7], Round 4 unresolved [C7]; Write ran in Rounds 1-2 only, Search in "
                    "1-4; progress [0,0,1,2]; partial with C7 E12@2, Q2 unresolved and no C9."),
    "V13/WIKI-02": ("pass", [W + "test_wiki02_claims_a_favorable_review_before_sealing_cannot_release_the_stale_claims",
                             W + "test_wiki02_claims_a_late_approval_after_the_invalidation_is_refused_or_has_no_effect"],
                    "Before the gate: the favorable Round-1 review (C7, C9 supported on E12@1) completes before the "
                    "correction; both claims reopen and Round 1 releases neither. After the invalidation (graph with "
                    "a human sign-off Approval Wait per reviewed draft): the Round-1 approval of 'draft 1: C7 E12@1, "
                    "C9 E12@1' wins its Wait yet Round 1 seals need_evidence with C7/C9 open on E12@1; afterwards the "
                    "replayed receipt returns the original admission (replayed, no new admission), a new reply to the "
                    "closed Round-1 Wait is 409 wait_closed, the old receipt aimed at the Round-2 Wait is 409 "
                    "request_conflict, an event correlated with the stale subject resumes nothing; the run still "
                    "waits at the Round-2 sign-off 'draft 2: C7 E12@2, C9 E14@1' with no further state or seal. The "
                    "Round-2 draft cites only E12@2 / E14@1; the approved result cites C7 E12@2 and C9 E14@1 and "
                    "contains no E12@1."),
    "V13/WIKI-03": ("pass", [W + "test_wiki03_repair_mixed_findings_research_first_and_the_writing_finding_is_kept_until_reviewed"],
                    "Round-1 findings SOURCE_STALE [C7], EVIDENCE_MISSING, CLAIM_OVERREACH [C9]; calls Search, "
                    "Check, Write, Review in Round 2 (research first); the Round-2 Assess still holds "
                    "CLAIM_OVERREACH [C9] and the Writer receives it; the Round-2 review clears it; approved without "
                    "'every release'."),
    "V13/WIKI-04": ("pass", [W + "test_wiki04_only_c7_answered_returns_partial_at_the_search_limit_with_the_reviewers_q2_judgment"],
                    "The review judges C7 supported and coverage Q1 true, Q2 false; partial unresolved_evidence "
                    "with C7 E12@1 and unresolved [Q2] after unchanged [0,1,2] (Search 3, Write 1); the sealed "
                    "candidate carries judgments Q2 covered false (round 1) and the document ends 'Final review "
                    "(round 1) judged not covered: Q2'."),
    "V13/WIKI-07": ("pass", [W + "test_wiki07_invalidating_e12_reopens_its_dependent_chain_and_releases_only_c20"],
                    "Draft dependencies C9 → C7, C11 → C9; after E12 changes to revision 2 the gate has C7, C9, C11 "
                    "open and C20 approved; partial budget_exhausted citing only C20 E20@1 (wiki/e20 r1) with "
                    "unresolved [Q7, Q9, Q11]; a draft with C9 ↔ C11 fails invalid_output at Decide with nothing "
                    "sealed."),
    # ------------------------------------------------------------------------------------------ usage (T01)
    "V13/USG-01": ("pass", [U + "test_usg01_an_opaque_provider_leaves_tokens_and_request_count_unknown"],
                   "Opaque host provider: input and output projections [null,null,null,null] scope host; requests "
                   "{hostCalls 1, opaqueCalls 1, providerRequests null}; the attempt succeeded with an integer "
                   "durationMs and the output {left 9, taken 2}."),
    "V13/USG-02": ("pass", [U + "test_usg02_six_of_ten_report_8000_and_the_full_total_stays_unknown"],
                   "Coverage '6/10', subtotal 8000, total null, four absent attempts listed, no estimate."),
    "V13/USG-03": ("pass", [U + "test_usg03_a_visible_estimate_names_its_tokenizer_and_omissions_and_keeps_no_text"],
                   "Estimate = ceil(bytes/4) of the canonical request and reply data, tokenizer utf8-bytes-4@1, "
                   "covers request and reply data, omits instructions, skill text, tool calls and provider-internal "
                   "requests; the provider total stays null; usage rows hold integers only and no artifact is added."),
    "V13/USG-04": ("pass", [U + "test_usg04_cumulative_10_25_then_final_30_twice_counts_30_once"],
                   "[30,1,1,30]; stored rows cumulative 10, cumulative 25, final 30; a redelivered final after "
                   "restart admits 0 rows."),
    "V13/USG-05": ("pass", [U + "test_usg05_a_failed_attempt_without_usage_then_a_retry_reporting_42"],
                   "Attempts (1 transient, 2 succeeded) of one operation; [42,1,2,null]; attempt 1 missing absent."),
    "V13/USG-06": ("pass", [U + "test_usg06_explicit_zero_missing_and_overlapping_subsets"],
                   "Explicit 0 is [0,1,1,0]; missing is [null,0,1,null]; cached 60 and reasoning 30 stay separate "
                   "subsets of input 100 and output 50, never added."),
    "V13/USG-09": ("pass", [U + "test_usg09_an_unenforceable_token_ceiling_is_refused_before_dispatch"],
                   "A strict 1000-token limit is refused 422 unenforceable_limit at limits.tokens naming "
                   "provider.metered@1, with zero dispatches and no run; the selectable alternatives are exactly the "
                   "engine's attempt bounds [budget activation 1..512, retries retry 0..5 default 2], timeBound "
                   "null (no time bound is offered); each is enforced when selected: budget=1 blocks "
                   "root_budget_exhausted after 1 activation, retries=1 fails retry_exhausted after 2 transient "
                   "attempts, retries=2 completes on the third attempt; retries=6 is refused 400 at retries."),
}
