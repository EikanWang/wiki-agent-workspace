# Agent Studio MS1: reuse map

Agent Studio is built on WAW's generic workflow machinery. `backend/app/studio/` is a thin V15.4 layer. It holds
the store and ledger semantics, run metering, Rounds and historical fork, the debugger gates, natural-language
intake records, the U01 manifest, the M0 CLI and routes that delegate to the reused modules. This file names, for
every studio module and every MS1 task, the WAW module it reuses, extends or replaces. Anything new has a one-line
reason.

Domain-specific WAW parts are **not** product behaviour: `workflows/wiki*.py`, `perf*.py`, `fixtures_*`,
`templates/`, the Wiki/Perf skills, `native/catalogue.py`, `native/canvas.py`, `native/profile.py`,
`native/composition.py` and the `perf.*` / `sources.*` tools in `isolation.py`. A lab may re-register their handlers
as ordinary typed catalog capabilities. Graphs are always drawn by hand from an empty project.

Status values: **done** (in the tree and tested), **planned** (agreed, not yet written).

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

The ported standalone scheduler, compiler and type system were therefore duplicates. They are deleted (§3).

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
5. **What migrations 003–007 hold.** They are unreleased, so they are rewritten (Greenfield §7: "Reuse migrations
   003–005 while unreleased"). They now hold only the records WAW lacks. Each V15.4 record name maps to its
   realisation in §4, so the evidence can name the row that holds a fact.
6. **Reset.** `store.reset` still refuses any file that is not a Studio store. It then deletes the file, `-wal`,
   `-shm`, `.principals.json` and the store's Skill draft root, and re-initializes.

**Rejected alternatives.**
- *Adapter tables mirroring `wf_*` inside the ledger* would duplicate every write.
- *`create_all` of the `wf_*` subset* would bypass Alembic, and with it the upgrade path of WAW's own migrations.
- *Sharing the main database* would break store isolation and reset.

## 3. Studio modules

| Module | Decision | WAW module | Reason / note | Status |
|---|---|---|---|---|
| `compiler.py` (853 lines) | **delete** | `workflows/definition.prepare` → `native/grammar.validate`, `interface_of`, `call_contract` | Duplicate of the V13 grammar. Its expression Decision and `userOutput` kind are dropped. Decisions use `op`; User Output is a designer binding of the End projection (§5). | planned |
| `scheduler.py` (1084) | **delete** | `workflows/engine.Engine` (start, drive, `_commit`, recover, tick, deliver_event), `native/runtime.py`, `native/calls.py` | Duplicate scheduler. The debug gates and metering it held become two generic engine hooks (§6). | planned |
| `typesys.py` (170) | **delete** | `native/types.py` (`resolve`, `check`, `redact`, `restricted_paths`) | Duplicate type checker. | planned |
| `registry.py` (122) | **replace** with `studio/release.py` | `native/registry.NativeRegistry`, `NativeHandler`, `Port`, `NativeRole` | WAW releases are built in Python code. `release.py` builds a `NativeRegistry` from the store's typed descriptors and component revisions. This is new: WAW has no data-defined release (audit gap 1). | planned |
| `yamlish.py` (134) | **delete** | `skill_packages.diagnose`, `identity` | Skill front matter and diagnostics already exist. | planned |
| `errors.py` (36) | **delete** | `backend/app/errors.ApiError` (extended with optional `location` and `retryable`) | The V15.4 error envelope needs `location` and `retryable`. These two optional fields are added to ApiError rather than a second envelope class. | planned |
| `expr.py` (414) | **keep (trimmed)** | — | Typed watch and assertion rules for the debugger (D02/D03). WAW has no expression language. It is used only by the debug-plan evaluator, never by graph routing. | planned |
| `store.py` (336) | **extend** | `backend/app/db.Database` + `Database.migrate()` | Owns the V15.4 ledger, store paths, status and reset. It now opens each store as a WAW `Database` and runs Alembic first (§2). | planned |
| `service.py` (1159) | **shrink** | `native/service.py` (`run_data`, `replay`, `compare_runs`, `save_value`), `library.find`, `engine.Resolver` | Keeps principals, capabilities, request receipts, projects, drafts and component revisions (003). Workflow revisions are written to `wf_definitions`, so composition resolves through `engine.Resolver`. Runs, values and events delegate to the engine. | planned |
| `probe.py`, `probe_server.py`, `probe_web/` | **keep** | — | The M0 diagnostic protocol (F01/F02) must be reproducible apart from the candidate. WAW has no equivalent. | done |
| `__main__.py` | **keep** | — | The M0 CLI `doctor\|init\|status\|enqueue\|read\|serve-probe`. | done |
| `impls/core.py`, `catalog/core.json` | **keep** | `native/registry.NativeHandler` (wrapping) | Developer-supplied capability implementations and typed descriptors, which Legacy_Map allows. No graph, route or answer. | planned (re-wire to `release.py`) |
| `impls/wiki.py`, `perf.py`, `intake.py` | **planned** | WAW domain handlers or tools may be re-registered here as typed capabilities | Lab capabilities for B01/W01/P01/N02. | planned |
| `migrations/001–002` | **keep** | — | Pinned M0 catalog and probe (`store.BASE`). | done |
| `migrations/003–007` | **rewrite** | `wf_*` tables (§4) | Only the records WAW lacks. | planned |
| `fixtures/seed.json` | **keep** | — | M0 seed. | done |
| new `studio/engine.py` | **new (wiring)** | `Engine(db, releases=…, adapters_factory=…)`, `delegation.may_call` pattern | Builds one engine per store with explicit releases: never `default_releases()`, so no wiki/perf/fixture release is loaded. Includes the local adapters and the policy hook. | planned |
| new `studio/routes.py` | **new (routes)** | `deps.require_auth` / `require_auth_mutating`, `errors.ApiError`, `events.EventBus`, the ticker pattern of `workflows/routes.start/stop` | `/api/v1/studio/...` routes that delegate. | planned |
| new `studio/rounds.py`, `fork.py` | **new** | read `wf_transitions` / `wf_data`; launch through `Engine.start` | Rounds view and historical fork (H01). WAW has neither (runtime audit §6). | planned |
| new `studio/manifest.py` | **new** | — | U01 frozen manifest (buildSha256, catalogSha256). | planned |

## 4. V15.4 persistent records → where they live

| V15.4 record (Greenfield §6) | Realised by | New? |
|---|---|---|
| grants, principals | 003 `principal`, `project_grant` | New. WAW is single-user; `?as=` principals are simulated. The WAW login maps to `local-owner`. |
| draft (generation), component_revision, binding, layout_revision | 003 `definition`, `draft`, `revision`, `dependency` | New. `wf_drafts` holds one unscoped draft per workflow with a random token. V15.4 needs per-project drafts with a generation for all eight component kinds. |
| workflow_revision | **`wf_definitions`** (+ 003 `revision.wf_definition_id`) | Reused, so `engine.Resolver` and `calls.launch` resolve pinned children. |
| registry_release | **`NativeRegistry.manifest()/digest`** built by `studio/release.py`; descriptors in 003 `capability` | Reused digest. Descriptors are new because WAW has no data-defined catalog. |
| artifact / blob | 003 `blob` | New. Bytes are content-addressed per store. |
| input version / input_binding | 003 `input_version`, consumed as `Engine.start(values=…)`, recorded in `wf_runs.state_json.origin` | New table: `wf_values` is per-workflow and has no presence, classification or provenance. The binding itself is reused. |
| run, invocation | **`wf_runs`** (`parent_id`, `root_id`, `call_key`, `depth`) + 004 `run_meta` (project, actor, request key, mode, debug plan) | Reused; `run_meta` is new for V15.4 scoping. |
| operation, attempt | **`wf_operations`** + 004 `attempt` | Reused operation. `attempt` is new because T01 needs one timed row per dispatch. |
| loop_instance, round, round_close | **`wf_transitions`** (`enter`/`repeat`/`exit`, iteration) + `wf_data` | Reused. `rounds.py` derives the Round view. |
| value_version | **`wf_data`** | Reused. |
| event (commit_seq, ordinal) | **`wf_transitions`** (`seq` = commit_seq; ordinal = position within the commit) | Reused. |
| reservation / budget | **`wf_charges`** | Reused. |
| usage | 004 `usage_observation`, `dispatch_record` | New: WAW has no metering. |
| command_receipt | 003 `request_receipt` | New: actor-scoped requestId with digest. The global Idempotency-Key middleware has no in-flight lock. |
| job / outbox | **engine drive tasks + `wf_intents`** | Reused. |
| effect sink (local write tools) | 004 `effect_sink` | New: where a local write tool's effect lands, keyed by intent. |
| interaction turns (N01/N03) | 004 `turn` | New: chats need a document anchor (infra audit §2). |
| call_activation, return_seal, return_consumption | **`wf_runs.call_key`, `wf_returns`** | Reused. |
| fork_activation, join_member, carry_mapping | **`wf_transitions` + `wf_runs.state_json`** | Reused. |
| wait, inbox, wait_resolution | **`wf_waits`, `wf_events`** + 005 `wait_admission` | Reused. `wait_admission` is new: authenticated decisions and answers with actor and subject digest. |
| boundary (H01 restart data) | 005 `boundary` | New. |
| debug_plan, breakpoint_hit, assertion_result, pause_gate, checkpoint, branch_origin | 006 `debug_plan`, `gate`, `check_result`, `checkpoint`, `fork_preview`, `branch_origin` | New: WAW has no debugger. |
| effect_intent / effect_receipt | **`wf_intents`** | Reused. |
| source_revision, observation, local artifact, merge receipt, domain pack | 007 `source_doc`, `observation`, `local_artifact`, `merge_receipt`, `domain_pack` | New lab data. |

## 5. Extensions to shared WAW modules

These stay generic: no studio import in `backend/app/workflows`, and the default is the current behaviour, so the
Workflows feature and its tests are unchanged.

| Extension | Module | Why |
|---|---|---|
| `Engine.hooks.attempt(run, op_id, attempt, t0, t1, result, error)` called around each dispatch | `native/runtime._handled` / `_agent` | T01 metering: attempts, timing, usage reported by the handler. |
| `NativeResult.usage` (optional list of observations) | `native/registry.py` | A handler reports what it consumed. |
| `Engine.hooks.gate(run, path, phase, values)` able to hold before dispatch or after accept, without committing | `native/runtime._handled` | D01–D03 breakpoints, steps and assertions. The default is no hook. |
| `ApiError(location=…, retryable=…)` | `errors.py` | V15.4 error envelope. |
| `Editor` persistence strategy for `useCanvasEditor`; export `Sheet` / `NativeCanvas` props for an injected `Editor` | `frontend/src/components/NativeCanvas.tsx` | The Studio canvas is NativeCanvas with Studio persistence, not a second canvas. |
| keyboard port wiring (focus a port, pick a target, Enter) | `NativeCanvas.tsx` | A02/VIS keyboard parity. It also benefits Workflows. |
| debugger overlay (cursor, breakpoint and cut marks) on `Replay`/`overlay` | `NativeCanvas.tsx` | D02 "the same graph in Debug". |
| `apiBase` prop | `SkillPackageEditor.tsx` | The same editor against the store-scoped Skill draft routes. |

No grammar change is needed for MS1:

- **User Input** is a public run-input data node (`data.request.input = "request"`, type `UserRequest`),
  Natural_Language NL-03.
- **User Output** is the designer's binding of the End projection, stored in the layout (NL-09).
- **Task Understanding** is an ordinary Agent leaf.
- **Clarification** is a Wait.

## 6. MS1 tasks → reuse

| Task | Reuses / extends | New in studio (reason) |
|---|---|---|
| F01, F02 | — | M0 probe, CLI and diagnostic store (protocol only exists in V15.4) |
| A01 | `Database.migrate`, `wf_definitions`, `Engine.start` pins (`runtime.resolve_pins`), `native/types.check` for frozen inputs | ledger 003/004, principals, capabilities, receipts, policy check |
| A02 | `NativeCanvas` (palette, Sheet, inspector, undo/redo, zoom), `DataEditor` value editors, `Library` list and `library.find` | `AgentStudio.tsx` shell and Studio `Editor` adapter |
| A03 | `definition.prepare`/`grammar.validate`, `Engine.start/drive`, `native/runtime` | `release.py` (descriptor → NativeRegistry), run/event/result routes |
| K01 | `native/registry.profile_settings`, `missing_capabilities`, `MODEL_ADAPTERS`; `isolation.Tool`/`ToolGateway`; `library.find` | Model/Tool/Policy/Role/Agent drafts and revisions (no WAW store), reverse dependencies over 003 `dependency` |
| K02 | `skill_packages.DraftStore`, `apply_edits/apply_ops`, `diagnose`, `diff_trees`, `identity` (waw-package@1); `SkillPackageEditor.tsx` | Store-scoped draft root and publish as a store revision (WAW `_publish` refuses new packages) |
| T01 | `wf_operations.attempts`, `wf_charges` | attempt hook, 004 `attempt`/`usage_observation`/`dispatch_record` |
| A04 | everything above (6A counter drawn by hand) | — |
| N01 | data input nodes, End projection | Interaction Panel, 004 `turn` |
| C01 | `native/calls.py` (launch, seal, deliver, charge), `nesting.py`, `dependencies.py`, `library.preview/commit`-style receipts | adoption receipt over 003 |
| C02 | `agents.py` switch/extract preview/commit logic, `Composition.tsx` (`CallInspector`, `ChildView`) | Studio receipts |
| C03 | `native/runtime` decision/branch/merge/fork/join/loop/wait, retry classification (`TransientError`), `COMPOSITION_POLICY` budgets | — |
| N02 | agent leaves, projections (`trusted` handlers), `types.redact` | intake capabilities (TaskProposal validator) |
| C04 | `grammar` export format (native schema 4), `engine.Resolver` closure | staged import to a draft |
| N03 | Wait + `register_wait`/`resume_wait`/`expire_wait`, `deliver_event` | 005 `wait_admission` for answers (T13) |
| D01 | `wf_transitions` cut by seq, `wf_intents` | 006 tables, gate hook, commands |
| D02 | `native/service.replay`, `run_data`, `NativeCanvas` overlay | `expr.py` rules and watches |
| D03 | engine retries, budgets, `_authorize` role isolation | debug plan assertions |
| H01 | `Engine.start` (ordinary scheduler), `calls.child_id` | `fork.py` + 005 `boundary`, 006 `branch_origin` |
| N04 | `engine.recover`, `types.redact`, the cuts above | — |
| B01 | `NativeRegistry` from descriptors | 007 lab data, lab capability packs |
| W01–W03 | `isolation.ToolGateway` (check chain, audit), agent leaves | Wiki lab capabilities (local search, versioned reads) |
| P01–P03 | `wf_waits`, `wf_intents` (duplicate merge), `wf_charges` | Perf lab capabilities, simulated merge receipts |
| N05 | workflowAgent calls, Branch | — |
| U01 | the whole of the above, frozen | `manifest.py` |
| U02, U03 | — | human trials: rows stay `unverified` |

## 7. Not reused, and why

| WAW module | Why not |
|---|---|
| `agent_systems.py` | No clarification loop. Its approval gate is an in-memory future. It is tied to discussions, threads and machines, and a restart marks runs interrupted with no resume. NL intake uses graph Waits instead. |
| `chats.py`, `conversations.py` | Messages need a document anchor. |
| `workflows/registry.default_releases` | Loads reference@1/@4 (wiki4/perf4) and the fixture catalogue. The Studio engine passes explicit releases. |
| `native/hostmodel.py` live path | `LIVE_FAMILIES = ("profile-demo",)`, and MS1 forbids real models. The Studio uses a local deterministic provider adapter. |
| `library.py` index.json store | A global file, not per store. Its pure `find` filter is reused. |
