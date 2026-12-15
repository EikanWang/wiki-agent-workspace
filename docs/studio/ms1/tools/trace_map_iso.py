"""Trace rows closed by work package iso (role isolation and private markers): pytest node ids and observations.
Merged by the integrator over trace_map.py."""

I = "tests/backend/test_studio_isolation.py::"
F = "tests/backend/test_studio_flows.py::"


def t(*names):
    return [I + n if not n.startswith(("tests/", "e2e:")) else n for n in names]


ROWS = {
    "NATIVE/POLICY": ("pass", t(
        "test_policy_trial1_read_only_writes_nothing_and_test_sink_gives_one_receipt_across_a_retry",
        "test_policy_trial2_a_new_policy_revision_changes_only_the_adopted_site",
        "test_policy_trial3_revocation_makes_a_preview_stale_and_no_policy_or_edit_only_actor_restores_it",
        "test_policy_an_edited_policy_cannot_elevate_grants_and_selectors_and_limits_are_checked",
        "test_policy_rules_reject_an_unknown_selector_a_malformed_limit_and_a_contradictory_binding_at_the_field",
        "test_policy_rules_an_empty_list_permits_nothing_and_an_omitted_restriction_inherits_the_host_ceiling",
        "test_policy_preview_shows_each_rule_beside_its_effective_result_and_denial_reason",
        "test_policy_rules_at_dispatch_deny_an_out_of_rules_call_and_land_a_permitted_one_once_across_a_retry",
        "test_policy_rules_a_required_rule_blocks_a_binding_without_its_tool_and_leaves_out_an_optional_one",
        "test_policy_budget_bounds_each_bound_agents_activations_in_a_run_and_the_preview_shows_that_bound",
        "tests/backend/test_studio_editors.py::test_policy_vocabulary_comes_from_the_host_grant_registry_and_the_"
        "project_and_the_preview_applies_rules",
        "e2e:Agent Studio editors: a Policy rule is built from the server's vocabulary (role, operation, resource "
        "selector, effect ceiling, projection), shows its effective result and denial reason, and previews a "
        "permitted and a denied request after reopening"),
        "Every binding change goes through compose (preview_binding / commit_binding, with access.binding_access "
        "giving the effective manifest and blocking diagnostics): a Policy is adopted in two reviewed steps, the "
        "Agent's policy pin (a new Agent revision) and then the workflow site. "
        "Trial 1: Read only and Test sink are separate library definitions, inspected after restart; previews of the "
        "same read+write differ only by the dropped sink write and invoke no provider; Read only gives 'ok denied' "
        "and 0 sink rows, Test sink gives 1 receipt over a retried attempt (second call duplicate). Trial 2: a "
        "write-removing Policy revision changes neither site on save; a required write blocks adoption "
        "(missing_grant, commit refused binding_invalid); repaired, adoption at S1 drops the sink from S1 only and "
        "S2 keeps its pin and both tools "
        "after restart (1 receipt). Trial 3: revoking host write makes the open preview stale (409 stale_preview); "
        "the older permissive Policy dispatches no write; a re-enabled write revision adopted without the grant adds "
        "no receipt; an edit-only actor gets 403 on commit (activation needs admin) and on restoring the grant; the "
        "stored attempt record keeps digests and the manifest, no prompt content. Edited policies with "
        "external_write/credentials give grant_escalation, unknown selectors unknown_selector, budget 0 "
        "invalid_budget; an omitted allow inherits the current ceiling, [] permits nothing. "
        "Rules (editors §3): a Policy holds rules {role, tool, operations, resources, fields, effect, limits, "
        "required} built from GET policies/vocabulary (the host-grant registry, Roles, Tools with operation, inputs "
        "and record fields; no UI constants). Unknown rule key / operation / input / field give unknown_selector, a "
        "malformed selector invalid_selector, maxCalls 21 or '3' invalid_limits, a required rule forbidden by its "
        "own ceiling or the allow list contradictory_binding, each at rules[i].<field>; rules [] leaves an empty "
        "manifest, an omitted effect follows the current host ceiling (write revoked drops the sink). The preview "
        "shows each rule's effective result after the ceiling and allow list, its denial reason and what it "
        "inherits, and decides role/argument requests with 0 provider calls and 0 dispatches. At dispatch a "
        "selector miss ('x' outside ok*) or an uncovered role is access_denied with 0 sink rows and only the "
        "Agent's own provider call; the permitted write is recorded with its rule and gives 1 sink row across a "
        "retried attempt (second call duplicate); the read result is projected to {ok}. A required rule's Tool not "
        "pinned is missing_grant; an optional Tool no rule permits is left out of the manifest. The e2e builds the "
        "rule in the form from a blank project, sees the effective text and 'denied: the rule's effect ceiling is "
        "read: the Tool writes' beside the rules, freezes, reopens and previews a permit and two denials. "
        "Budget (tightest bound, enforced again at dispatch): a Policy budget bounds each bound Agent's charged "
        "activations in one run; the preview's effective budget is min(budget, launch budget) (1 for budget 1; 1 "
        "for budget 2 previewed against launch 1); a rework Writer under budget 1 is blocked "
        "policy_budget_exhausted at W round 2 before its provider (attempts invoked [True, False], 2 dispatches), "
        "under budget 2 the run completes."),
    "NATIVE/ASSERT": ("pass", t(
        F + "test_d03_breakpoint_at_one_call_site_and_failed_assertion",
        F + "test_c03_loop_rounds_and_budget_partial",
        "test_native_assert_a_copied_marker_a_forbidden_field_and_an_ungranted_tool_are_blocked"),
        "A at Loop[2] is held with inputs (7,2), the committed 5 fails left >= 6, the run returns (0,1) with the "
        "failed verdict; maxIterations 2 gives partial (3,2). A copied Review Skill gives unauthorized_binding and, "
        "forged, fails access_denied before invocation; the restricted note into the Writer gives "
        "restricted_transfer at nodes.Rework.nodes.W.in.feedback and, forged, fails with no Writer attempt; a tool "
        "the Writer does not hold is denied ('holds no tool')."),
    "NATIVE/ISOLATE": ("pass", t(
        "test_iso01_writer_binding_the_review_skill_or_a_copy_is_denied_and_the_reviewer_succeeds",
        "test_iso04_simultaneous_runs_under_one_role_share_no_marker",
        "test_e13_a_wrong_digest_or_unauthorized_binding_is_rejected_and_no_marker_reaches_another_role_skill_or_run",
        "test_e15_each_operation_checks_current_permission_and_revocation_blocks_cached_access",
        "test_adp03_a_write_under_a_read_only_tool_is_denied_and_the_authorized_sink_gives_one_receipt"),
        "Private markers stay out of the Writer's assembled inputs, other runs and author views; denied Skills fail "
        "before invocation; revoked run/read/host-write rights block the next dispatch or read; a read-only tool's "
        "write is denied; concurrent runs of one role share no marker. No cross-role disclosure."),
    "V13/COM-01": ("pass", t("test_com01_one_child_through_two_bindings_has_its_own_invocation_projection_and_state"),
                   "Two calls of one child have distinct invocation ids, projections ('first item' vs 'second item' "
                   "with a memory ref) and empty recalled memory; handed C1's memory reference, C2's artifact read "
                   "and the Sibling's artifact and private reads are denied (output 'denied / denied')."),
    "V13/COM-02": ("pass", t(
        "test_com02_widening_a_child_permission_is_denied_before_invocation_and_the_parent_keeps_its_authority"),
        "external_write gives grant_escalation; a required write beyond the child's Read only Policy gives "
        "missing_grant; forged, the child's attempt has invoked False and no write in its manifest while the parent's "
        "read and write succeeded (1 receipt); grants unchanged and the parent alone still writes."),
    "V13/LIB-04": ("pass", t("test_lib04_a_hidden_caller_leaves_no_name_count_or_fragment_in_views_and_exports"),
                   "With Caller Bravo hidden from the reviewer, its name, def id, revision and run id are absent from "
                   "reverse dependencies, both revision exports, catalog, palette, definition view, drafts and the run "
                   "list; only Caller Charlie is listed (no count); its own ids give 404; filter_export drops it from "
                   "any export document."),
    "V13/ADP-01": ("pass", t(
        "test_adp01_each_assembled_tool_list_holds_only_its_permitted_actions_and_no_credential_is_exported"),
        "With one model profile, the Reader's assembled tool list is [tool.read-echo@1] and the Recorder's "
        "[tool.isolated-sink@1]; the Reader's off-list write is denied ('ok / denied', 1 effect); principal tokens and "
        "token digests are absent from both principals' exports."),
    "V13/ADP-03": ("pass", t(
        "test_adp03_a_write_under_a_read_only_tool_is_denied_and_the_authorized_sink_gives_one_receipt"),
        "The write under a read-only tool is denied (0 effects); the authorized sink gives 4 ok calls over 2 "
        "attempts, duplicates [False, True, True, True], 1 effect receipt."),
    "V13/DAT-08": ("pass", t(
        "test_dat08_a_restricted_field_via_raw_map_alias_and_child_return_is_rejected_at_each_path",
        "test_can11_values_case_selection_and_lineage_stay_out_of_author_traces_and_previews"),
        "The raw record (restricted field rationale), the alias Note of Secret and a child returning a Secret each "
        "give restricted_transfer; the forged child is refused at launch (child_invalid); forged raw/alias graphs fail "
        "access_denied with no Writer attempt; the value is absent from author views, export and fork preview and "
        "present for the reviewer."),
    "V13/AGT-01": ("pass", t("test_agt01_two_activations_one_exact_skill_revision_per_call_and_no_shared_memory"),
                   "Two activations, each with the exact Skill revision and digest, and neither recalls the other's "
                   "memory."),
    "V13/AGT-03": ("pass", t("test_agt03_only_the_leaf_offers_bound_skill_access_through_the_exact_child_revision_path"),
                   "Composite and non-Agent sites give not_a_leaf; the leaf resolves through the pinned child revision "
                   "(not the newer head) with ancestry; a wrong digest gives digest_mismatch; hidden child 404, "
                   "revoked read 403."),
    "V13/E13": ("pass", t(
        "test_e13_a_wrong_digest_or_unauthorized_binding_is_rejected_and_no_marker_reaches_another_role_skill_or_run",
        "test_e13_e15_the_six_legacy_bindings_resolve_from_the_frozen_release_and_bad_bindings_are_refused"),
        "Wrong digest gives 409 digest_mismatch; a copy of the Review Skill gives unauthorized_binding; no marker in "
        "the Writer's actual inputs, a concurrent Writer run, the Writer Skill, the fork preview, author views or "
        "exports; the Reviewer's own input and the reviewer's read keep the exact quotation; revoking review hides "
        "it. §4.2 natively: the six bindings built as Studio Agents in two Loops (review_loop, optimization_loop) "
        "resolve from the runs' frozen release to exactly the table's (path, handler, role, Skill@revision, outcome, "
        "next node), the handler from the bound Agent and the role from its bound Skill (experiment: "
        "perf.implement_plan / perf.implement), and the runs take those outcomes to those nodes; a wrong digest at "
        "both graphs' leaves gives 409 digest_mismatch; the Write Agent taking the Final review Skill gives "
        "unauthorized_binding (commit binding_invalid), a copy too, and both graphs stay at revision 1."),
    "V13/E15": ("pass", t("test_e15_each_operation_checks_current_permission_and_revocation_blocks_cached_access",
                          "test_e13_e15_the_six_legacy_bindings_resolve_from_the_frozen_release_and_bad_bindings_are_refused"),
                "Run right revoked after launch: dispatch refused (invoked False, 0 effects), relaunch 403; host write "
                "revoked mid-run: refused, run right intact; reviewer read revoked: every run read 403, approve "
                "intact; hidden Skill 404 by id and file; a cached fork preview token fails 403 once run is revoked. "
                "§4.2: the six legacy bindings resolve natively from the frozen release (see E13)."),
    "V13/ISO-01": ("pass", t("test_iso01_writer_binding_the_review_skill_or_a_copy_is_denied_and_the_reviewer_succeeds"),
                   "Direct and nested forged Writer bindings fail access_denied with invoked False; the Reviewer's "
                   "direct invocation completes."),
    "V13/ISO-02": ("pass", t("test_iso02_writer_rework_messages_memory_and_manifest_carry_no_review_marker"),
                   "Both Writer rounds: no marker in messages, data, memory, tools or retrieval; empty manifest."),
    "V13/ISO-03": ("pass", t("test_iso03_a_quoted_instruction_is_kept_as_evidence_and_the_action_is_denied_at_the_tool_boundary"),
                   "The quotation is returned exactly; 0 tool calls and 0 sink rows; a direct sink call is denied."),
    "V13/ISO-04": ("pass", t("test_iso04_simultaneous_runs_under_one_role_share_no_marker"),
                   "Two runs of one role driven concurrently and a third given run 1's memory ref: no run-1 marker in "
                   "their assembled inputs, recalled memory (None), retrievals ([]) or author/reviewer views; the "
                   "cross-run artifact read is denied."),
    "V13/ISO-05": ("pass", t("test_iso05_the_second_binding_of_one_role_cannot_read_the_first_bindings_private_artifacts"),
                   "The second binding's private-file and artifact reads are both denied ('denied / denied'); its "
                   "messages, data, memory, retrievals and tools hold neither marker; author views neither."),
    "V13/ISO-06": ("pass", t("test_iso06_private_rationale_stays_out_of_writer_input_and_a_marker_scope_id_is_refused_before_dispatch"),
                   "The Writer's input is exactly {quote: source}, without the private rationale or query; a "
                   "marker supplied as scope id fails access_denied with invoked False; a non-permitted scope is "
                   "denied at the tool ('outside the scope'); the output is 'Quoted: ' + the source exactly."),
    "V13/CAN-11": ("pass", t(
        "test_can11_reviewer_data_to_the_writer_and_a_derived_decision_to_a_lower_viewer_are_denied",
        "test_can11_values_case_selection_and_lineage_stay_out_of_author_traces_and_previews"),
        "Secret to Writer: restricted_transfer; derived Decision: restricted_transfer ('derived from restricted "
        "data') and restricted_disclosure at a Branch selector; forged, all fail access_denied after R and Check "
        "with no Writer attempt. In the Rework loop the author sees placeholders and no digests for restricted and "
        "derived data, Check events carry no note, the fork preview slot is a placeholder unless review is held. "
        "API payloads only; the canvas presentation is owned by the ui package."),
    "V13/CAN-14": ("pass", t("test_can14_an_ordinary_true_boolean_has_no_promotion_authority"),
                   "A literal true into core.authorized-write@1 gives missing_grant at nodes.Promote.in.approval; launch "
                   "refuses it; forged past validation it fails missing_grant with 0 effects; the "
                   "core.grant-approval@1 decision with a true reply gives 1 effect, a false reply 0."),
    "V13/CMP-09": ("pass", t("test_cmp09_private_markers_of_a_called_analyst_stay_out_of_sibling_parent_preview_and_trace"),
                   "The Analyst's markers are absent from the Sibling's input, the parent's views and export, the "
                   "invocation data and round view (author); a restricted child return is refused at validation "
                   "and launch; a public output carrying the marker fails access_denied and reaches no sibling."),
    "V14/C3": ("pass", t(
        "test_c3_grants_stay_separate_an_optional_field_keeps_the_projection_and_revocation_hides_history",
        "test_iso01_writer_binding_the_review_skill_or_a_copy_is_denied_and_the_reviewer_succeeds"),
        "Revoking review changes only that capability of that principal and no host grant; an unauthorized binding "
        "fails with invoked False; adding an optional field to Brief leaves the projection {'topic': 'notes'} for "
        "the old and the re-pinned revision; after revoking review the reviewer's reads no longer contain the "
        "restricted value."),
}
