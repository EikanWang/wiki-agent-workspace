# 05 · Agent Editor

An author can assemble a leaf from independently versioned components or offer an entire workflow through one public interface. Use the [shared contracts](../contracts/Shared.md) and [composition contract](../contracts/Composition.md). The Agent Editor owns the interface draft and binding preview. The host resolves and commits it.

## Edit an Agent

1. Name the definition and declare stable public input and output port IDs, types, required status, allowed outcomes and permitted visibility. Show the implementing handler or child beside the public interface.
2. Select **Skill** to bind a registered handler, a role, one approved Skill revision, a compatible model profile and a permitted tool set. Show requested and effective access, including which resource operation is denied. Inspect or fork the actual bound package through [Skills](03-Skills.md).
3. Select **Workflow** to bind a pinned callable workflow. Derive input ports from its inputs, public outputs from its End and route keys from declared returns. Preview the child hierarchy and version differences. Open the workflow from this node. Internal leaves load their own Skills.
4. Bind actual data by stable names and types. Show one row per incoming value and a separate output data node for each output. Preview the exact projected payload and the destinations of each outcome. A leaf outcome such as `done` cannot automatically stand in for child returns `completed` and `partial`. Require explicit route repair before adoption.
5. Offer isolated fixture execution with named inputs. Display the pinned package or dependency tree, public outputs, tool decisions, budget use and errors. The host checks and seals each result. A test call cannot reuse live approval grants.

## Reuse at different sites

Two callers may bind one Agent definition with different inputs and approved projections. Neither can mutate the other. Changing a shared definition creates a new revision. A site-specific customization forks the definition or changes only the selected caller's binding. Review transitive changes to grants, default maps and dependencies. Sibling calls using the same definition have distinct runtime identities.

When switching implementation, retain the graph's stable public data IDs only where the complete contract fits. Detect changed outcomes even when the output shape matches. Preserve incompatible work as a draft with actionable errors. Run the selected contract examples before adopting a candidate. Reject hidden promotion rights or private child fields.

**Verify** [AGT-01 through AGT-04](../acceptance/Product.md) and CMP-01 through CMP-12 in [Composition](../contracts/Composition.md). The schema 4 path is an engine integration extension to the final Skill Editor brief. The package editor still works independently.
