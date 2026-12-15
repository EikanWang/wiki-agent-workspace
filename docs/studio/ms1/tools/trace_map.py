"""The U01 trace map: for each of the 228 technical MS1 trace rows, the planned status, what was observed and the
receipts that show it. `assemble.py` turns it into the filled TraceEvidence.csv and its index. A row is written as
`pass` only when every test it cites passed on the frozen candidate (otherwise `assemble.py` records `fail` and the
failing test). `fail` means the candidate does not do what the row expects; `blocked` means the row's oracle needs a
capability the candidate lacks; `unverified` means the generic mechanism exists but no observation on this build
covers every clause of the row. Gap sections are in receipts/known-gaps.md."""

F = "tests/backend/test_studio_flows.py::"
W = "tests/backend/test_studio_wiki.py::"
R = "tests/backend/test_studio_routes.py::"
C = "tests/backend/test_studio_components.py::"
M0 = "tests/backend/test_studio_m0.py::"
G = "tests/backend/test_studio_generality.py::"
E2E_RUN = "e2e:Agent Studio: a workflow drawn from a blank project is frozen, run and stepped in a debug run"
E2E_RESET = "e2e:Agent Studio: a reset asks for the store, empties only that store; a bad principal token is refused"


def t(*names):
    return list(names)


PERF = ("The performance capability pack (P01-P03: profile, measure, rank, guard, merge reconciliation and their "
        "synthetic oracles) is not implemented in this candidate, so no run can produce this observation.")
FIX7 = ("Its oracle is the performance fixtures (the seven-Round optimizer 100 -> 76 -> 69 us, spill checks, sample "
        "and goal comparisons), which need the missing performance pack.")
NL = ("Natural-language intake is not implemented in this candidate: no Interaction Panel (sentence -> typed input "
      "version), no Task Understanding / intake capabilities, no clarification loop over messages. Run inputs are "
      "typed JSON values frozen as input versions.")
SKILLUI = ("The Studio edits a Skill as files of a draft (stored as a skill_packages tree); WAW's Skill package "
           "editor (SkillPackageEditor: export, suggestions, late checks) is not embedded, so its editor-build "
           "checks were not run through the Studio.")

GAP_PERF = ("gaps", "Performance pack")
GAP_NL = ("gaps", "Natural-language intake")
GAP_FIX7 = ("gaps", "Seven-Round diagnostic fixture")
GAP_ISO = ("gaps", "Role isolation and private markers")
GAP_UI = ("gaps", "Canvas and inspector observations")
GAP_DBG = ("gaps", "Debugger panes and historical inspection")
GAP_SKILL = ("gaps", "Skill package editor")
GAP_COMP = ("gaps", "Component adoption and conversion")
GAP_CTRL = ("gaps", "Control-flow cases")
GAP_USAGE = ("gaps", "Usage cases")
GAP_WIKI = ("gaps", "Wiki cases")
GAP_U01 = ("gaps", "U01 freeze")

ROWS = {
    # ------------------------------------------------------------------ MS1-A01 boot and durability (F01, F02)
    "NATIVE/BOOT": ("pass", [("m0", "## F01 bootstrap into an empty directory"), ("m0", "## F01 doctor"),
                             ("m0", "## F01 two initializations"), ("m0", "## F01 the M0 test suite"),
                             ("m0", "## Candidate (separate): stores at migration 007, read only")],
                    "Disposable M0 from reference/baseline/V13/bootstrap.py: 15 generated source files; a second "
                    "bootstrap into the same directory refuses ('Nonempty target. No files written'); doctor ok; two "
                    "inits at schema 2 with one store id; the M0 suite ran 8 tests OK. Separately the candidate's "
                    "three stores report schema 7 (read-only status/doctor; nothing bootstrapped over them)."),
    "NATIVE/DURABLE": ("pass", [("m0", "## F02 key first with 7, then two restarts"),
                                ("m0", "## F02 identical replay returns the same id; reuse with 8 conflicts"),
                                ("m0", "## F02 the browser probe (Playwright, Chromium headless) is visible through the CLI"),
                                ("m0", "## F01 the M0 test suite")],
                       "Key 'first' with 7 gives one run id, result 8 and events queued, completed across two server "
                       "restarts; the identical enqueue returns that id; reuse with 8 fails 'key already used with "
                       "another value'; the browser probe (value 12) shows its run id and `manage.py read` returns 13 "
                       "with two events; the failed-transaction case is test_fault_and_retry (OK)."),
    # ------------------------------------------------------------------ MS1-A02 store, canvas, data, exec (A01-A04, N01)
    "NATIVE/STORE": ("pass", t(C + "test_a01_stale_writer_immutable_records_cross_project_and_identical_digest",
                               C + "test_a01_a_populated_store_initializes_again_with_its_identity_and_content",
                               M0 + "Foundation::test_initialization_and_reentry", R + "test_health_and_stores_create_nothing_until_init"),
                     "Fresh store init (every test) and init again on a populated store keep the store id, schema 7 "
                     "and every revision digest. A stale draft generation is refused 409 stale_generation and changes "
                     "nothing; UPDATE/DELETE of input_version and revision abort; a revision of another project is "
                     "refused (cross_project at fromRevision; launch: invalid_revision at revision; an input version "
                     "of another project: unknown_input_version at inputs.count); freezing identical content "
                     "reopens the same revision and digest (created false)."),
    "NATIVE/CANVAS": ("unverified", [E2E_RUN, GAP_UI],
                      "The Studio canvas is NativeCanvas; the e2e test draws, validates, saves and freezes a workflow "
                      "in a blank project. Reopening an incomplete draft, switching views, keyboard wiring and undo "
                      "with selection were not observed in the Studio on this build (they are NativeCanvas features "
                      "covered by WAW's canvas.spec.ts for the Workflows feature only)."),
    "NATIVE/DATA": ("unverified", [GAP_UI],
                    "Record and collection types are component revisions; extending a record, editing a document and "
                    "an artifact and comparing old projections were not exercised."),
    "NATIVE/EXEC": ("unverified", t(F + "test_a03_one_launch_per_request_id_and_frozen_inputs", GAP_CTRL),
                    "Inputs are frozen input versions before work (a raw value is refused at inputs.count, a missing "
                    "one at inputs.small); one requestId gives one run, a changed body under it 409. Rejection of "
                    "incompatible units and missing sources with a location was not exercised."),
    "NATIVE/WIRE": ("pass", t(F + "test_a04_flat_counter_then_rewire_only_b_width",
                              G + "test_no_scenario_name_in_platform_core", G + "test_the_grep_finds_a_planted_scenario_name"),
                    "Rewiring only B.width (small -> large) in revision 2 gives (5,4); the run of revision 1 still "
                    "reads (7,2) with its revision. The platform core and UI contain no scenario name (grep test, "
                    "which also proves it finds a planted name)."),
    "NATIVE/INPUT": ("fail", [E2E_RUN, F + "test_a03_one_launch_per_request_id_and_frozen_inputs", GAP_NL],
                     "Partly: Run Time is the explicit target, Design Time is visible and disabled (e2e), launch is "
                     "idempotent per requestId and the result is shown. " + NL),
    "V13/UIX-02": ("unverified", [GAP_UI], "The inspector impact view and port-level adoption blocking were not exercised."),
    "V13/DAT-01": ("unverified", [GAP_UI], "Not exercised: new value version without type or graph revision and the Analyst payload."),
    "V13/DAT-02": ("unverified", [GAP_UI], "Not exercised: per-binding projection of an added field (L2)."),
    "V13/DAT-03": ("unverified", [GAP_UI], "Not exercised: unit change blocking an incompatible adoption at its port."),
    "V13/DAT-04": ("unverified", [GAP_UI], "Not exercised: document/artifact/collection survival and non-execution in preview."),
    "V13/DAT-06": ("unverified", [GAP_UI], "native/types.check is reused; zero/false preservation and the distinct diagnostics were not exercised through the Studio."),
    "V13/DAT-07": ("unverified", [GAP_UI], "Not exercised: a collection with pinning, typed projection and no 100-port expansion."),
    "V13/DAT-08": ("unverified", [GAP_ISO], "Not exercised: restricted values kept out of prompts, previews, traces and exports."),
    "V13/VIS-01": ("unverified", [GAP_UI], "Not exercised: multiple readers of one value version and view changes leaving execution unchanged."),
    "V13/VIS-03": ("unverified", [GAP_UI], "Validation blocks freeze while invalid (e2e shows the diagnostics pane); the persist-repair-run-clear sequence was not observed as one case."),
    "V14/A1": ("unverified", t(F + "test_a04_flat_counter_then_rewire_only_b_width", GAP_UI),
               "The leaf is an Agent pinned to a new Skill (front matter: parameters, requires, outputs), model and "
               "the deterministic provider.expr@1; it computes taken/left with outcome done, nonnegative remaining "
               "and positive width enforced (precondition_failed). Ends and pass-through tasks are core "
               "capabilities. Not shown: binding through the ordinary inspector and that the provider sees only "
               "declared inputs."),
    "V14/A2": ("pass", t(F + "test_a04_flat_counter_then_rewire_only_b_width", E2E_RUN),
               "Flat root authored in a blank project with public inputs count=11, small=2, large=4, the same leaf at "
               "A and B, End bound to B.left/B.taken: (7,2). A.taken is an inspectable committed data version "
               "although nothing consumes it. The e2e test draws such a graph on the canvas from a blank project."),
    "V14/A3": ("pass", t(F + "test_a04_flat_counter_then_rewire_only_b_width"),
               "Revision 2 (only B.width -> large) gives (5,4); reopening the first run gives (7,2) with revision 1; "
               "a draft from revision 1 has B.width = small; both releases pin identical Agent, Skill, model and "
               "capability (provider) digests; only the workflow differs."),
    "NL/RT-01": ("fail", [GAP_NL], NL),
    "NL/RT-02": ("fail", [GAP_NL], NL),
    "NL/RT-03": ("fail", [GAP_NL], NL),
    "NL/RT-04": ("fail", [GAP_NL], NL),
    # ------------------------------------------------------------------ MS1-A03 composition and control (C01-C04)
    "NATIVE/AGENT": ("pass", t(F + "test_c01_a_cycle_and_a_missing_child_are_refused",
                               F + "test_c01_two_callers_share_one_definition_with_distinct_invocations"),
                     "A missing child is a missing_pin diagnostic; editing B to call A (A -> B -> A) is a call_cycle "
                     "diagnostic and freeze is refused. Two call sites share one child revision with six distinct "
                     "invocations and different input digests."),
    "NATIVE/WORKFLOW": ("unverified", t(F + "test_c04_nested_local_loops_start_at_round_one", GAP_COMP),
                        "A reusable child is nested at two sites (distinct invocations). Binding preview and editing "
                        "one site were not exercised; recursion is refused (see NATIVE/AGENT)."),
    "NATIVE/CONVERT": ("fail", [GAP_COMP], "Converting an Agent leaf into a child workflow (adopt, roll back, undo/redo) is not implemented."),
    "NATIVE/CONTROL": ("unverified", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval", GAP_CTRL),
                       "Join waits for the waiting arm and fires once; duplicate replies resume nothing. Both decision "
                       "cases, missing inputs and unbounded-cycle rejection were not exercised as one case."),
    "NATIVE/LOOP": ("unverified", t(F + "test_c03_loop_rounds_and_budget_partial", F + "test_d03_one_transient_fault_retries_the_same_operation", GAP_CTRL),
                    "Carried slot versions per Round are committed data versions; a transient retry keeps one "
                    "operation. Requested vs effective route at a denied repeat is not shown."),
    "NATIVE/NEST": ("unverified", t(F + "test_c04_nested_local_loops_start_at_round_one", F + "test_c04_a_refusal_follows_its_route_and_performs_no_protected_action", GAP_CTRL),
                    "Each inner call starts at local Round 1; each inner result belongs to one caller and one parent "
                    "Round; refusal and approval take different authored routes. Import round trip and atomic "
                    "rejection of unauthorized dependencies were not exercised."),
    "V13/WFA-01": ("fail", [GAP_COMP], "Opening an Agent leaf as a child workflow (conversion) is not implemented."),
    "V13/WFA-02": ("fail", [GAP_COMP], "Conversion round trip with undo is not implemented."),
    "V13/WFA-03": ("fail", [GAP_COMP], "Conversion transforms are not implemented."),
    "V13/WFA-04": ("fail", [GAP_COMP], "Conversion wrapper authority checks are not implemented."),
    "V13/WFA-05": ("unverified", t(F + "test_c01_two_callers_share_one_definition_with_distinct_invocations", GAP_COMP),
                   "Each call site has its own invocation and pins an exact child revision; adoption across callers was not exercised."),
    "V13/WFA-06": ("unverified", t(F + "test_c01_two_callers_share_one_definition_with_distinct_invocations", GAP_COMP),
                   "Each call gets a distinct invocation, inputs and trace path; comparison with the Single Agent receipt structure was not made."),
    "V13/WFA-07": ("fail", [GAP_COMP], "Outcome mapping repair during adoption is not implemented."),
    "V13/WFA-08": ("unverified", [GAP_CTRL], "Branch/Merge come from native/runtime; not exercised in the Studio."),
    "V13/WFA-09": ("unverified", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval", GAP_CTRL),
                   "Join produces one result after both arms; group fencing on failure was not exercised."),
    "V13/WFA-10": ("unverified", t(F + "test_d03_one_transient_fault_retries_the_same_operation", GAP_CTRL),
                   "A retry keeps the operation and input digest (next attempt only); parent numbering with a fresh local Round was not shown."),
    "V13/WFA-11": ("unverified", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval", F + "test_c04_a_refusal_follows_its_route_and_performs_no_protected_action", F + "test_c04_the_reviewer_may_approve_and_an_answer_survives_restart", GAP_CTRL),
                   "Only an approve-capable principal's decision resumes, once (replay, second approval 409, duplicate event no resume); refusal follows its route with no effect. Expiry and 'continue cannot approve' were not exercised."),
    "V13/WFA-12": ("fail", [GAP_COMP], "Per-site adoption with rollback by a new parent revision is not implemented."),
    "V13/WFA-13": ("unverified", [GAP_COMP], "Equivalent invalid paths across insertion, import, freeze and launch were not exercised."),
    "V13/WFA-14": ("unverified", [GAP_CTRL], "The engine's depth limit (8) is reused (WAW workflows tests); not exercised through a Studio release."),
    "V13/WFA-15": ("fail", [GAP_COMP], "Draft groups for adoption are not implemented."),
    "V13/UIX-01": ("unverified", [GAP_UI], "Not exercised: four public Data nodes, export of routes and slots on one canvas."),
    "V13/UIX-03": ("unverified", [GAP_UI], "Not exercised: viewport/layout/focus preservation when opening a child."),
    "V13/NLP-01": ("blocked", t(F + "test_c04_nested_local_loops_start_at_round_one", GAP_FIX7),
                   "Generic part observed: distinct invocations, local Rounds start at 1. " + FIX7),
    "V13/NLP-03": ("blocked", [GAP_FIX7], FIX7),
    "V13/NLP-05": ("blocked", t(F + "test_c04_an_exhausted_local_budget_returns_partial", GAP_FIX7),
                   "Generic part observed: an exhausted local budget returns partial budget_exhausted. " + FIX7),
    "V13/NLP-06": ("unverified", t(F + "test_c01_a_cycle_and_a_missing_child_are_refused", GAP_COMP),
                   "Invalid drafts fail before dispatch with a location (missing_pin, call_cycle); multi-level resolution was not exercised."),
    "V13/COM-01": ("unverified", t(F + "test_c01_two_callers_share_one_definition_with_distinct_invocations", GAP_ISO),
                   "Distinct invocation ids and input digests per call; sibling data access was not tested."),
    "V13/COM-02": ("unverified", [GAP_ISO], "Not exercised: a call denied before invocation with parent authority intact."),
    "V13/LIB-01": ("fail", [GAP_COMP], "Explicit adoption of a new child revision per caller is not implemented."),
    "V13/LIB-02": ("fail", [GAP_COMP], "Adoption previews and their receipts are not implemented."),
    "V13/AGT-01": ("unverified", t(F + "test_a04_flat_counter_then_rewire_only_b_width", GAP_ISO),
                   "Two sites are two activations of one Agent revision pinning one Skill revision; private memory is not modelled and was not tested."),
    "V13/AGT-02": ("unverified", [GAP_COMP], "Not exercised: route repair before activation."),
    "V13/AGT-03": ("unverified", [GAP_ISO], "Not exercised: Skill access only at the leaf with ancestry checks."),
    "V13/AGT-04": ("unverified", [GAP_COMP], "Runs pin their release; per-site dependency update was not exercised."),
    "V13/VIS-02": ("fail", [GAP_COMP], "Extraction of a subgraph into a child workflow is not implemented."),
    "V14/B1": ("pass", t(F + "test_c03_loop_rounds_and_budget_partial"),
               "Loop with limit 4 over A and B, slot remaining from count, feedback B.left, Decision B.left == 0 and "
               "Branch: completed/empty with (0,1) after 3 Rounds; the limit-2 revision gives partial/"
               "budget_exhausted (3,2) and no third Round."),
    "V14/C1": ("unverified", t(F + "test_c04_nested_local_loops_start_at_round_one", F + "test_c04_an_exhausted_local_budget_returns_partial"),
               "Both outer sites reuse the enclosing workflow; each of the four calls starts at local Round 1 and "
               "exits at local Round 2; an exhausted local budget is partial; inner results map to one caller and "
               "Round. The outer B.left values 3 then 0 and reopening a predecessor revision were not asserted."),
    "V14/C2": ("pass", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval",
                         F + "test_c04_a_refusal_follows_its_route_and_performs_no_protected_action"),
               "While Approve waits, arm A completes and Join has not run; one approval completes (9,2) with one "
               "sink record; a replay and a duplicate event give no second continuation; a refusal follows its "
               "route and writes nothing."),
    "V13/CAN-04": ("unverified", [GAP_CTRL], "Not exercised as specified."),
    "V13/CAN-05": ("unverified", [GAP_CTRL], "Not exercised: inactive consumer and unreachable input diagnostics."),
    "V13/CAN-06": ("unverified", [GAP_CTRL], "Not exercised: one task and one Merge per run."),
    "V13/CAN-07": ("unverified", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval", GAP_CTRL),
                   "One Join after both arms; the failed-arm repeat was not exercised."),
    "V13/CAN-08": ("unverified", [GAP_UI], "Not exercised: layout-only change keeping the executable revision."),
    "V13/CAN-09": ("unverified", [GAP_COMP], "Not exercised: import diagnostics with repairs."),
    "V13/CAN-10": ("blocked", [GAP_FIX7], FIX7),
    "V13/CAN-11": ("unverified", [GAP_ISO], "Not exercised: denied transfers and lineage."),
    "V13/CAN-14": ("unverified", t(W + "test_w03_a_denied_source_capability_fails_with_access_denied", GAP_ISO),
                   "A tool call without a grant fails at dispatch (access_denied, audited); rejection at validation was not exercised."),
    "V13/CMP-01": ("unverified", [GAP_COMP], "Not exercised: export/import round trip of a nested graph with layout."),
    "V13/CMP-02": ("blocked", [GAP_FIX7], FIX7),
    "V13/CMP-03": ("blocked", [GAP_FIX7], FIX7),
    "V13/CMP-04": ("blocked", [GAP_FIX7], FIX7),
    "V13/CMP-05": ("unverified", t(F + "test_c01_a_cycle_and_a_missing_child_are_refused", F + "test_c01_two_callers_share_one_definition_with_distinct_invocations"),
                   "A cycle is refused (call_cycle at nodes, naming the definition and revision) and siblings have separate invocations; the full cycle path is not asserted."),
    "V13/CMP-06": ("unverified", [GAP_COMP], "Not exercised: import failures at call ports/outcomes."),
    "V13/CMP-07": ("unverified", t(F + "test_recovery_a_restart_mid_loop_continues_from_the_checkpoint"), "Recovery reuses invocations (no node of any Round ran twice); the exact CMP-07 case was not exercised."),
    "V13/CMP-08": ("unverified", t(F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval"), "The other arm advances and Join fires once; a Wait inside a child was not exercised."),
    "V13/CMP-09": ("unverified", [GAP_ISO], "Not exercised: markers across sibling/parent/preview."),
    "V13/CMP-10": ("unverified", t(F + "test_a04_flat_counter_then_rewire_only_b_width"), "Old runs keep their release (original bytes); a new caller of a new child revision was not exercised."),
    "V13/CMP-11": ("unverified", [GAP_CTRL], "Not exercised: excess depth before launch and effect_unknown propagation."),
    "V14/C3": ("unverified", [GAP_ISO], "Grants are per project and capability; unauthorized binding before invocation and revocation of history were not exercised."),
    "V14/C4": ("unverified", t(F + "test_recovery_a_restart_mid_loop_continues_from_the_checkpoint", F + "test_events_page_by_one_without_partial_commits"),
               "A restart mid-loop continues with no node repeated; events page without partial commits. Child/output/continuation duplication under every failure point was not exercised."),
    # ------------------------------------------------------------------ MS1-A04 intake (N02-N04)
    "NATIVE/INTENT": ("fail", [GAP_NL], NL),
    "NATIVE/CLARIFY": ("fail", [GAP_NL], NL),
    "NATIVE/INTAKE": ("fail", [GAP_NL], NL),
    **{f"NL/RT-{n:02d}": ("fail", [GAP_NL], NL) for n in range(5, 17)},
    # ------------------------------------------------------------------ MS1-A05 debugger (D01-D03)
    "NATIVE/RECOVER": ("unverified", t(F + "test_recovery_an_interrupted_launch_starts_once", F + "test_recovery_a_restart_mid_loop_continues_from_the_checkpoint", R + "test_restart_resumes_a_waiting_run"),
                       "An interrupted launch starts once after restart and a replayed launch returns its id; a mid-loop restart repeats no node; a waiting run resumes after restart. Stale attempts committing and the full Runtime fault list were not exercised."),
    "NATIVE/INSPECT": ("unverified", t(F + "test_h01_a_round_is_read_as_it_was_committed", GAP_DBG),
                       "A Round view shows each input with its producer (slot); cut selection across computation and control and watches were not exercised."),
    "NATIVE/STEP": ("unverified", t(F + "test_d03_step_holds_again_before_the_next_activation", F + "test_d03_breakpoint_at_one_call_site_and_failed_assertion", GAP_DBG),
                    "Step holds before the next activation, continue and stale commands are handled, a rule at one call site leaves the other untouched; step into/over/out, pin, compare and return to draft are not implemented."),
    "NATIVE/ASSERT": ("unverified", t(F + "test_d03_breakpoint_at_one_call_site_and_failed_assertion", F + "test_c03_loop_rounds_and_budget_partial", W + "test_w03_a_denied_source_capability_fails_with_access_denied", GAP_ISO),
                      "A at outer Round 2 is held with inputs (7,2), the committed 5 fails left >= 6, the run returns (0,1) with the failed verdict, limit 2 gives partial (3,2); an ungranted tool is denied. Copied Skill marker and forbidden field were not tested."),
    "V13/UIX-04": ("unverified", [GAP_DBG], "Not exercised: pinned-cut panes and live return."),
    "V13/NLP-02": ("blocked", [GAP_FIX7], FIX7),
    "V13/NLP-04": ("blocked", [GAP_FIX7], FIX7),
    "V13/TXN-01": ("unverified", [GAP_CTRL], "Engine transitions are atomic (WAW engine tests); the TXN-01 case was not exercised in the Studio."),
    "V13/TXN-02": ("unverified", [GAP_CTRL], "Not exercised in the Studio."),
    "V13/TXN-03": ("blocked", [GAP_FIX7], FIX7),
    "V13/TXN-04": ("unverified", [GAP_CTRL], "Not exercised in the Studio."),
    "V13/BRK-01": ("unverified", t(F + "test_d03_breakpoint_at_one_call_site_and_failed_assertion"), "The before breakpoint holds once at Loop[2]/A before dispatch; per-attempt retry policy was not exercised."),
    "V13/BRK-02": ("blocked", [GAP_FIX7], FIX7),
    "V13/BRK-03": ("unverified", [GAP_DBG], "Not exercised: Workbench §3 boundaries and Waits under a hold."),
    "V13/BRK-04": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/BRK-05": ("unverified", [GAP_DBG], "Not exercised: scope labels and global hold."),
    "V13/OBS-01": ("blocked", [GAP_FIX7], FIX7),
    "V13/OBS-02": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/OBS-03": ("blocked", [GAP_PERF], PERF),
    **{f"V13/TRC-{n:02d}": ("blocked", [GAP_FIX7], FIX7) for n in (1, 2, 3, 4, 5, 6, 7)},
    "V13/TRC-08": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/TRC-09": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/TRC-10": ("unverified", [GAP_DBG], "Not exercised: run comparison."),
    "V13/TRC-11": ("unverified", [GAP_ISO], "Not exercised."),
    "V13/AST-01": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/AST-02": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/AST-03": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/AST-04": ("unverified", [GAP_DBG], "Not exercised."),
    "V14/B2": ("unverified", t(F + "test_d03_breakpoint_at_one_call_site_and_failed_assertion", F + "test_c03_loop_rounds_and_budget_partial", F + "test_h01_a_round_is_read_as_it_was_committed", GAP_DBG),
               "Break before A only at Loop[2]/A sees (7,2); the after-assertion left >= 6 fails on 5; B triggers nothing (one gate); continue gives (0,1) with a failed verdict; the limit-2 revision gives partial (3,2). The chain back to Round 1 B's sealed child result and a pinned cut without later outputs were not shown."),
    "V14/B3": ("pass", t(F + "test_d03_one_transient_fault_retries_the_same_operation", F + "test_d03_a_permanent_failure_is_never_retried", F + "test_d03_a_precondition_failure_is_terminal"),
               "Debug run of the four-Round revision without the failing rule, both sites on one W revision, one "
               "transient fault injected at Loop[2]/A by the test-only fault hook: attempts 1 transient, 2 succeeded "
               "on the same operation with the same inputs digest, one retry event, exactly three outer Rounds, "
               "(0,1). A permanent failure is attempted once (failed/provider_failed)."),
    # ------------------------------------------------------------------ MS1-A06 providers and Wiki (B01, W01-W03)
    "NATIVE/PROVIDERS": ("unverified", t(R + "test_packs_and_a_project_source_collection_through_the_routes", "tests/backend/test_studio_cli.py::test_operator_installs_a_pack_and_sources_into_a_named_store"),
                         "Packs install typed descriptors (capability rows immutable by trigger); no pack holds a graph or role wiring; the only write capability is the isolated sink. That an unimplemented handler cannot run was not exercised."),
    "NATIVE/SOURCES": ("unverified", t(W + "test_w01_w02_r2_correction_reopens_both_claims_and_cites_the_current_revisions", W + "test_w01_a_missing_verdict_or_borrowed_read_fails_closed_before_writer", GAP_WIKI),
                       "Every source read is audited and only current revisions are cited; a missing verdict and a borrowed read fail invalid_output before Write. That the Writer sees only eligible evidence was not asserted on its actual inputs."),
    "NATIVE/CLAIMS": ("unverified", t(W + "test_w01_w02_r2_correction_reopens_both_claims_and_cites_the_current_revisions", GAP_WIKI),
                      "After the correction C7 and C9 reopen; Round 2 cites C7 E12@2 and C9 E14@1 and approves; E12@1 is not in the document. A late approval was not tested."),
    "NATIVE/REPAIR": ("unverified", t(W + "test_w03_writer_only_repair_skips_research", W + "test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only", W + "test_w03_a_denied_source_capability_fails_with_access_denied", W + "test_w03_a_capped_repeat_yields_partial_budget_exhausted", GAP_WIKI),
                      "Writer-only repair skips research; two unchanged searches end at Round 4 with C7 only; denial fails access_denied; a capped repeat is partial budget_exhausted; citations trace to versioned sources. Mixed findings routed to Researcher first and isolation re-tests were not exercised."),
    "V13/INT-01": ("unverified", [GAP_WIKI], "Not exercised as a single case."),
    "V13/WIKI-01": ("unverified", t(W + "test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only"),
                    "Ends partial at Round 4 with C7 (E12@2) only, Q2 unresolved, no C9; Search/Check 4, Write/Review 2; progress [0,0,1,2]. 'Iteration 2 approves C7 alone' is not asserted."),
    "V13/WIKI-02": ("unverified", [GAP_WIKI], "Not exercised: late approval after invalidation."),
    "V13/WIKI-03": ("unverified", [GAP_WIKI], "Not exercised: research first with a preserved writing finding."),
    "V13/WIKI-04": ("unverified", [GAP_WIKI], "Not exercised."),
    "V13/WIKI-05": ("pass", t(W + "test_w03_wiki01_unchanged_searches_end_at_round_4_with_c7_only", W + "test_w01_a_missing_verdict_or_borrowed_read_fails_closed_before_writer"),
                    "The unchanged-comparison counter reaches two ([0,0,1,2]); a run whose assessment omits a source decision fails invalid_output and Write never runs."),
    "V13/WIKI-06": ("pass", t(W + "test_w01_a_missing_verdict_or_borrowed_read_fails_closed_before_writer", W + "test_w01_w02_r2_correction_reopens_both_claims_and_cites_the_current_revisions"),
                    "Both faults (omitted decision, borrowed read) fail invalid_output before Write; correct independent reads of the current batch pass (the correction run approves)."),
    "V13/WIKI-07": ("unverified", [GAP_WIKI], "Not exercised: C11/C20 and draft cycles."),
    # ------------------------------------------------------------------ MS1-A07 performance (P01-P03)
    "NATIVE/MEASURE": ("fail", [GAP_PERF], PERF),
    "NATIVE/RANK": ("fail", [GAP_PERF], PERF),
    "NATIVE/GUARD": ("fail", [GAP_PERF], PERF),
    **{f"V13/PERF-{n:02d}": ("fail", [GAP_PERF], PERF) for n in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 13)},
    # ------------------------------------------------------------------ MS1-A08 language and freeze (N05, U01)
    "NATIVE/LANG": ("fail", [GAP_NL, GAP_PERF], NL + " " + PERF),
    "NL/RT-17": ("fail", [GAP_NL], NL),
    "NL/RT-18": ("fail", [GAP_NL, GAP_PERF], NL + " " + PERF),
    "NL/RT-19": ("fail", [GAP_NL, GAP_PERF], NL + " " + PERF),
    "NL/RT-20": ("fail", [GAP_NL], NL),
    "NATIVE/FREEZE": ("pass", [("manifests", ""), ("m0", "## Candidate (separate): stores at migration 007, read only"),
                               ("firstrun", "## Candidate build and stores"), ("firstrun", "## Wiki evidence review"),
                               ("firstrun", "## Performance optimizer"),
                               ("firstrun", "## Author stores after the first run"),
                               "tests/backend/test_studio_perf_rounds.py::test_seven_rounds_130_to_69_with_a_retried_check_and_a_retained_failed_assertion"],
                      "One frozen build and catalog (manifests attached) built from a clean commit; the candidate's "
                      "stores author-wiki and author-perf (core and every pack, no project) and a separate diagnostic "
                      "store, fresh ids, prepared outside every technical test; the Studio and workflow regression "
                      "suites and every Studio browser spec ran on this build (JUnit receipts), RT-01..RT-20 and the "
                      "seven-Round fork fixture among them; the first-run record (receipts/first-run.txt) drew, froze "
                      "and ran the evidence review and the optimizer through the running candidate's HTTP API in its "
                      "diagnostic store to their oracles (C7@E12@2 / C9@E14@1; 100 to 76 to 69 us, two promotions), "
                      "leaving both author stores without projects; the candidate-only check output is "
                      "receipts/checker-output.txt. Assembled as pass only when every other technical row passes and "
                      "no test of either suite failed."),
    # ------------------------------------------------------------------ MS1-A11 components (K01)
    "NATIVE/CATALOG": ("unverified", t(R + "test_the_canvas_source_palette_check_definition_and_invocations"),
                       "Archive and reverse dependencies exist (service/routes); restricted history and hidden callers were not exercised."),
    "NATIVE/MODEL": ("unverified", t(F + "test_d03_a_permanent_failure_is_never_retried"),
                     "A Model revision pins provider settings; rejection of an unsupported option and the isolated check were not asserted."),
    "NATIVE/TOOL": ("unverified", t(W + "test_w03_a_denied_source_capability_fails_with_access_denied", F + "test_c04_the_other_arm_completes_and_join_waits_for_the_approval"),
                    "A denied tool action dispatches nothing (access_denied, audited) and the only write lands in the isolated sink; saving a Tool with typed ports and running its permitted test were not exercised."),
    "NATIVE/POLICY": ("unverified", [GAP_ISO], "The three local policy trials of section 3 were not run."),
    "V13/LIB-03": ("unverified", t(F + "test_c01_a_cycle_and_a_missing_child_are_refused"), "A missing pin is an explicit missing_pin diagnostic; historical resolution under authorization was not exercised."),
    "V13/LIB-04": ("unverified", [GAP_ISO], "Not exercised: hidden callers absent from views and exports."),
    "V13/ADP-01": ("unverified", [GAP_ISO], "Tool lists are built from grants (release.agent_grants); the assembled list and export were not inspected."),
    "V13/ADP-02": ("unverified", [GAP_COMP], "Not exercised."),
    "V13/ADP-03": ("unverified", [GAP_ISO], "Not exercised."),
    # ------------------------------------------------------------------ MS1-A12 Skills and isolation (K02, D03)
    "NATIVE/SKILL": ("unverified", t(C + "test_k02_e25_the_byte_vector_through_a_studio_skill_draft", R + "test_check_diagnoses_a_skill_file_set_without_storing_it", GAP_SKILL),
                     "E25 passes through a Studio Skill draft and Skill diagnostics are reported without storing. " + SKILLUI),
    "NATIVE/ISOLATE": ("unverified", t(W + "test_w03_a_denied_source_capability_fails_with_access_denied", GAP_ISO), "A forbidden tool is denied; private markers, denied Skills, revocation and concurrent roles were not exercised."),
    "V13/E01": ("unverified", [GAP_SKILL], SKILLUI),
    "V13/E02": ("unverified", t(R + "test_check_diagnoses_a_skill_file_set_without_storing_it", GAP_SKILL), "Skill diagnostics (YAML, missing resource) are reported with locations. " + SKILLUI),
    "V13/E03": ("unverified", [GAP_SKILL], "Draft saves are generation-checked (stale_generation). " + SKILLUI),
    "V13/E04": ("unverified", [GAP_SKILL], SKILLUI),
    "V13/E05": ("unverified", [GAP_SKILL], SKILLUI),
    "V13/E25": ("pass", t(C + "test_k02_e25_the_byte_vector_through_a_studio_skill_draft"),
                "A Studio Skill draft with SKILL.md (69 bytes, sha256 861cd540...) and assets/x.bin (00 ff) frozen as "
                "revision 1; a draft from it replaces bytes 61-66 'draft' by 'final' and freezes revision 2 "
                "(69 bytes, 1adc2b4d...); x.bin keeps 00 ff, both executable flags false, revision 1 still names the "
                "original bytes."),
    "V13/E13": ("unverified", [GAP_ISO], "Not exercised."),
    "V13/E15": ("unverified", [GAP_ISO], "Not exercised."),
    **{f"V13/ISO-{n:02d}": ("unverified", [GAP_ISO], "Not exercised.") for n in range(1, 7)},
    # ------------------------------------------------------------------ MS1-A13 usage (T01)
    "NATIVE/USAGE": ("unverified", t(F + "test_t01_absent_usage_is_not_zero_and_reports_are_counted_once", F + "test_t01_usage_modes", GAP_USAGE),
                     "Absent usage has total null (not 0) with absent counts; partial coverage shows 0/2; two cumulative reports count once. Retries with mixed reports and refusal of hard token limits were not exercised."),
    "V13/USG-01": ("unverified", t(F + "test_t01_usage_modes"), "Absent tokens give total null; host calls, duration and outputs remain available in the attempt list (durationMs), not asserted."),
    "V13/USG-02": ("unverified", [GAP_USAGE], "The 6/10 and 8,000 fixture was not run."),
    "V13/USG-03": ("unverified", [GAP_USAGE], "Estimates are not implemented."),
    "V13/USG-04": ("unverified", t(F + "test_t01_usage_modes"), "Cumulative reports count once (observed with the test provider's values, not the fixture's 30)."),
    "V13/USG-05": ("unverified", [GAP_USAGE], "Not exercised."),
    "V13/USG-06": ("unverified", [GAP_USAGE], "Not exercised."),
    "V13/USG-09": ("fail", [GAP_USAGE], "Refusing an unenforceable hard token limit at launch is not implemented (only activation budgets exist)."),
    # ------------------------------------------------------------------ MS1-A14 historical fork (H01)
    "NATIVE/FORK": ("blocked", t(F + "test_h01_fork_a_recorded_round_with_an_override", GAP_FIX7),
                    "Generic fork observed: from Round 2 with an override, no new work before the boundary, one launch per token/requestId, the parent unchanged. " + FIX7),
    "NATIVE/LEDGER": ("unverified", t(F + "test_h01_fork_a_recorded_round_with_an_override", F + "test_h01_a_round_is_read_as_it_was_committed"),
                      "Reading a Round spends nothing; a fork from Round 2 records only Rounds 2-3 as new work (2 attempts). The R6 case needs the seven-Round fixture."),
    "V13/BRK-06": ("unverified", t(F + "test_h01_fork_a_recorded_round_with_an_override", GAP_DBG), "Historical reads make no calls; one child run per fork with a fresh suffix; historical stepping is not implemented."),
    "V13/USG-07": ("unverified", t(F + "test_h01_fork_a_recorded_round_with_an_override", GAP_USAGE), "Fork usage counts only executed attempts; inherited amounts are not displayed separately."),
    "V13/DAT-05": ("unverified", [GAP_FIX7], "Not exercised."),
    **{f"V13/DBG-{n:02d}": ("blocked", [GAP_FIX7], FIX7) for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)},
    "V13/DBG-14": ("unverified", t(F + "test_h01_fork_a_recorded_round_with_an_override"), "The same token and requestId return one fork run; reusing the token under another requestId is refused 409. A mutated body under the same requestId was not tested."),
    "V13/DBG-15": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-16": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-17": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-18": ("unverified", [GAP_ISO], "Not exercised."),
    "V13/DBG-19": ("unverified", t(F + "test_h01_fork_a_recorded_round_with_an_override"), "An override of the wrong type (422) or of an unknown slot is refused before scheduling; 'no state change' was not asserted."),
    "V13/DBG-25": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-26": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-29": ("unverified", [GAP_DBG], "Not exercised."),
    "V13/DBG-30": ("unverified", [GAP_DBG], "Not exercised."),
}

# The work-package maps close rows over the base entries above; a row belongs to at most one package.
_OWNER: dict[str, str] = {}
for _wp in ("flow", "c02", "perf", "dbg", "nl", "iso", "ui"):
    for _row, _entry in __import__("trace_map_" + _wp).ROWS.items():
        if _row in _OWNER:
            raise SystemExit(f"{_row} is claimed by both {_OWNER[_row]} and {_wp}")
        _OWNER[_row] = _wp
        ROWS[_row] = _entry
