# Visual Programming Environment for Agent Systems

## Engineering handoff · Requirements V7

**Assignment.** Implement a visual environment where an author assembles reusable components, runs the result, inspects exactly what each Agent received and safely revises one binding. Deliver working software and tests in the target repository. This package specifies the product. It includes reference data and a document consistency check.

**First action.** Read [the product overview](Product_Requirements.md) for the use cases and [the shared contract](contracts/Shared.md) for decisions that cross modules. Inspect the target repository for existing editors, storage, registry, graph loaders, executor, policy checks and tests. Identify their entry points. Reuse the repository stack and current callers. When starting from an empty directory, build a locally runnable single-user product with durable storage and scripted adapters. Use in-process interfaces until a deployment boundary requires more.

## Choose the work by outcome

The eight files are engineering ownership boundaries. They can share the same executable, store, validation code and UI shell. A project stores its component bindings. Each run owns its invocations. Adding a call site uses existing contracts.

| Work item | Read this module | Main dependency | Evidence |
|---|---|---|---|
| Catalog, drafts, version adoption | [01 · Library](modules/01-Library.md) | Identity and revision rules | LIB |
| Model settings and tool grants | [02 · Models and tools](modules/02-Adapters.md) | Catalog | ADP |
| Edit and export a Skill package | [03 · Skills](modules/03-Skills.md) | Local transport first | E01–E30 as applicable |
| Edit records, collections, documents and mappings | [04 · Data](modules/04-Data.md) | Catalog and typed ports | DAT |
| Define a leaf or workflow-backed Agent | [05 · Agents](modules/05-Agents.md) | Catalog, adapters and typed ports | AGT, CMP |
| Wire nodes and inspect paths | [06 · Canvas](modules/06-Canvas.md) | Shared graph validator | VIS, CAN, CFG |
| Schedule, isolate, checkpoint and resume | [07 · Runtime](modules/07-Runtime.md) | Registry, durable state and policy | RUN, ENG, ISO, REC, WIKI, PERF |
| Inspect runs and compare revisions | [08 · Inspection](modules/08-Inspection.md) | Authorized events and artifacts | OBS |

## Build order for the complete product

1. **Prove one change end to end.** Open [the profile project](fixtures/profile/README.md). Run its scripted Analyst through the real loader, projection and scheduler. Add L2 hit rate without altering the Analyst's input. Select it for this call, save a new revision, restart, inspect both runs and demonstrate that the old one still shows its original input. Implement the minimum parts of 01, 02 and 04–08 needed for this. In a repository that already supports schema 2, first run its existing imports as a baseline.
2. **Finish standalone editing and visual authoring.** Deliver 03's byte-preserving package cycle. Expand 01–06. Exercise the component replacement rules and author the count loop through the UI. Demonstrate both the positive and negative native Skill cases.
3. **Exercise composition and recovery.** Start from the [composition project](contracts/Composition.md). Load the three files as one dependency graph. Verify parent and child attempts, fork isolation, waits, restart and exact input history. Complete the runtime and inspection modules.
4. **Qualify domain workflows.** Run [Wiki review](contracts/Wiki.md) and [kernel optimization](contracts/Performance.md) with scripted models and external services. Exercise the complete host regression suites for the supported profiles. Integrate live adapters where the host provides them. Label all synthetic samples and distinguish live results.

For a module-only assignment, follow that module's acceptance scope and its affected contracts. For a full product assignment, finish all four stages. The order above is a proposed delivery sequence. Keep independent work moving when a capability is unavailable.

## Verification

- Run `python3 tools/check_bundle.py` with Python 3.9 or later from this directory to check the **requirements package**. It reads local files only. It exercises structural checks and known fixture values. The application must have its own tests.
- Use [the test plan](acceptance/Plan.md) and [case index](acceptance/Cases.csv). Compare raw inputs, traces and side effects against independent expectations. Report failures by case ID. A case that expects a blocked run passes only if the correct reason and preserved state are observed.
- Deliver repository changes, install and launch instructions, exact automated commands, supported schema and integration matrix, and a short test report. For each case record passed, failed, unavailable or out of scope, plus evidence and the first divergent step if applicable. Explicitly identify simulated services.
- Include a reproducible author demonstration. Show the new metric, explicit mapping, nested retry, evidence invalidation and recovery without duplicate advancement. For an existing project, list any migration and demonstrate re-opening a saved prior revision.

## When changing these requirements

Keep the user outcome in the product overview, the cross-module rule in its owning contract and each acceptance case under one ID. Link to existing rules. If an interface changes, update its contract, fixture and affected tests together. Treat a diagram, displayed label or generated index as a view. The [section map](contracts/Shared.md) resolves references retained from earlier briefs.
