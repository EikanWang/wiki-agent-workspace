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
