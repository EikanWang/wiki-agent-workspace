"""Work package c02 (conversion and scoped adoption): the rows it closes, merged by the integrator over trace_map.py."""

T = "tests/backend/test_studio_compose.py::"
E_CONVERT = ("e2e:Agent Studio composition: an Agent leaf is converted on the canvas, its child opens in the same "
             "workspace with the Agent as entry, Undo and Redo restore the node, selection, viewport and wires, and the "
             "call site adopts the next child revision and is rolled back by a new caller revision")

ROWS = {
    "NATIVE/WORKFLOW": ("pass", [T + "test_native_workflow_reuse_two_sites_preview_edit_one_and_refuse_recursion",
                                 T + "test_wfa05_each_site_pins_an_exact_version_choices_are_visible_data_and_another_caller_keeps_its_pin"],
                        "A child W r1 nested at Loop/A and Loop/B of a caller ran as 6 distinct invocations. The binding "
                        "preview of Loop/A against W r2 listed kept ports/routes, the other site (Loop/B r1) and the "
                        "dependency change W r1 -> W r2 and stored nothing; adopting it made caller r2 with Loop/A on W r2 "
                        "and Loop/B on W r1. A draft of W calling the caller was refused with call_cycle at "
                        "nodes.Loop/A.workflow and the path in the message; its freeze returned 422."),
    "V13/WFA-05": ("pass", [T + "test_wfa05_each_site_pins_an_exact_version_choices_are_visible_data_and_another_caller_keeps_its_pin"],
                   "Each call site has its own pin key (nodes.Loop/A.workflow, nodes.Loop/B.workflow) on an exact child "
                   "revision; W r2 used a saved Agent and a newly created one. Input choices of the preview were exactly "
                   "the visible Integer data records of the site; binding to an invisible record gave invisible_data at "
                   "nodes.A.in.width. After adopting at Loop/A only, the unrelated caller kept W r1 at both sites and "
                   "has no new revision."),
    "V13/WFA-06": ("pass", [T + "test_wfa06_a_called_child_has_the_single_agent_request_and_receipt_and_distinct_invocations"],
                   "A Single Agent workflow and C (calling B, which calls W at two sites) were launched with the same "
                   "request keys and got the same receipt, run view and data-version structure. The two calls of W "
                   "were distinct invocations (own run ids, paths C -> C and C -> D) with their own inputs (11,2 / 9,2) "
                   "and outputs (9,2 / 7,2)."),
    "V13/WFA-07": ("pass", [T + "test_wfa07_done_reaches_the_successor_and_an_ambiguous_translation_stays_a_draft"],
                   "After conversion done -> completed, the call's completed return was followed directly by node B "
                   "(result 7,2). A three-outcome leaf was refused with outcome_translation at nodes.A.next (no outcome "
                   "folded into completed). Binding a completed+partial child with only completed routed and asDraft "
                   "kept a draft with route_repair; it could not be frozen and the definition stayed at r1 until "
                   "partial was routed, then froze as r2."),
    "V13/WFA-12": ("pass", [T + "test_wfa12_adopt_at_one_site_then_roll_back_by_a_new_caller_revision"],
                   "W r2 adopted at Loop/A while a debug run held at Loop[2]/A on r1: caller r2 differs only at that "
                   "site; the held run completed with A and B on W r1; a new run used W r2 at A and r1 at B. After an "
                   "unrelated edit (maxIterations 5, r3), rollback made r4 with the edit kept and both sites on W r1; "
                   "the site history read r1:1, r2:2, r3:2, r4:1 and earlier runs still read their revisions."),
    "V13/WFA-13": ("pass", [T + "test_wfa13_every_kind_of_call_cycle_is_refused_at_insertion_import_freeze_and_launch"],
                   "Self-reference, A -> B -> A, an alias loop through X, a cross-revision ancestor (A r2 -> B -> A r1) "
                   "and a cycle on a never-taken Branch route were each refused with one call_cycle error at the call "
                   "site and the path in the message, at validation and freeze; the binding preview refused the same "
                   "insertion; a stored cyclic revision was refused at launch with no run row and no model call; an "
                   "import whose calls form a cycle was refused with the path and stored no project. One workflow "
                   "calling B at two sibling sites ran (7,2)."),
    "V13/WFA-14": ("pass", [T + "test_wfa14_depth_eight_runs_and_nine_is_refused_even_after_a_short_path_ran"],
                   "After the shared child ran through a short path, an 8-level chain completed (9,2) with maximum "
                   "invocation depth 8; the ninth level failed validation and freeze with depth_exceeded, and a stored "
                   "ninth level was refused at launch with the 9-step chain and no model call."),
    "V13/WFA-15": ("pass", [T + "test_wfa15_one_draft_group_replay_conflict_and_no_stale_adoption"],
                   "A conversion interrupted before commit left zero rows; the committed one created exactly one draft "
                   "group (one definition, one revision, one draft); its retry replayed the identical ids; the same key "
                   "with another site returned 409 request_conflict; a conversion read before a concurrent parent save "
                   "returned 409 stale_generation and changed nothing; the independently saved pin was readable in the "
                   "draft and in the revision frozen from it."),
    "V13/NLP-06": ("pass", [T + "test_nlp06_a_three_level_path_resolves_and_each_invalid_draft_fails_before_dispatch"],
                   "A three-level call C -> B -> W resolved at depths 2 and 3 and returned 9,2. Recursion (call_cycle at "
                   "nodes.Back.workflow), hidden state capture (first error at nodes.A.in.width) and a wider grant "
                   "(grant_escalation at allow) each failed validation and freeze with no model call; the earlier run "
                   "kept its invocation bindings."),
    "V13/LIB-01": ("pass", [T + "test_lib01_a_new_skill_revision_changes_no_binding_until_one_caller_adopts_it"],
                   "A Skill shared by two Agents: a saved draft and Skill r2 changed neither Agent's pin or digest. "
                   "Adopting r2 explicitly in the first Agent made its r2 with a new digest; the second Agent kept r1, "
                   "its Skill pin and its digest."),
    "V13/LIB-02": ("pass", [T + "test_lib02_two_previews_race_one_revision_wins_and_the_lost_reply_replays"],
                   "Two previews from the same head (r1): the first commit made exactly one new revision (r2, by the "
                   "actor); the second was refused 409 stale_head naming r2; retrying the winner with its request key "
                   "returned the original receipt (replayed) and the definition still had 2 revisions; a token of "
                   "another preview was refused stale_preview."),
    "V13/ADP-02": ("pass", [T + "test_adp02_a_model_lacking_a_required_capability_is_marked_and_not_activated"],
                   "An Agent needing text: the preview of a model revision offering only structured output marked one "
                   "missing_capability at model with a repair and runnable false; the commit was refused "
                   "binding_invalid with no rows changed and the pin unchanged; the earlier run's model kept seed 5 and "
                   "a new run of the same revision returned the same 7,2."),
    "V13/AGT-02": ("pass", [T + "test_agt02_replacing_a_leaf_with_a_two_return_child_requires_route_repair"],
                   "Replacing a done-only leaf with a completed+partial child: the preview reported route_repair at "
                   "nodes.A.next (unrouted completed, partial; lost done), runnable false; the commit was refused "
                   "binding_invalid with nothing stored; with both returns routed it activated r2. The saved r1 still "
                   "ran (7,2) and kept its leaf pin."),
    "V13/AGT-04": ("pass", [T + "test_agt04_a_restarted_run_resumes_its_pinned_child_and_only_the_selected_site_updates"],
                   "A run held at Loop[2]/A on W r1; W r2 adopted at Loop/B; after a host restart the run resumed and "
                   "completed with both sites on W r1; a run of the new caller revision used W r1 at A and W r2 at B."),
    "V13/VIS-02": ("pass", [T + "test_vis02_a_valid_extraction_keeps_behaviour_and_grants_and_half_a_fork_names_the_boundary"],
                   "Extracting A and B: the preview stored nothing and gave the boundary (entry A, exit End, inputs "
                   "count/small, outputs left/taken, returns completed); the extraction ran with the same outputs and 2 "
                   "model calls. An Agent with a read tool and policy kept agent, allow [read] and tools through the "
                   "extraction. Selecting Fork and A of a Fork-Join gave incomplete_boundary at Fork missing Approve, "
                   "Join, Record with a repair; the commit was refused not_extractable and nothing changed."),
    "V13/CAN-09": ("pass", [T + "test_can09_each_invalid_import_names_its_path_and_a_repair_and_nothing_runs"],
                   "Seven separate imports were each refused 422 with a repair and no row, run or model call: "
                   "unit_mismatch at definitions[Flat].revisions[1].body.nodes.A.in.width (and B), two_producers at "
                   "...data.small, dangling_data at ...nodes.A.in.width, duplicate_key at "
                   "definitions[Looped].revisions[1].body.nodes.Loop.nodes.Empty.next.true, missing_feedback at "
                   "...nodes.Loop.slots.remaining.feedback, cycle and data_cycle under ...body.nodes; the unchanged "
                   "document imported."),
    "V13/CMP-01": ("pass", [T + "test_cmp01_an_exported_nested_graph_imports_with_the_same_graph_boundaries_layout_and_leaf_bindings"],
                   "Three nested workflows (C -> B -> W twice) exported and imported: every revision's body equals the "
                   "export with ids mapped, its layout (nodes, viewport, collapsed) is identical, the interfaces match, "
                   "the imported Agent pins the imported model and Skill (same Skill tree) with the same role and "
                   "authority, and the imported C ran 7,2."),
    "V13/CMP-06": ("pass", [T + "test_cmp06_an_import_that_breaks_a_call_contract_fails_at_the_call_port_or_outcome"],
                   "Imports of a caller were refused at the call: missing_input at nodes.C.in (width), unit_mismatch at "
                   "nodes.C.in.width, an internal value at nodes.C.out.p_left, missing_route at nodes.C.next "
                   "(completed)."),
    "V13/WFA-03": ("pass", [T + "test_wfa03_ids_presence_units_projections_and_consumers_are_kept_and_every_transform_runs_once",
                            T + "test_an_optional_input_reaches_only_optional_ports_and_null_needs_a_nullable_type",
                            T + "test_a_projection_end_returns_each_value_with_its_type_and_refuses_a_conversion"],
                   "Agent M (two named Micros inputs elapsed and budget, an optional nullable note) feeds spent and rest "
                   "to both R and a core.project@1 End. Converting M kept node M, its in/out data ids and the consumers "
                   "R and End; the child's note is {required: false}, every child port is Micros and it returns through "
                   "core.project@1. Before and after, with note absent and with an explicit null: completed with "
                   "spent=30, rest=20, total=50, the same sha256 for m_spent, m_rest and total (one version each), the "
                   "same two Agent request digests, M, R and the child End each ran once. The absent note has no "
                   "version at the child boundary; the null one is one input version with value null, and the two "
                   "requests differ. A required port reading an optional input is optional_input; null for a "
                   "non-nullable type and false for a nullable one are type_mismatch; a projection into Integer is "
                   "unit_mismatch at nodes.End.out.total."),
    "V13/WFA-04": ("pass", [T + "test_wfa04_the_reference_stays_the_wrapper_holds_nothing_and_a_denied_tool_is_never_called",
                            T + "test_call_site_limits_narrow_and_a_secret_resolves_only_for_its_agent"],
                   "Leaf F (Agent with tools signed-echo and read-echo, a read-only policy, secret reference "
                   "STUDIO_TEST_TOKEN, provider.tools@1) with the call-site limit {tools: [signed-echo], maxToolCalls: "
                   "2} and a caller-only PrivateTrace input (visibility reviewer). Converted, the child's first step is "
                   "the same Agent revision (pin nodes.F.handler), the Agent still names the reference, and the child "
                   "has no skill, model, tools, policy, instructions, secrets, trace or limits; the limit stays on the "
                   "caller's call node. Before and after: the signed read returned the HMAC the test computed, the "
                   "audit was [signed-echo ok, read-echo denied], and the read implementation ran 0 times (counter on "
                   "impls.TOOLS). A child limit naming isolated-sink is grant_escalation at nodes.F.limits.tools; a "
                   "valid wider child limit and an unchecked escalating one both still ran with read-echo denied; "
                   "passing the trace to a child that declares it is restricted_transfer; a write tool scope and a "
                   "network policy are grant_escalation. The secret value is in no export, conversion reply, event or "
                   "store dump (the reference is)."),
    "NATIVE/CONVERT": ("pass", [T + "test_native_convert_the_child_keeps_the_leaf_and_runs_equivalently",
                                T + "test_native_convert_a_failed_conversion_leaves_no_partial_change",
                                T + "test_adp02_a_model_lacking_a_required_capability_is_marked_and_not_activated",
                                T + "test_wfa12_adopt_at_one_site_then_roll_back_by_a_new_caller_revision",
                                E_CONVERT],
                       "API: converting leaf A of Counter made child r1 whose entry is A with the same Agent revision "
                       "(no new Agent revision, the same model and Skill pins) and no model request; the call node kept "
                       "id A, its in/out data ids, its position and done -> completed -> B; before and after: (7, 2) "
                       "with 2 model requests each. A conversion failing after the child was written (update_draft "
                       "raising) and a refused one (outcome_translation) left the row counts and the caller draft "
                       "identical. Adopting a model lacking a required capability was refused (missing_capability, "
                       "binding_invalid) with the row counts and the model pin unchanged; the earlier run kept (7, 2). "
                       "Adopting W r2 at Loop/A only left Loop/B on W r1 and a held run on W r1 at both sites; after an "
                       "unrelated edit (maxIterations 5, r3) the rollback was caller r4 with the edit and Loop/A on W r1. "
                       "Browser (Designer): leaf A of Take once (r1: left 2, taken 3) at 120% zoom with a saved literal "
                       "spare; a conversion naming a taken child failed with name_taken and left the catalog and draft "
                       "generation unchanged; after an unsaved edit (spare 2) Convert saved both: A selected, kind "
                       "workflowAgent, completed -> End, zoom 120%, reply.before equal to the stored prior node. Undo: "
                       "A an Agent again with remaining/width wired and done -> End, still selected at 120%, spare 2 "
                       "kept, the saved node equal to reply.before; Redo: the saved call node again. Caller r2 ran "
                       "with the same outcome and values. A call-cycle binding added no caller revision and kept the "
                       "pin on child r1; adopting child r2 (edited in the dock) made caller r3; after an unrelated edit "
                       "(r4) the rollback made r5 pinning child r1 with spare 5, r4 still on r2, and r5 ran as r1."),
    "V13/WFA-01": ("pass", [T + "test_wfa01_conversion_keeps_the_complete_effective_configuration_without_a_model_request",
                            T + "test_native_convert_the_child_keeps_the_leaf_and_runs_equivalently", E_CONVERT],
                   "API: converting Check kept the same Agent revision with the same role, Skill, model, tools "
                   "(read scope), policy and opaque extension in the child's effective configuration; the threshold "
                   "literal 3 stayed the leaf's value in the child and the score became its input (presence bound / "
                   "literal); the caller's effective configuration through the call was the same; the child's draft "
                   "has Check as its entry; no model request was made by the conversion, one by the run. Browser: "
                   "after Convert the Designer's dock showed the child Take child (same workspace, no navigation) "
                   "with its stencil palette (Add Node) and its entry A selected as an Agent; the child revision's "
                   "entry is A with the same Agent and wiring."),
    "V13/WFA-02": ("pass", [T + "test_wfa02_unsaved_edits_survive_the_conversion_and_the_prior_node_is_returned",
                            T + "test_native_convert_a_failed_conversion_leaves_no_partial_change", E_CONVERT],
                   "API: an unsaved edit (B reads large) and the layout with its viewport were saved with the "
                   "conversion (generation + 1); the reply's before is the exact prior node and restoring it gives "
                   "back the edited body; the run gave (5, 4). A failed save left no partial draft or row. Browser: "
                   "the unsaved literal spare 2 survived the conversion, Undo restored the prior node (equal to "
                   "reply.before once saved), its in wires and done -> End, the selection on A and the 120% "
                   "viewport; the failed conversion (name_taken) left the draft generation unchanged."),
}
