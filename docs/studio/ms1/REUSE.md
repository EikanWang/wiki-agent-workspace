# Agent Studio MS1: reuse map

Agent Studio is built on WAW's generic workflow machinery. `backend/app/studio/` is a thin V15.4 layer. It holds
the store and ledger semantics, run metering, Rounds and historical fork, the debugger gates, capability packs and
source collections, the U01 manifest, the M0 CLI and routes that delegate to the reused modules. This file names, for
every studio module and every MS1 task, the WAW module it reuses, extends or replaces. Anything new has a one-line
reason.

Domain-specific WAW parts are **not** product behaviour: `workflows/wiki*.py`, `perf*.py`, `fixtures_*`,
`templates/`, the Wiki/Perf skills, `native/catalogue.py`, `native/canvas.py`, `native/profile.py`,
`native/composition.py` and the `perf.*` / `sources.*` tools in `isolation.py`. A lab may re-register their handlers
as ordinary typed catalog capabilities. Graphs are always drawn by hand from an empty project.

Status values: **done** (in the tree and tested on this candidate), **open** (a human trial the owner arranges
later). Residual observations that cite no trace row are in `receipts/known-gaps.md`.

## 1. Why reuse is possible

WAW's native format is the V13 schema-4 format of the handoff. The package's reference graphs and registries are
byte-identical to the copies WAW validates and runs:

| Handoff file (`reference/baseline/V13/fixtures/`) | WAW copy (`backend/app/workflows/native/`) |
|---|---|
| `graphs/round-cycle.json`, `optimize.json`, `candidate.json` | `composition/` (same bytes) |
| `profile/workflow-A.json`, `registry-1.json` | `profile/` (same bytes) |
| `graphs/latency-canvas.json`, `skill-editor-probe.json` | `canvas/` (same bytes) |

Four parts of WAW cover the rest:

- **Grammar:** `native/grammar.py` validates every MS1 node kind: task, agent, end, wait, decision, branch, merge,
  fork/join, bounded Loop with slots, feedback and publish, and workflowAgent with depth 8.
- **Runtime:** `native/runtime.py` and `native/calls.py` run them durably on `engine.Engine`.
- **Database:** `Engine(db, releases=…)` takes any migrated `Database`.
- **Proof:** the tests already build engines on temporary SQLite files (`tests/backend/test_workflows_native.py:28`).

The ported standalone scheduler, compiler, type system, registry, YAML reader and error class were therefore
duplicates. They are deleted (§3).

## 2. The store conflict and its resolution

**Requirement.** Each Studio store is its own resettable SQLite file, `<state>/agent-studio/<store>.sqlite3`. It
carries its own ledger `schema_migration` 001…007, with STRICT tables, digest-pinned scripts, drift checks and
immutable revisions. The two author stores and the diagnostic store are separate files.

**WAW engine.** It persists runs in the `wf_*` tables of a SQLAlchemy `Database`, and that schema is created by
Alembic (`Database.migrate()`, head `0034_workflow_composition`).

**Conflict.**
1. The engine's tables are created by Alembic, not by the V15.4 ledger.
2. The V15.4 backlog names its own runtime records: run, operation, event and so on in 004, and wait and inbox in 005.
3. Writing those records again as STRICT ledger tables would fork the engine's storage.

**Resolution: run the reused engine against a per-store database, and keep only the missing records in the
ledger.** Concretely:

1. **One file per store.** Each store is one SQLite file opened as a WAW `Database`: WAL, foreign keys, busy
   timeout and the per-instance write lock. The main `workspace.sqlite3` is never touched, and the engine instance
   is per store, separate from `ctx.extra["workflows"]`.
2. **`init` runs three steps in order.**
   1. `Database(path).migrate()` brings WAW's schema to Alembic head, which gives the engine its `wf_*` tables.
   2. The Studio ledger runner (`studio/store.py`, unchanged rules) applies 001…007.
   3. The seed is applied.
3. **Who checks drift.** The ledger's drift check covers only objects the ledger created. Alembic objects are
   checked by `alembic_version` = WAW head. An unknown object, or a file with neither ledger, is still rejected.
4. **Unused tables.** WAW tables the Studio never writes (documents, sessions and so on) stay empty in a store. A
   store is never opened by the main app as a workspace database.
5. **Workflow revisions are not `wf_definitions` rows.** A frozen workflow revision lives in 003 `revision`. At
   launch `release.py` realises it and every workflow it calls as definitions `s-<sha16>` inside one immutable
   release (004 `release_build`, `realised_definition`); the engine's resolver is given those realised
   definitions, so composition resolves the pinned children without a second definition store.
6. **What migrations 003–007 hold.** They are unreleased, so they are rewritten (Greenfield §7: "Reuse migrations
   003–005 while unreleased"). They now hold only the records WAW lacks. Each V15.4 record name maps to its
   realisation in §4, so the evidence can name the row that holds a fact.
7. **Reset.** `store.reset` still refuses any file that is not a Studio store. It then deletes the file, `-wal`,
   `-shm`, `.principals.json` and the store's Skill package root (`<store>.sqlite3.packages`), and re-initializes.

**Rejected alternatives.**
- *Adapter tables mirroring `wf_*` inside the ledger* would duplicate every write.
- *`create_all` of the `wf_*` subset* would bypass Alembic, and with it the upgrade path of WAW's own migrations.
- *Sharing the main database* would break store isolation and reset.

## 3. Studio modules

| Module | Decision | WAW module reused | Reason / note | Status |
|---|---|---|---|---|
| `compiler.py` (853 lines, M0 port) | **deleted** | `workflows/definition.prepare` → `native/grammar.validate`, `interface_of`, `inputs_of` | Duplicate of the V13 grammar. Decisions use `op`; User Output is the End projection (§5). | done |
| `scheduler.py` (1084) | **deleted** | `workflows/engine.Engine` (start, drive, recover, deliver_event), `native/runtime.py`, `native/calls.py` | Duplicate scheduler. Debug gates and metering became two generic engine extension points (§5). | done |
| `typesys.py` (170) | **deleted** | `native/types.py` (`resolve`, `check`, `BUILTIN`, `BASES`) | Duplicate type checker. | done |
| `registry.py` (122) | **replaced** by `release.py` | `native/registry.NativeRegistry`, `NativeHandler`, `NativeRole`, `Port`, `NativeResult`, `workflows/registry.EventSpec` | WAW releases are Python code; `release.py` builds a `NativeRegistry` from stored descriptors and revisions (WAW has no data-defined release). | done |
| `yamlish.py` (134) | **deleted** | `skill_packages` (front matter, `diagnose`, `identity`, `build_tree`, `apply_ops`, `check_paths`) | Skill packages already exist. | done |
| `errors.py` (36) | **deleted** | `backend/app/errors.ApiError` (+ optional `location`, `retryable`) | One error envelope. | done |
| `expr.py` (414) | **moved** to `impls/expr.py` | — | The typed expression language of debug assertions and of the `provider.expr@1` test provider. WAW has none. Never used for graph routing. | done |
| `store.py` | **extended** | `db.Database` + `Database.migrate()`, `config.load_settings().state_dir` | The V15.4 ledger (001–007), store paths, `check_engine_schema`, status and reset; each store is a WAW `Database` migrated first (§2). | done |
| `service.py` | **kept, generic** | `skill_packages`, `native/grammar`, `native/types.check`, `errors.ApiError` | Principals, grants, request receipts, projects, drafts with generations, revisions with pins (`dependency`), component validation, frozen inputs, capability packs (`install_catalog`, `install_packs`), source collections (`add_sources`, `sources`), `Session` (one short transaction per call under the `Database.write_lock`). | done |
| `release.py` | **new** | `NativeRegistry` family, `native/grammar`, `skill_packages.identity` | Closure of a frozen revision (`collect`: workflows, agents, skills, models, tools, policies, types, descriptors) → release `studio-<sha12>@1`; agent leaves `agent.<rev>`, `agent_grants` (tool descriptors + policy allow + secret references), `site_limits` (call-site tool limits as release metadata), `site_ports` / `site_handler` (a site-typed End such as `core.project@1`, typed from the bound data), `capability_handler`, `LocalArtifacts` (the release's artifact resolver over `local_artifact`). | done |
| `host.py` | **new (wiring)** | `Engine(db, releases=…, adapters_factory=…)`, `Adapters`, `TransientError`, `isolation.Denied`, `Rejected` | One engine per store with explicit releases (never `default_releases()`). `LocalModel` (contextual model adapter: dispatch and usage records, transient/permanent faults), `Toolbox` (an Agent's granted tools; every call audited as `local_artifact` kind `tool_call`; refusal → `Denied` → `access_denied`; narrowed by every call-site limit on the call path (`call_limits`); a secret reference resolved only at use through `Host.secret`, results redacted; `stamp` overwrites a reply's `receipt` with the attempt's real records), `IsolatedSink`, `Artifacts` (sealed `la_…` records), `World`, `host.origins`. | done |
| `runs.py` | **new (delegating)** | `Engine.start/drive/recover/deliver_event`, `native/service` (`run_data`), `native/calls`, `grammar.all_nodes`, `wf_*` models | Launch with reserved run id and receipts, status/outputs, events, values, Rounds, Waits and replies (005 `wait_admission`), debug plans and gates via `Engine.hold`, assertions, boundaries, fork preview/launch, usage. | done |
| `access.py` | **new (generic)** | `workflows/isolation.Denied`, `native/types` (`redact`, `placeholder`, `RESTRICTED`), `native/grammar.visibility` and the restricted-transfer checks, `native/service.seen`, the principal / `X-Studio-Token` machinery of `service.py` | Current-permission checks in one module: host grants (`project_grant` rows of `local-host`) and the `review` viewer right, private Skill markers and their owning Agent, tool denials per call (`Toolbox.call`) and at dispatch, the assembled-input record (`local_artifact` kind `assembled`: digests only, content kept in memory), hidden definitions and invocations across every read, the access part of compose's binding preview / commit (`binding_access` manifest and diagnostics, `authority_state` in the token, `require_adopt`), the bound-Skill resolver, the run export and `filter_export` for compose's one project / revision exporter, `data_view` (data values as the actor may see them, used by the fork diff and lineage) and `opaque_calls` (event-log calls into a hidden workflow name no handler). No new table. | done |
| `routes.py` | **new (routes)** | `deps.require_auth` / `require_auth_mutating`, `errors.ApiError`, the engine-ticker pattern of `workflows/routes` | `/api/v1/studio/...`; SSE `runs/{id}/stream`; `_CREATING` lock serialises init/reset with status reads. | done |
| `compose.py`, `compose_routes.py` | **new (delegating)** | `workflows/agents.preview_call`, `preview_extract`, `_end_handler`, `native/grammar` (`all_nodes`, `interface_of`, `MAX_DEPTH`), `release.collect/build`, `service` (drafts, `validate_component`, `publish_revision`, `receipt`) | Agent leaf → child workflow, extraction, per-site binding preview / commit / rollback with route repair, call-path checks (`call_cycle`, `depth_exceeded`, also at launch), library compatibility, project export / import. `Realm` hands a Studio body to the reused previews as an engine-shaped view and maps realised ids back to Studio references. No table: receipts, drafts and revisions are the 003 ledger. | done |
| `manifest.py` | **new** | — | Frozen build / catalog manifests (`buildSha256`, `catalogSha256`). | done |
| `probe.py`, `probe_server.py`, `probe_web/` | **kept** | — | The M0 diagnostic protocol (F01/F02), reproducible apart from the candidate. | done |
| `__main__.py` | **kept, extended** | — | M0 CLI `doctor\|init\|status\|enqueue\|read\|serve-probe` plus `stores`, `packs`, `install-pack`, `projects`, `sources`, `manifest`. | done |
| `remote.py` | **new** | the `/studio` routes, `auth` login (Origin + CSRF), `config.load_settings` | The CLI's `--server` mode: store administration through the running server, which owns each store's engine. | done |
| `impls/__init__.py`, `impls/core.py`, `catalog/core.json` | **kept** | `NativeResult`, `host.Toolbox` | Typed descriptors and their implementations (Legacy_Map allows developer-supplied capabilities). `provider.tools@1` generalises the Wiki test provider's Toolbox use: the tool calls come from the Skill front matter. Modules are discovered (`pkgutil`), so the core names no pack. | done |
| `impls/wiki.py`, `catalog/wiki.json` | **new pack** | `workflows.adapters.InvalidOutput`, `NativeResult`, `host.Toolbox` / `Artifacts` | Wiki evidence types, read-only source tools over `source_doc`, gate tasks, render End, test provider. Written for the V15.4 Wiki contract; no code from `workflows/wiki*.py`. | done |
| `impls/perf.py`, `catalog/perf.json` | **new pack** | `NativeResult`, `Rejected`, `engine.Fail`, `adapters.TransientError`, the generic Wait (`register_wait` / `resume_wait`) | Performance capabilities (P01–P03) over project observations, merge receipts in `merge_receipt`; nested Round sample / gain / patch-sample capabilities and the candidate End. Written for V15.4; no code, workflow or template from `workflows/perf4.py` / `fixtures_perf4.py`. | done |
| `observations.py` | **new** | — | Project observations (`observation`): append-only admin rows, the newest of a kind is the current state; a branch's simulated rows. | done |
| `forks.py` | **new (moved from `runs.py`)** | `wf_data`, `wf_runs`, `wf_transitions`, `wf_intents`, `wf_waits`, `native/calls.child_id`, `runtime.fork_state`, `compose.preview_binding`, `service.create_draft` / `publish_revision` / `archive`, `host.ensure_release` | Historical fork: before / after / inner selection, typed slot / input / observation / one call-site revision (`sites`) overrides, snapshot verification, per-entry blockers (`blockers`, `entries`), sealed flat caller frames (`frames`) restored as fresh waiting frames (`_restore`), declared dependency versions (`dependencies`), one branch per request id, lineage (inherited vs fresh) and the `not_a_fork` check of the branch-vs-source diff, whose Round alignment is `debug.align_rounds` (one comparison implementation). Run comparison stays with `native/service.compare_runs`. | done |
| `checks.py` | **new** | — | Assertion semantics: severity (required / warning), check kinds (threshold with typed units, evidence present / missing / restricted, recurrence of a rejected hypothesis), skipped sites and applicability, the operand record (exact version refs, rule version), the problems of a verdict list and the per-run summary. | done |
| `impls/intake.py`, `catalog/intake.json` | **new pack** | `NativeResult`, `InvalidOutput`, `host.Artifacts`, the native Wait handler and Loop feedback/publish | Natural-language intake: message/answer/contract/proposal/spec types, the deterministic interpreter provider (patterns from the pinned Skill), the trusted validator (byte-checked quotes, aliases, units, corrections, dispositions), the Clarification Wait and Append. | done |
| `impls/wikitask.py`, `catalog/wikitask.json` | **new pack** | the `wiki` pack's types | Ready intake result → typed `WikiQuestion`, response formatters and End. | done |
| `impls/perftask.py`, `catalog/perftask.json` | **new pack** | the `perf` pack's types and `perf.finish` | The authorized performance profiles' match keys (a Run Time pin outside them is `access_denied`), ready intake result → `PerfState` from the selected profile's environment and the validated goal (`invalid_goal` otherwise), a status-projecting Finish, the response formatter. | done |
| `interaction.py`, `interaction_routes.py` | **new (delegating)** | `service.freeze_input` / `receipt`, `runs.launch`, `Engine.deliver_event` / `tick`, `wait_admission`, `turn` | Run Time messages, open questions, answer admission/resolution/fencing, transcript at a cut; the routes under `/api/v1/studio`. | done |
| `frontend/src/components/StudioInteractionPanel.tsx`, `studioInteractionApi.ts` | **new** | `api.ts`, `agentStudioApi.ts` helpers | The Interaction Panel, the Messages tab of the Designer's dock: explicit target, revision choice, a composer buffer per workflow, transcript, question boxes, separately listed pending actions, the result's End operation opened in the run view. | done |
| `migrations/001–002`, `fixtures/seed.json` | **kept** | — | Pinned M0 catalog, probe and seed. | done |
| `migrations/003–007` | **rewritten** | `wf_*` tables (§4) | Only the records WAW lacks. | done |
| `frontend/src/components/AgentStudio.tsx`, `agentStudioApi.ts`, `AgentStudio.css` | **new (shell)** | `NativeCanvas` (via `CanvasApi`), `DataEditor`, `Confirm`, `api.ts` | Store/project/component shell, body editors, runs, debugger, fork. | done |
| `frontend/src/components/studio/StudioComposition.tsx`, `studio/compositionApi.ts` | **new (panels)** | `agentStudioApi` (`sget`/`spost`, `requestId`, `asBody`), `NativeCanvas` (`Editor`, `nodeAt`), `api.ts`, the `as-*` styles | Convert, extract, site binding (library, preview, adopt, keep as draft, rollback) and project transfer panels, and `ComposeSite`, which the Designer mounts in its inspector (`ProjectPanel` in the component list). A conversion is one step of the canvas history through the generic `Editor.token` / `Editor.absorb` added to `NativeCanvas.tsx`; the child opens in the dock as a nested `StudioDesigner`. | reuse |

## 4. V15.4 persistent records → where they live

| V15.4 record (Greenfield §6) | Realised by | New? |
|---|---|---|
| grants, principals | 003 `principal`, `project_grant` | New. WAW is single-user; the WAW login maps to `local-owner`, other principals use `X-Studio-Token`. |
| draft (generation), component_revision, binding, layout_revision | 003 `definition`, `draft`, `revision`, `dependency` | New: per-project drafts with a generation for all eight component kinds. |
| workflow_revision | 003 `revision`, realised per release (004 `release_build`, `realised_definition`) | New storage, reused execution (the engine runs the realised definition). |
| registry_release | `NativeRegistry.manifest()/digest` built by `release.py`; descriptors in 003 `capability` | Reused digest. Descriptors are new: WAW has no data-defined catalog. |
| artifact / blob | 003 `blob`; run artifacts 007 `local_artifact` (resolver `release.LocalArtifacts`) | New. |
| input version / input_binding | 003 `input_version`, consumed as `Engine.start(values=…)` | New table; the binding is reused. |
| run, invocation | **`wf_runs`** + 004 `run_meta` | Reused; `run_meta` adds project, actor, mode, plan, budget. |
| operation, attempt | **`wf_operations`** + 004 `dispatch_record` | Reused operation; one timed row per provider dispatch is new. |
| loop_instance, round, round_close | **`wf_transitions`** + `wf_data` | Reused. `runs.round_view` derives the Round view. |
| value_version | **`wf_data`** | Reused. |
| event (commit_seq, ordinal) | **`wf_transitions`** | Reused. |
| reservation / budget | **`wf_charges`** | Reused. |
| usage | 004 `usage_observation` | New: WAW has no metering. |
| command_receipt | 003 `request_receipt` | New: actor-scoped `requestId` with digest. |
| job / outbox | engine drive tasks + **`wf_intents`** | Reused. |
| effect sink | 004 `effect_sink` | New: where a local write lands, keyed by intent. |
| interaction turns | 004 `turn` | New: the Interaction Panel's message, reply and answer turns. |
| call_activation, return_seal | **`wf_runs.call_key`, `wf_returns`** | Reused. |
| wait, inbox, wait_resolution | **`wf_waits`, `wf_events`** + 005 `wait_admission` | Reused; admissions are new. |
| boundary | 005 `boundary` | New. |
| debug_plan, breakpoint_hit, assertion_result, pause_gate, branch_origin | 006 `debug_plan`, `gate`, `check_result`, `fork_preview`, `branch_origin` | New: WAW has no debugger. |
| source_revision, observation, local artifact, merge receipt, domain pack | 007 `source_doc`, `observation`, `local_artifact`, `merge_receipt`, `domain_pack` | New. `observation` holds the operator's performance observations and `merge_receipt` the verified merges. |
| tool audit record | 007 `local_artifact` kind `tool_call` | New (no migration 008). |
| assembled input, binding memory | 007 `local_artifact` kinds `assembled`, `memory` | New (no migration 008). |
| host grants, review right, hidden definitions | 003 `project_grant` (`local-host` rows, `review`, `hide:<definition>`) | Reused table; no new column. |

## 5. Extensions to shared WAW modules

Generic, default-off: `backend/app/workflows` imports nothing from `studio`, and the Workflows feature and its tests
are unchanged.

| Extension | Module | Why |
|---|---|---|
| `Engine.hold` (a host predicate consulted before every step; a held run keeps its checkpoint) | `workflows/engine.py` | Breakpoints, steps and assertions (D01–D03). |
| `Engine.on_commit` (a host observer called inside every checkpoint's transaction; one `at` per checkpoint on its `wf_transitions`) | `workflows/engine.py` | After-phase verdicts and holds commit with the step's outputs; history is cut at whole checkpoints; test-only crash faults (D01–D03). |
| The retry of a failed attempt consults `Engine.hold` before its dispatch | `native/runtime.py` | A per-attempt breakpoint holds a retry (V13/BRK-01). |
| `native/service.compare_runs` extended (Rounds, work, types, unit changes, projections, status; `type_changes`) | `workflows/native/service.py` | Run, invocation and Round comparison (V13/TRC-10, OBS-02); its existing keys are unchanged. |
| `Engine.start(run_id=…, policy=…)` | `workflows/engine.py`, `native/runtime.start` | A launch reserved before it starts replays under the same id; a run pins its own budget. |
| `NativeContext.reply_outcome` | `native/runtime.py` | An Agent leaf's handler sees the outcome its accepted reply named. |
| `_Boundary(context=…)` and adapters declaring `contextual` | `native/runtime.py` | The Studio model adapter knows the dispatch (run, operation, attempt) it records. |
| `ApiError(location=…, retryable=…)`, `ApiError.body()` | `errors.py` | V15.4 error envelope. |
| `Settings.studio_store` (`WAW_STUDIO_STORE`, `[studio] store`) | `config.py` | Default store. |
| Studio routes mounted | `main.py` | `/api/v1/studio`. |
| `CanvasApi` context (`canvasApi.ts`); `NativeCanvas` / `Composition` / `DataEditor` read it | `frontend/src/components/` | The Studio canvas is NativeCanvas with Studio persistence and palette, not a second canvas. |
| Agent Studio activity | `App.tsx`, `ActivityOrder.tsx`, `Layout.tsx`, `Icons.tsx`, `api.ts` | Activity-bar entry and navigation. |
| E2E against a separate build (`WAW_E2E_DIST`) | `tests/frontend/start_server.py` | Browser tests never rebuild the deployed `frontend/dist`. |

No grammar change is needed for MS1:

- **User Input** is a public run-input data node (`data.request.input = "request"`, type `UserRequest`).
- **User Output** is the End projection.
- **Task Understanding** is an ordinary Agent leaf; **Clarification** is a Wait (`core.clarify@1`).

## 6. MS1 tasks → reuse

| Task | Reuses / extends | New in studio (reason) | Status |
|---|---|---|---|
| F01, F02 | — | M0 probe, CLI and diagnostic store | done |
| A01 | `Database.migrate`, `Engine.start`, `native/types.check` | ledger 003/004, principals, grants, receipts | done |
| A02 | `NativeCanvas` (palette, Sheet, inspector, undo/redo, keyboard; extended only by default-off additions: the `replay` / `onReplay`, `followed` / `pointer` (Follow live: refetch the replay on each hold or completion, draw the execution pointer) and `defs` (one searchable palette of stencils and the host's definitions) props, `CanvasApi.host` (`ownBar`, `ownUndo`, `hideEditTools`, `keepInView` and the host's `words`, so the Studio host shows one bar in its own vocabulary) and the exported `nodeAt`; a Merge that carries data drops its control-only `completion` port and gets it back when its last merged port goes), `DataEditor` (exported `ValueEditor`, `TypeTree`, `T`, `Fixture`, `NRegistry`, `EdCtx` for Type samples and value versions) | `AgentStudio.tsx` shell, `CanvasApi` adapter, `studio/TypeEditor.tsx` (form / table / raw views of one Type draft), `values/check` in `studio/editors.py` (raw text: duplicate members are diagnostics); `studio/StudioData.tsx` (the data inspector: value versions in WAW's typed value form, attachments, a literal projection with its preview, a type's impact per site with adoption blocked at the port, one row of a folded collection exposed through a projection task) over `studio/data.py` | done |
| Designer | `NativeCanvas` kept mounted (one per workflow, the last one kept hidden while another view is open), its run replay switched on by the new `replay` prop, `EditorBar` | `studio/StudioDesigner.tsx`: design / run bars, definitions or invocations on the left, inspector of a placed Agent (exact pins, Open bound component, re-pin), resizable dock (diagnostics, runs, messages, the Debugger, the Library, component form; an Agent, a followed caller and an edited Skill open in the same dock and the canvas keeps its viewport, layout, focus and draft); layout-only changes of a frozen revision kept per browser (revisions are immutable); Into / Over / Out only when `/studio/health` lists `debugger.stepModes` and the held gate allows the mode; the Debugger dock tab (`StudioDebugPanes.tsx`: data, computation, control and check panes from one cut, pin / history / Live, new-activity indication, producer chain) | done |
| A03 | `grammar.validate`, `Engine.start/drive`, `native/runtime` | `release.py`, run/event/result routes | done |
| K01 | `native/registry`, `isolation.Denied`, `impls.PROVIDERS` (the Model test calls the same implementation a run does) | Model/Tool/Policy/Role/Agent revisions, reverse dependencies, `Toolbox` grants; `studio/StudioEditors.tsx` (one form per kind) and `studio/editors.py` (`models/test`, `tools/preview`, `tools/execute`, `policies/preview`: isolated, no run recorded); an Agent's optional Role pin; `studio/modelspec.py` (a Model's first-class fields checked against the adapter descriptor's declared `capabilities`, the limits a provider call is held to, and the isolated test's declared vs observed comparison); Policy rules (role, Tool, operations, resource selector, field projection, effect ceiling, limits) validated in `editors.py`, previewed per rule over `policies/vocabulary` (the host-grant registry, Roles, Tools and their operations) and enforced at dispatch in `access.py`, with a Policy budget over the existing `wf_charges` activation count. WAW's `ModelChoice` (Model adapter) and `ModelPicker` (an Agent's Model revision) through their new default-off `source` prop, and `Library.tsx`'s `LibraryView` (the Designer's Library tab: reverse dependencies, archive, Open caller) through its new `apiBase` / `headers` / `features` / `onOpenCaller` props; without them each works on WAW's own agent-session and wiki APIs as before. `studio/catalogview.py` and `studio/StudioCatalog.tsx` (`/components/library…` routes over the store; run pins with `exact` / `missing_pin`, no fallback; hidden callers leave no name or count) | done |
| K02 | `skill_packages` (`build_tree`, `apply_ops`, `diagnose`, `identity`, `DraftStore`), `SkillPackageEditor.tsx` embedded through its new `apiBase` / `headers` props (default: WAW's own endpoints) | store-scoped Skill drafts and revisions; `studio/SkillEditor.tsx`; package-draft routes in `studio/editors.py` (from a Studio draft, new, import, archive, check, export, `adopt` of the checked snapshot byte for byte; verification `409 VERIFICATION_UNAVAILABLE`) | done |
| T01 | `wf_operations`, `wf_charges` | `dispatch_record`, `usage_observation`, `usage.py` (per-metric projection, visible estimates, refusal of unenforceable token limits at launch) | done |
| A04 | everything above | — | done |
| N01 | data input nodes, End projection, `service.freeze_input`, `request_receipt`, `runs.launch` | `interaction.py` (send, transcript), `interaction_routes.py`, `StudioInteractionPanel.tsx` (the Designer's Messages tab) | done |
| C01, C02 | `native/calls.py` (launch, seal, deliver, charge), workflowAgent, `agents.preview_call` / `preview_extract` / `_end_handler` | `compose.py`: conversion, extraction, per-site adoption with route repair and rollback, call-path checks at insertion / freeze / import / launch, library compatibility, export / import | done (panels mounted in the Designer; undo/redo of a conversion in the browser test `agentstudio_compose.spec.ts`) |
| C03 | `native/runtime` decision/branch/merge/fork/join/loop/wait, retries, budgets, `Engine.tick` (wait expiry) | `runs.tick` (the store ticker drives runs whose Waits expired) | done |
| C04 | native schema-4 graphs, `grammar` (call cycles, depth), `native/calls.py` | `compose.py` export / import (one format `agent-studio-project@1`): revision export with its pins, import preview, import into a same-store project as a draft of a new or existing definition, signed digest, refused whole; the call-cycle diagnostic (`compose.call_path`) is located at the call site with its steps | done |
| N02, N03 | Wait (`register_wait`/`deliver_event`), Loop feedback/publish, agent leaves, `wait_admission` | `intake` pack (interpreter provider, validator, Clarification Wait, Append), `interaction.py` (questions, admit, resolve, tick) | done |
| D01–D03 | `wf_transitions` cut, `Engine.hold`, `Engine.on_commit`, `checks.py` (severity, pause, summary), `native/calls.deliver`, `native/service.run_data` / `compare_runs`, `runs.events` | `debug.py` (gates and their scopes, persisted step intents into/over/out, the run-wide hold, commands with receipts and expiry, commit cuts, pins, history, watches, producer chains, selection navigation with back stack, back to a draft, run comparison over `native/service.compare_runs` with verdicts and the Round alignment shared with the fork diff), `routes_debug.py`; 006 tables | done |
| D03 (role isolation) | `isolation.Denied`, `native/types.redact`, `grammar.visibility` | `access.py`: private markers, restricted values, grants, revocation, hidden content | done |
| H01 | `Engine.start`, `Engine.on_round` (the boundary in the Round-entry transaction) | boundaries, `forks.py` (before / after / inner selection, slot / input / simulated observation / call-site overrides, blockers, flat caller frames, dependency versions, lineage, branch-vs-source diff), `branch_origin`; the seven-Round diagnostic fixture in `test_studio_perf_rounds.py`, recovery in `test_studio_perf_recovery.py`, debugger cases in `test_studio_perf_debug.py` | done |
| N04 | `engine.recover`, `calls.deliver`, `Engine.hold`, root/local budgets | `interaction.resolve` recovery of a consumed answer (T13c), fencing on revocation/cancel | done |
| B01 | `NativeRegistry` from descriptors | 007, capability packs (descriptors only; an unregistered implementation or a non-isolated write refuses the pack whole; a provider without its implementation fails `provider_unavailable`), source collections | done |
| W01–W03 | agent leaves, Branch/Merge/Loop with feedback and publish, `InvalidOutput`, `Denied` | Wiki pack (claim dependencies, targeted overreach fault, the final reviewer's coverage judgment in the sealed candidate), `Toolbox` audit, `Artifacts`, `LocalArtifacts` | done |
| P01–P03 | the generic Wait with `deadlineBy`, `merge_receipt`, `observation` | performance pack (`impls/perf.py`, `catalog/perf.json`, `observations.py`) | done |
| N05 | workflowAgent calls, Branch, Merge, the `wiki` and `perf` packs | `wikitask` and `perftask` glue packs (profile keys, adapters, formatters, End); `ContractField.unless` | done |
| U01 | the whole of the above, frozen | `manifest.py`, `scripts/studio-candidate.sh` | done (candidate) |
| U02, U03 | — | human trials: rows stay `unverified` | open |

## 7. Not reused, and why

| WAW module | Why not |
|---|---|
| `agent_systems.py` | No clarification loop. Its approval gate is an in-memory future. It is tied to discussions, threads and machines, and a restart marks runs interrupted with no resume. NL intake uses graph Waits instead. |
| `chats.py`, `conversations.py` | Messages need a document anchor. |
| `workflows/registry.default_releases` | Loads reference@1/@4 (wiki4/perf4) and the fixture catalogue. The Studio engine passes explicit releases. |
| `native/hostmodel.py` live path | `LIVE_FAMILIES = ("profile-demo",)`, and MS1 forbids real models. The Studio uses a local deterministic provider adapter. |
| `library.py` index.json store | A global file, not per store. Studio components are store-scoped revisions (003). |
