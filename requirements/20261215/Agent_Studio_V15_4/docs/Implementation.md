# Implementation sequence for the three milestones

Follow [the milestone policy](Milestones.md). Plan and submit one milestone at a time. The engineering slices below set implementation order within those boundaries.

### Integrated scope

Use [Traceability](Traceability.md) for case allocation and [Evidence Review](Evidence_Review.md) for the submission format. Plan the 003–006 storage shape before A01, including catalog lifecycle and dependent lookups. Include activity records, restart boundaries and branch origins. Retain the existing transition API. Independent definition editing, usage capture and one safe historical branch are part of the first release.

## 1. What the first release must let the author do

The first useful release is a **local designer and debugger** with one interactive workspace and separate scoped test identities for review. From two empty projects the same person can build an evidence review system and an iterative performance optimizer, run both against controlled inputs, intervene, investigate the cause of a result, make a change, rerun and reopen the earlier graph. No source changes, imported graph, prewired roles, shell commands or hand-edited graph JSON are allowed during the author trial. Entering content, formulas and thresholds in supported editors is legitimate. Reference projects are for separate rehearsal.

The teaching example and the three product decisions have separate evidence.

| Delivery | What it proves | Scope |
|---|---|---|
| Included rehearsal | Readers can exercise two editable graphs in one offline browser workbench | Local teaching format, expressions, supplied observations and in-tab execution. Use [the practice guide](Practice.md). |
| MS1 · Authoring MVP through S5 | A human can construct and debug both systems from ordinary components | New native schema 4 application. Durable local store. Independent role contexts. Versioned local documents, measured fixture records, synthetic provider receipts, real wait and recovery semantics. |
| MS2 · Assisted design through G1 | Propose a change, review a diff and evaluate a component safely | M0–M5, migration 008, Design Time, governed adoption and rollback. |
| MS3 · General product through G2 | Existing obligations plus composition beyond the two designs | All inherited gates and a withheld third workflow. Profile-specific certification is still required for live access, deployments and external effects. |

**Key choice.** No Wiki credentials, real PRs, GPU access or paid provider are prerequisites for the authoring MVP. It must still run real graph decisions, persist evidence and validate identities. Model inference, access to enterprise content, actual measurements and repository writes cannot be claimed from these tests. If a new provider is necessary, register one capability behind the existing protocol. If a new control semantic is necessary, specify and test it across domains before adding a stencil.

### Natural-language acceptance in V15.4

[Run Time](Natural_Language.md) is part of the authoring MVP. Add User Input, optional Task Understanding Agent, deterministic validation, addressed human clarification and User Output as ordinary graph components. The author must wire both entry graphs. A person operating them can use plain language without constructing WikiQuestion or PerfState. The original typed path remains required. [Design Time](Design_Time.md) is a later, required proposal workflow. Disable its submission at the MVP gate. The [30 language cases](NL_Acceptance.md) apply in addition to all previous gates.

| Task | Dependency and required increment |
|---|---|
| N01 · S1 | After A04 expose Run Time in the Interaction Panel. Freeze the original request and prove the direct text path. |
| N02 · S2 | After C03 bind an interchangeable Agent, field origins and the deterministic validator. |
| N03 · S2 | Join C04 and N02. Implement the addressed Wait, multi-turn Loop, terminal paths and replies. |
| N04 · S3 | After D03 test restart, contention, revocation, step control and event navigation before installing lab bindings. |
| N05 · S5 | After W03 and P03 verify typed and conversational runs for both domains before U01. Repeat under one frozen build. |
| N06 · G1 | After L02 implement reviewed proposal creation, targeted edits and Undo. Verify the mode boundary. G2 also exercises a withheld graph. |

### Gate-specific checks

F01 proves the diagnostic foundation. At S0 inspect the 15 generated sources before creating any local state, run doctor, initialize twice at migration 002 and retain the eight test results. At each later gate, reproduce that exact foundation in a fresh sibling and test the submitted checkout separately at its actual migration head. Keep the diagnostic CLI, browser and worker path operational there. Never require a developed application to have only 15 files. Record installation identity and service restart evidence on both paths.

C02 includes pin adoption and a single-site rollback that preserves unrelated parent edits. C04 must export a native schema 4 graph, preview a staged import in the same authorized store, reject bad dependencies atomically, and verify equivalent behavior in another draft. At L01 perform the two-store portability check. Q03 gates governed promotion and rollback. At L03 repeat portability with the unseen task.

## 2. Execution order

[Build_Order.json](../plans/Build_Order.json) is machine-readable. [The task register](../plans/Tasks.csv) is the same plan with owners, prerequisites, acceptance and evidence columns. Only tasks with satisfied prerequisites can be marked complete. Mock-based work may start earlier only within the active milestone. Preserve every earlier test as the system grows.

| Slice | Integrated result and stop condition |
|---|---|
| S0 | Cold start on an empty checkout and restart a committed result. Repair setup before building business features. |
| S1 | Complete one editable, typed path through a real service and worker. Rewire one data edge and explain both results on their original snapshots. |
| S2 | Compose the same call twice. Convert a leaf without loss. Author cases, a bounded loop with an inner call, independent arms, retry and approval. A callback cannot duplicate work. |
| S3 | Step into a selected occurrence, inspect all three flows, force a failing assertion, recover after restart and enforce access boundaries. |
| S4 | One owner ships 007 and locks descriptor interfaces for both packs. Bind implementations in W01 and P01, then freeze the complete catalog at U01. Keep the core free of domain code. |
| S4W and S4P | Two independent teams may work concurrently on capabilities, authored tests and oracles. Neither can modify the scheduler privately. Merge their changes and rerun both. |
| S5 | Freeze one build, remove all supplied workflows and conduct the [author trial](Author_Trial.md). A missing human trial leaves usability pending. Deliver the installable candidate and evidence even if the owner is unavailable. |
| MS2 · G1 after MS1 ACCEPT | Catch up every outstanding M0–M5 obligation in order. Add evaluation, reviewed adoption and Design Time proposals. Carry functional fixes back into the earlier tests. |
| MS3 · G2 after MS2 ACCEPT | Prove reuse on a new problem and close M6. Distinguish the V15 slice names from historical Pilot gate numbers. |

A single developer follows the listed order with S4W before S4P. With parallel developers, appoint one integrator for the shared schema, editor shell, migrations and public interfaces. Complete A02 and A03 before either K01 or T01. Join K02 and T01 at A04, C02 with C03 at C04, D01 with D02 at D03, H01 with N04 at B01 and W03 with P03 at N05, then freeze and rerun at U01. Updating the shared SDK or a port contract invalidates both affected results until rerun. Do not count a branch-only result as integrated evidence. Track progress by passed observable tasks, not percentages of files written.

A02 supplies editable draft identities and public ports. K01 supplies the independent configuration editors, and K02 finishes the package editor. Start their pure validation checks as soon as available. Complete dispatch-dependent checks against A03 at integration. For S1 apply [Component Editors](Component_Editors.md) and [Usage](Usage.md). For S3 use [Historical Fork](Historical_Fork.md) alongside the live debugger. At MS2 complete L01, then [Q01–Q03](Evaluation.md), L02 and N06 in order. Apply 008 once at Q01.

## 3. Smallest architecture that supports both

Use one CPython 3.12 service, one local worker, SQLite in WAL mode with JSON and STRICT tables, immutable blobs and a same-origin HTML/ES module/SVG client. Node.js 20+ runs distribution tests. No infrastructure service, login integration, browser bundler, network model, GPU or cloud store is required to boot. Follow [Greenfield §§2–7](../reference/baseline/V13/Greenfield.md) for exact environment, Windows equivalents, paths, processes, protocol and database checks. [Start here](../START_AGENT.md) has the verified first commands.

| Ownership in the new repository | Implement in order |
|---|---|
| `manage.py`, `studio/store.py`, `studio/server.py`, `studio/worker.py` | Keep the diagnostic path working. Extend the worker with one scheduler. Add slice verification from S1. |
| `db/migrations/`, `studio/repositories/` | 001 catalog and 002 probe are supplied. Implement 003 definitions and 004 runtime, 005 composition, 006 debug, 007 domains, then 008 evaluation. [Greenfield §6](../reference/baseline/V13/Greenfield.md) lists the minimum records. Back up before upgrade. Test fresh, populated and interrupted paths. Preserve applied checksums. |
| `studio/domain/` and `studio/services.py` | Component registry, project and role policy, Skill package, typed ports, revisions, reversible draft operations, pin resolution, compatible adoption and plan validation. |
| `studio/api.py` and `studio/runtime/` | HTTP commands, compilation, activation, durable boundary commit, inspection, debug, lease fencing and recovery. Bind coordinates and frozen versions once. |
| `web/` | Implement [Designer](Designer.md) with one shell and one selection. Reuse the run source map for all overlays. Keep node geometry in the layout revision only. |
| `studio/adapters/` and `fixtures/domains/` | Install typed, side-effect-free local providers, per-operation ledgers, immutable source snapshots, profiler rows, measurement rows and simulated external events. Keep expected answers outside adapter data. |
| `tests/` and `docs/decisions/` | Accumulate unit, API, transactional and UI tests. Keep reviewable decisions, denial cases, first failure locations and profile-specific evidence. Product evidence goes under `var/reports/` outside source control. |

Three numbers are independent. Schema 4 describes executable graphs. SQLite migration 007 describes the MVP store. V15.4 identifies this revision of the handoff. The old schema 2 Wiki and kernel templates remain compatibility tests. A browser teaching project cannot be posted to the native graph endpoint.

## 4. Interfaces and ordinary capabilities

Apply the project, draft, revision export and staged import routes in [Component Editors §2](Component_Editors.md). Use the additive [clarification](Runtime.md) and [proposal](Design_Time.md) routes with the baseline [route and envelope definitions](../reference/baseline/V13/Greenfield.md) under `/api/v1`. Keep the local diagnostic endpoints under `/api/probes`. No endpoint such as a Wiki run or optimizer debugger is needed.

1. Save editable drafts with expected generation and stable request ID. Return localized diagnostics. A user may save incomplete work but cannot run it. Validate every reachable call and the selected site before freezing.
2. Freeze input drafts and role, Skill, tool, provider, graph and child references. Reject mutable versions, privilege expansion, inconsistent mappings and stale generation. Apply conversion and reviewed pin changes atomically.
3. Start a run by immutable root revision, named input version IDs and an optional debug plan. Compile to the same activation plan regardless of author, example, label or invocation method. Interpret only a closed vocabulary. Do not execute project text as code.
4. Read events at a fixed authorized cut. Send live debug commands with the exact target and expected version. Runtime approval uses the separate Wait decision route. Publication/adoption approval has its own policy. See [Runtime](Runtime.md).
5. Use [the invocation contract](../reference/baseline/V13/contracts/Conversion.md) for Single and Workflow Agents. Expose the same named interface. Template-specific imports live outside the compiler.

Each approved capability declares an ID and immutable revision, input and outcome-specific output types, optionality, classification and unit, required tools and grants, execution and effect class, timeout, retry classification and receipt requirements. Register pure form operations, record projection and construction, typed predicate and enum selection, stable ranking and aggregation, bounded iteration, scoped read, local model response, local measurement, a local inbox and deterministic gates. Only the graph can choose the next operation. A capability may compute one score, review or verdict. It cannot run a hidden workflow, manufacture its own downstream receipts or decide the user's wiring. Agent reasoning can propose an action. A visible gate decides whether it may be acted upon.

**S4 contract freeze.** Publish descriptors for each primitive in [Wiki](Wiki.md) and [Performance](Performance.md), including Task and End signatures. The local corpus adapter performs an actual authorized lookup and independently logs each actor's searches and reads. The performance adapter resolves observation rows by pinned baseline, configuration, workload and phase. It never chooses the winning plan. Domain-specific validation belongs in reviewed capability implementations. Only registry metadata and the graph connect them to the platform. A fixture that returns a final answer for a question, switches on a project's name or advances by consuming an array indexed only by Round fails acceptance.

## 5. What can wait

Ship small but complete versioning, isolation, policy enforcement, nested stepping and restart before the author trial. Deliver K01, K02, T01 and H01 before the MS1 trial. Delay full historical compatibility, further fork generations, patch and mock review lifecycles, advanced experiments, governance, cost studies and pilot reporting until MS2. Keep production secrets, live hardware agents, external writes, distributed workers and multi-tenant operation out of the default profile. For later opt-in adapters, record platform and tool versions, approved scopes, provider identity, deadlines, idempotency, cancellation, reconciliation and revocation before claiming support. No architectural dependency on these extensions is permitted.

## 6. Evidence and review loop

The application team implements `python3 manage.py verify --slice S1` and analogous slice checks using the same test service as the [cumulative M-stage command](../reference/baseline/V13/Greenfield.md). S0 uses the generated commands directly. Slice reports should identify the application build, store, catalog digest, tasks exercised, assertions and evidence files. The package checker only checks the handoff.

At each merge, reproduce a failure from a clean state, identify the first divergent event or boundary, make the smallest correction, add a failing-then-passing regression, and rerun the affected tests plus all earlier gates. Repeat until there are no known unresolved defects in that scope. For missing hardware, access or a human participant, record exactly which evidence is missing and continue independent checks within the current milestone. When the available work is complete, submit the candidate and stop. See [the release crosswalk](Legacy_Map.md) for obligations that remain beyond MVP.
