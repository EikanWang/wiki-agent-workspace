# 01 · Component library and revisions

An author can find a component, inspect its interface, reuse it twice and upgrade one caller independently. Use the identity and transaction rules in [Shared](../contracts/Shared.md). This module owns references, drafts and dependency discovery. Component editors own their source.

## User actions

- **Find.** Browse Agents, Workflows, Skills, Data types, example snapshots, Models and Tools. Offer a separate built-in stencils palette. Search within accessible names, descriptions and types. Filter by compatible ports, available implementation, revision and access. Show whether the item is a draft, a revision or a historical dependency.
- **Inspect.** Show exact identity, declared I/O, possible outcomes, requested access, permitted source, dependency pins and allowed callers. Show missing prerequisites. A caller list is scoped to the viewer. Never expose the number or names of hidden projects.
- **Use.** Drag a reusable definition into the graph to create a binding with a new local path. Dropping an existing Agent adds a call site. Each activation of that site creates an invocation. Dropping a Skill onto a leaf proposes a replacement. Dropping a Model or Tool opens the corresponding binding preview. Dropping a type proposes a data input or output definition with a producer choice. A package or profile alone has no control activation.
- **Fork and revise.** Duplicate authorized content into a draft, retain origin identity, edit, compare, validate and save a version. Forking assigns a new definition ID. Revising preserves it and creates a new revision. An in-use version remains addressable for replay.
- **Change a caller.** Preview all affected ports, default mappings, credentials by reference, outcomes and tool permissions. Apply only to explicitly selected sites. A release that changes another site's grants or execution settings requires a broader reviewed change. A rollback creates a new caller revision from the current head with the prior compatible binding.
- **Archive.** Hide an archived entry from new use by default. Preserve pinned resolution subject to current access and retention policy. Show a missing dependency diagnostic if its bytes are unavailable.

## Implementation seam

Persist the project scope, definition identity, revision or draft generation, type, display metadata, typed contract, dependency references and source identity. Maintain reverse dependencies consistently with successful adoptions or compute them from immutable definitions. Keep caches generation-aware. A stale preview cannot overwrite intervening edits. Support portable import into an empty workspace, resolve exact pins and report conflicts before activating the imported project.

**Verify** [LIB-01 through LIB-04](../acceptance/Product.md). Inspect two callers across a restart and a revoked grant. The first release can implement these operations locally.

## V13.0 integration | Version resolution

Keep immutable definition revisions, binding pins and layout revisions independent. Resolve the run digest once. Reopening a historical selection must never follow a newer catalog head.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 builds a local version catalog, draft generations, permission checks and immutable binding resolution. M2 adds individual call-site changes in the Workflow Editor. M5 adds the measured release and rollback process for Skills.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Pin distinct Single and Workflow definitions by project and revision. Keep a reverse index over exact bindings and adopt changes at selected sites only.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).

## Revising one nested binding

Suppose two sites `P.left` and `P.right` both bind Workflow Agent `X@4` backed by `B@2`. The author selects the Skill on leaf `B.review` under `P.left`. Reuse the existing draft, freeze and adoption commands.

1. Identify the complete occurrence in the caller draft. Record its generation, base head, ordered site IDs including any branch or Loop containers, exact Agent and workflow references, digests and final leaf slot. A label, a catalog search or a runtime Round number cannot identify a design binding.
2. Propose a new revision of the leaf configuration if needed. Build the changed workflow from `B@2` and freeze it as a new revision, for example `B@3`. Save a corresponding new revision of `X` that pins `B@3`. The public contract remains unchanged for a Skill-only adoption. Reuse all untouched pins. If the author cannot revise a shared definition, offer an explicit authorized fork and show the identity change for separate review.
3. Work outward to the selected caller. For each affected ancestor, preview the new pair of Agent binding and compiled `workflowAgent.workflow` pin at that site. Apply the same revision procedure at each enclosing level. Show the full chain in one diff. Require the other occurrence `P.right` to keep `X@4` and `B@2`. No new caller follows a floating alias. Saving candidate revisions does not advance any existing caller.
4. Before activating the changed caller, revalidate the entire result, including inactive paths, delegated authority, contract compatibility, release evidence where required, cycle and depth checks. Atomically compare the expected caller head and draft generation, verify the reviewed chain and current grants, and commit the new caller, binding projection and receipt once. Stale state leaves the caller unchanged. Retain authorized candidate revisions for rebase and a fresh review.
5. Verify after restart that only the chosen occurrence changed and that prior runs keep their original pins. To roll back a Skill change, repeat this procedure from the current head with the previously approved Skill. Preserve intervening edits even inside the selected child. If the slot was removed, changed incompatibly or lost permission, stop for a new decision.

The binding on `B@2` is local to that workflow revision. An expanded occurrence is the chain of bindings starting at the chosen root. Never implement occurrence selection by mutating a child definition or applying a hidden runtime override.

See [conversion and path validation](../contracts/Conversion.md) and [Skill release checks](03-Skills.md).
