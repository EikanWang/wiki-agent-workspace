"""Work package "ui" (Agent Studio MS1): the rows its tests close, merged by the integrator over trace_map.py.
Each row cites the browser tests (tests/frontend/agentstudio*.spec.ts, run on the Studio build) and the backend tests
(tests/backend/test_studio_editors.py) whose assertions are the row's oracle. Rows of this package that stay open
are listed in the package report, not here."""

ED = "tests/backend/test_studio_editors.py::"
F = "tests/backend/test_studio_flows.py::"
C = "tests/backend/test_studio_components.py::"
R = "tests/backend/test_studio_routes.py::"

D_DRAFT = ("e2e:Agent Studio Designer: an incomplete draft is saved and reopened, blocked from running, completed by "
           "keyboard, frozen and run on the same canvas")
D_SHARED = ("e2e:Agent Studio Designer: one shared value feeds two readers in every view; a disconnected reader "
            "blocks; layout-only changes keep the revision; the workspace is restored on return")
D_A1 = ("e2e:Agent Studio Designer: A1 — a placed leaf Agent shows its exact pins in the inspector; a new Skill, Role "
        "and Model are bound through Open bound component and pinned at the site; the run takes 3 and leaves 2 with "
        "outcome done")
E_MODEL = ("e2e:Agent Studio editors: a Model pins the adapter's settings, an unsupported option is refused at its "
           "field, and the isolated prompt test calls the adapter once and records nothing")
E_TOOL = ("e2e:Agent Studio editors: a Tool pins a registered operation with typed ports, a denied write dispatches "
          "nothing, a permitted test reaches only the isolated sink; a Policy shows each rule beside its effective "
          "result")
E_TYPE = ("e2e:Agent Studio editors: a Type is one draft in form, table and raw views; its sample keeps zero and "
          "false, and null, absence and duplicate keys get distinct diagnostics")
E_AGENT = ("e2e:Agent Studio editors: an Agent binds its typed ports, an outcome, a new Skill, Model, Role and Policy "
           "in its own form; a missing outcome blocks the freeze")
S_15 = ("e2e:Agent Studio Skills: E01 and E05 — an imported package exported untouched keeps every byte and flag; one "
        "edit changes only its range; asset and mode changes each invalidate the check, late results stay with their "
        "snapshot, the original pin is kept")
S_23 = ("e2e:Agent Studio Skills: E02 and E03 — a YAML error and a missing resource survive save and reopen and block "
        "export and adoption until repaired; one save wins per token, the other author keeps the buffer and reloads or "
        "saves separately; Undo restores the last edit")
S_4 = ("e2e:Agent Studio Skills: E04 — an unsafe import fails before any draft is made or anything is written outside "
       "its target; the preview runs no script and makes no network request")

DA = "tests/backend/test_studio_data.py::"
CA = "tests/backend/test_studio_catalog.py::"
ISO = "tests/backend/test_studio_isolation.py::"
D_DATA1 = ("e2e:Agent Studio data: DAT-01, DAT-04 and NATIVE/DATA — a row appended, a map entry, a document and an "
           "attachment become new value versions that survive a reload; the preview runs nothing and the Analyst still "
           "receives expected A")
D_DATA2 = ("e2e:Agent Studio data: DAT-02, DAT-03 and UIX-02 — a reviewed projection change gives only its binding L2 in "
           "selection order; the inspector shows a type's impact, an optional field is adopted, a unit change is blocked "
           "at the port and the old run and the other site stay unchanged")
D_DATA7 = ("e2e:Agent Studio data: DAT-07 — one collection of 100 rows stays one data node on one port; pinning a row is "
           "layout only; exposing it adds one typed projection task as a new revision and the run reads that row")
K_LIB3 = ("e2e:Agent Studio catalog: LIB-03 — an archived pin reopens its run exactly; with its bytes gone the pin says "
          "missing_pin, nothing newer is substituted and no run starts; the same bytes resolve it again")
K_CAT = ("e2e:Agent Studio catalog: NATIVE/CATALOG — a Skill's reverse dependencies are its callers; archived, it leaves "
         "the default list and still realises its run; a caller hidden from the reviewer leaves no name, id or count")
U_CTRL = ("e2e:Agent Studio controls: UIX-01 — from blank, two inputs and two outputs, a Decision, Branch, Merge and a "
          "Loop with feedback; the reopened revision keeps four separate bound public data nodes, routes and slots "
          "survive export, it validates and runs on one canvas, and there is no Round stencil")
U_WS = ("e2e:Agent Studio workspace: UIX-03 — a child Loop is grouped, the Agent expanded, the caller followed and a "
        "Skill edited in one workspace that keeps its viewport, layout, focus and draft; half a Join gives a boundary "
        "error and the executable pin is unchanged")

ROWS = {
    # ------------------------------------------------------------------ data inspector (A02, DAT) and catalog (K01)
    "NATIVE/DATA": ("pass", [D_DATA1, DA + "test_dat04_a_map_a_document_and_a_trace_survive_reopen_reach_no_analyst_and_preview_executes_nothing"],
                    "In the Designer's data inspector (WAW's typed value form): the declared counters collection gets "
                    "a third row (v2, based on v1), the record's extra map gets dtype=fp16, the Markdown document is "
                    "edited (media type text/markdown kept) and a new trace attachment is made (v3, based on v2). "
                    "Reopened, v3 shows all three and v1 still has 2 rows and 1 map entry, its stored value equal to "
                    "before; the run of v3 gives expected A's terminal output and its invocations never contain fp16; "
                    "no type or workflow revision was made."),
    "V13/DAT-01": ("pass", [D_DATA1, DA + "test_dat01_appending_a_row_makes_a_new_value_version_and_the_analyst_payload_stays_expected_a"],
                   "Appending l2_hit to the profile's counters and freezing it says \"value version 2 of profile frozen "
                   "(based on v1): no type or workflow revision changed\"; the listed values are [[1, null], [2, v1]], "
                   "the project's revisions are unchanged and the run of v2 under the initial mapping equals expected "
                   "A's terminal output."),
    "V13/DAT-02": ("pass", [D_DATA2, DA + "test_dat02_a_reviewed_map_change_gives_only_that_binding_l2_in_selection_order"],
                   "The literal map's requiredIds gets l2_hit in the typed form; the preview on the reordered sample "
                   "(v3) gives expected B's Analyst view, on v1 it says missing_selected_id; applied and frozen as "
                   "revision 2, the runs on v3 (reordered) and v2 both equal expected B (selection order, not source "
                   "order) while revision 1 on v3 still equals expected A."),
    "V13/DAT-03": ("pass", [D_DATA2, DA + "test_dat03_an_optional_field_is_compatible_and_a_unit_change_blocks_adoption_at_the_port"],
                   "KernelProfile r2 adds optional host: the impact lists Analysis pinned to r1, compatible, "
                   "\"host added (optional) · compatible\"; adopting it makes revision 3 of Analysis only, Other analysis "
                   "stays pinned to r1. r3 changes latencyUs to ms: the impact says unit µs → ms, incompatible, and "
                   "Adopt is blocked with incompatible_type at nodes.project.in.source (the go-to selects project); no "
                   "revision is made."),
    "V13/UIX-02": ("pass", [D_DATA2],
                   "Selecting the profile data node (a record with its Markdown document and metadata) shows the "
                   "type's impact per site; the optional field and the projection change are made as in DAT-02/DAT-03; "
                   "the incompatible unit change is blocked at the port (project.source, incompatible_type); the old "
                   "run's outputs are byte-equal to before and Other analysis is still pinned to KernelProfile r1."),
    "V13/DAT-04": ("pass", [D_DATA1, DA + "test_dat04_a_map_a_document_and_a_trace_survive_reopen_reach_no_analyst_and_preview_executes_nothing"],
                   "The map entry, the Markdown document (with a <script> and a shell line) and the trace reference "
                   "survive save and reopen (same values, same ref, the bytes not shown). The preview of the projection "
                   "site starts no run and gives expected A's view; the script never ran (window flag undefined); the "
                   "run's Analyst invocation contains none of them."),
    "V13/DAT-07": ("pass", [D_DATA7, DA + "test_dat07_one_collection_of_100_rows_pinning_is_layout_and_expose_adds_one_typed_projection",
                            DA + "test_dat07_a_restricted_row_field_is_never_exposed"],
                   "100 counters are one data node (\"100 rows keyed by id\"); pinning c042 changes no revision (layout "
                   "only). Exposing it to check.counter previews \"No port per row is created\" and commits revision 2 "
                   "with exactly one added task profile.row@1 (a RowPick literal in, a Counter out) wired to "
                   "check.counter, the source still one KernelProfile input; the run completes. Exposing a restricted "
                   "field is refused with 403 restricted_transfer and nothing is written."),
    "V13/LIB-03": ("pass", [K_LIB3, CA + "test_lib03_an_archived_pin_reopens_exactly_then_missing_bytes_give_missing_pin_and_no_fallback"],
                   "With the pinned Skill revision archived, its run reopens with every pin resolved exactly (the "
                   "recorded revision and digest). With the Skill's bytes removed the pin reads missing_pin, the "
                   "newer Skill revision is not substituted and launching that revision starts no run; restoring the "
                   "same bytes resolves it again."),
    "NATIVE/CATALOG": ("pass", [K_CAT, CA + "test_catalog_archive_reverse_dependencies_and_a_hidden_caller_leave_no_name_or_count",
                                ISO + "test_lib04_a_hidden_caller_leaves_no_name_count_or_fragment_in_views_and_exports"],
                       "The Designer's Library tab (WAW's LibraryView) lists a Skill with \" 2 callers\" and both Agent "
                       "callers; Open caller opens one in the dock. For a reviewer who cannot see one caller, the "
                       "library shows \" 1 caller\" and the page text and HTML hold no name, definition or revision "
                       "of the hidden one; the run's pins still resolve exactly. Archived (by the owner, through the "
                       "library route; LIB-03 archives in the UI), the Skill leaves the default list, is listed as "
                       "archived with Archived checked, and a new run still pins it exactly (archived: true)."),
    # ------------------------------------------------------------------ controls and workspace (C03, A02)
    "V13/UIX-01": ("pass", [U_CTRL],
                   "From a blank project: inputs x, y; a Loop with slot acc (initial x, feedback m) around a Decision, "
                   "a Branch and a Merge; outputs left and taken through a pair End. The reopened revision keeps four "
                   "separate public data nodes, each bound; routes and slots are equal after export and import into a "
                   "copy; it validates (0 diagnostics) and runs on the same canvas element ((1,4) gives left 20, taken "
                   "10; (9,4) gives 72, 36); the palette has no Round stencil."),
    "V13/UIX-03": ("pass", [U_WS],
                   "Beside a frozen, run Fork/Join workflow, a sum arm is grouped into a child Loop in the draft (the "
                   "arm enters it), zoomed to 120%, End moved and the draft saved. The Agent is expanded in the dock, "
                   "its Skill's caller followed from the Library tab, and the Skill edited (a new package snapshot); "
                   "after each, and after leaving and returning, the canvas element is the same, zoom, scroll, node "
                   "positions and selection are unchanged, the stored draft's generation, body and layout are equal "
                   "and A keeps the keyboard focus. Shift-selecting the Loop and J gives incomplete_boundary "
                   "(\"select A, F too\") and Extract stays disabled; the store refuses it (not_extractable); "
                   "revision 1 is unchanged and runs again with the same pins and outputs."),
    # ------------------------------------------------------------------ Designer and canvas (A02, C03)
    "NATIVE/CANVAS": ("pass", [D_DRAFT],
                      "In the Studio Designer (NativeCanvas, kept mounted): a draft with Sum.right unbound is saved "
                      "(draft generation shown), the page is reloaded and the draft reopened with its missing_port "
                      "diagnostic at Sum.right; the dock diagnostic selects Sum; the data, control and combined views "
                      "keep the selection and leave the stored draft body equal; Sum.right is wired to b with the "
                      "keyboard only (ArrowDown on the port's select); Undo twice (b -> a -> unbound) and Redo twice "
                      "keep the inspector on Sum."),
    "V13/VIS-03": ("pass", [D_DRAFT],
                   "The incomplete draft persists across save and reload; Freeze, Run and Debug are disabled, the "
                   "runs dock says to freeze first and POST /runs with the draft id is refused (>= 400); after the "
                   "keyboard repair the canvas has 0 diagnostics (\"none: the graph is valid\"), revision 1 is frozen "
                   "with Sum.in {left: a, right: b} and its run completes with value 7 on the same canvas."),
    "V13/VIS-01": ("pass", [D_SHARED],
                   "One data node `a` is read by Sum and Max: two reader connectors (dat-flow in) in the data and "
                   "combined views, both listed as its consumers and highlighted, End not; switching views leaves no "
                   "draft and the body equal to revision 1. A run on a=3, b=4 completes with left 7, taken 4 and the "
                   "run data shows one value version of `a` consumed by Sum.left and Max.left."),
    "V13/CAN-08": ("pass", [D_SHARED],
                   "Disconnecting Max.left from `a` removes only that link (the data node `a` and the Sum reader stay, "
                   "same key); Max.left is reported missing_port and Freeze/Run are disabled. Wiring it back makes the "
                   "working copy equal to revision 1 (nothing to freeze). Fold-all and zoom are layout only: after a "
                   "reload they are restored and the definition still has 1 revision with an unchanged body."),
    # ------------------------------------------------------------------ component editors (K01, A02, A04)
    "NATIVE/MODEL": ("pass", [E_MODEL, ED + "test_native_model_pinned_settings_unsupported_option_rejected_and_isolated_prompt_test"],
                     "The Model form lists provider.expr@1's declared settings (seed, transientFailures, "
                     "permanentFailure), all absent; seed=7 is set. An undeclared option `temperature` is marked "
                     "unsupported_setting at settings.temperature, Freeze is refused (no revision) and the isolated "
                     "test does not run (ran=false, 0 calls). Removed, revision 1 pins {provider: provider.expr@1, "
                     "settings: {seed: 7}}; the isolated test with remaining 5, width 3 makes 1 adapter call, "
                     "declared structured,text vs observed structured, outcome done {taken 3, left 2}, nothing "
                     "recorded; width 0 fails with precondition_failed; the project has no run."),
    "NATIVE/TOOL": ("pass", [E_TOOL, ED + "test_native_tool_typed_ports_and_scope_permitted_test_reaches_only_the_sink_denied_dispatches_nothing"],
                    "A Tool on tool.isolated-sink@1 (effect write, retry keyed) with scope write, typed ports note: "
                    "Text and count: Integer and timeout 5000 (0 refused as invalid_timeout) freezes exactly that "
                    "body. Under a read-only Policy the preview decides deny (\"does not grant write\") and Execute "
                    "is status denied with 0 sink writes; under a write Policy it is ok with exactly 1 row "
                    "{count: 2, note: hello} in the isolated sink. A read Tool on tool.read-echo@1 returns its "
                    "argument with 0 sink writes; no run exists in the project."),
    "V13/DAT-06": ("pass", [E_TYPE, ED + "test_dat06_zero_and_false_are_kept_null_absence_and_duplicate_keys_have_distinct_diagnostics"],
                   "A Type drawn in the form (record: count Integer required, flag Boolean required, note Text, rows "
                   "collection keyed by id) is the same draft in the table and raw views. Its sample typed in WAW's "
                   "ValueEditor keeps count 0 and flag false through freeze ({count: 0, flag: false, rows: "
                   "[{id: a}, {id: b}]}); two rows with id a are marked and refused (duplicate_key at rows[id=a]). "
                   "Pasted text gives exactly three diagnostics: count missing_required, note null_not_allowed, "
                   "rows[id=a] duplicate_key; a key written twice is duplicate_member."),
    "V14/A1": ("pass", [D_A1, E_AGENT, E_MODEL, ED + "test_a1_the_provider_sees_only_the_agents_declared_inputs",
                        ED + "test_an_agent_pins_its_role_like_its_model_skill_and_tools",
                        F + "test_a04_flat_counter_then_rewire_only_b_width", F + "test_c03_loop_rounds_and_budget_partial",
                        F + "test_c04_nested_local_loops_start_at_round_one"],
               "The leaf is an Agent with Integer inputs remaining, width, outputs left, taken and outcome done, on "
               "the side-effect-free provider.expr@1 with a Skill whose front matter requires remaining >= 0 and "
               "width > 0 and computes taken = min(remaining, width), left = remaining - taken. Placed on the canvas, "
               "its inspector shows the pinned revision, its Skill/Model/Role pins and named ports; Open bound "
               "component opens its form in the dock where a new Skill, Model (seed 7) and Role are bound and "
               "revision 2 frozen; Pin r2 here re-pins the site; the run on 5, 3 completes with left 2, taken 3 "
               "through done to the pure End core.pair-end@1 (left, taken); width 0 fails. The provider receives "
               "only remaining and width (never other workflow data); the Loop End core.pair-loop-end@1 accepts "
               "reason and returns partial on budget exhaustion; core.pair-pass@1, the typed pass-through, carries left and taken in the nested workflow W."),
    # ------------------------------------------------------------------ Skill package editor (K02)
    "NATIVE/SKILL": ("pass", [S_15, S_23, S_4, C + "test_k02_e25_the_byte_vector_through_a_studio_skill_draft",
                              ED + "test_e01_studio_untouched_export_and_one_range_edit_keep_every_other_byte",
                              ED + "test_e03_studio_one_save_wins_per_token_and_the_other_saves_separately"],
                     "WAW's SkillPackageEditor is embedded in the Studio Skill editor on the store's package drafts "
                     "(apiBase); E01-E05 run through it on the Studio build and E25 through a Studio Skill draft. "
                     "YAML (yaml_invalid) and a local reference (broken_link) are diagnosed at SKILL.md lines; "
                     "invalid paths (../escaped.txt: unsafe_path) and links (unsafe_link) are refused on import; "
                     "mode changes invalidate the check; a concurrent save loses with draft_conflict and Undo "
                     "restores the last edit; the unrelated binary assets/logo.bin and revision 1 (the original "
                     "pin) keep their bytes."),
    "V13/E01": ("pass", [S_15, ED + "test_e01_studio_untouched_export_and_one_range_edit_keep_every_other_byte"],
                "A CRLF + binary + executable folder imported into a Studio project, checked and exported untouched: "
                "all 5 paths byte-identical and only scripts/run.sh executable; adopted, revision 1 entries equal the "
                "fixture's sha256 and flags. In the package draft of revision 1 one line is edited: the save sends one "
                "edit op with one byte range (insert \", edited\" at the CRLF offset); the export differs only there, "
                "the 4 other files are byte-identical and the origin SKILL.md keeps its sha256."),
    "V13/E02": ("pass", [S_23, ED + "test_e02_studio_yaml_error_and_missing_resource_block_export_until_repaired"],
                "A broken front matter line and a link to a missing references/guide.md are saved, survive a page "
                "reload and reopening the Skill (same package draft, same text); diagnostics yaml_invalid and "
                "broken_link point to SKILL.md:<line> (the link's line exactly); the check fails, export is not "
                "offered and Adopt is disabled. Fixing the YAML leaves only broken_link (still blocked); adding the "
                "file passes the check and enables export and Adopt; the unrelated notes.txt keeps its sha256 into "
                "revision 1."),
    "V13/E03": ("pass", [S_23, ED + "test_e03_studio_one_save_wins_per_token_and_the_other_saves_separately"],
                "Another tab saves the package draft with the token this tab holds (200); this tab's Save gets "
                "draft_conflict, keeps its buffer and operation count; Undo restores the saved text; Save as separate "
                "draft makes a new package draft with the author's text and without the other tab's file, while the "
                "first keeps the other tab's snapshot; Reload replaces the unsaved operation by the newer save. An "
                "edit against bytes no longer there is edit_stale and changes nothing. The build has no suggestions, "
                "so the stale-suggestion clause has nothing to apply to."),
    "V13/E04": ("pass", [S_4, ED + "test_e04_studio_unsafe_import_fails_before_any_draft_and_preview_is_inert"],
                "From the Studio Skill: a folder with a symlink (unsafe_link) and uploaded archives with "
                "../escaped.txt (unsafe_path) or a link entry (unsafe_link) are refused; the project's package "
                "drafts, the open package and the Studio draft body are unchanged and nothing appears beside the "
                "folder. A preview with a remote image, <script>, an onerror image and a javascript: link renders "
                "none of them: 0 requests to the remote host, no script ran (window flag undefined); the backend "
                "test checks and previews with process and socket creation patched to fail."),
    "V13/E05": ("pass", [S_15, ED + "test_e05_studio_asset_and_mode_changes_each_invalidate_the_check_and_late_results_stay"],
                "After a passed check, an executable-flag change (notes.txt) and, separately, a replaced asset "
                "(assets/logo.bin) each leave the new snapshot unchecked and Adopt disabled, while the earlier "
                "snapshots keep \"check passed\". A check held until another tab saved the next snapshot answers "
                "for the tested snapshot; the server's current snapshot has no check and Adopt stays disabled. "
                "Revision 2 carries the three changes; revision 1 is unchanged."),
}
