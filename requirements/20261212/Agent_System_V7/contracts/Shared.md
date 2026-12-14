# Shared contracts and version rules

The product release is called **V7**. It adds reusable component authoring and data evolution to the earlier workflows. The newest executable graph format in this package is **schema 4**. A product release, graph schema, workflow revision, package revision, registry release and run ID answer different questions. Persist them separately.

## Reading and precedence

| Topic or retained reference | Authority in this package |
|---|---|
| Product goals and priorities | [Product requirements](../Product_Requirements.md) |
| Shared component identity, ownership and conflict handling | This contract |
| Engine V4 §§1–4, 6.3, 7 introduction and 7.3 | [Core](Core.md) |
| V4 §§5, 7.1, 8.1 | [Wiki](Wiki.md) |
| V4 §§6.1–6.2.2, 7.2, 8.2 | [Performance](Performance.md) |
| V4 §§8–9, including CFG-02 | [Engine tests](../acceptance/Engine.md) |
| Engine V5 parts A–G, graph schema 3 | [Native](Native.md) |
| Engine V6 parts H–L, schema 4 and nested calls | [Composition](Composition.md) |
| Skill Editor Final §§1–8 | [Skills](../modules/03-Skills.md) |
| New component behaviors | [Module directory](../START_HERE.md) and [product tests](../acceptance/Product.md) |

Create new V7 projects in schema 4 by default. Choose a legacy profile explicitly for an older target. Apply each schema's own wire format. Schema 4 extends part D with top-level straight-line bodies and typed calls. Schema 3 retains its Loop-to-End profile. Schema 2 keeps its original state-path contract. Schema 1 uses the compatibility resolver in Core. Historical references to earlier filenames and part numbers resolve through this table. The application build order in START_HERE governs product delivery. For the Skill Editor use the final brief's scope and its capability conditions. If a concrete contradiction remains, report both locations and the affected test. Preserve the last valid project and continue independent work.

## Three distinct objects

| Object | Identity | Changes when | Stored content |
|---|---|---|---|
| Definition | Authenticated host or project scope, kind, component ID and immutable revision | An author saves a changed contract or implementation as a new revision | Typed public ports, declared outcomes, versioned dependencies, declared capabilities and a source or content reference |
| Binding | Owner definition revision, full node path and binding slot | A caller chooses a different dependency, field mapping or executable setting | Exact resolved references, authorized projections, configuration and applicable policy references |
| Instance | Run ID, invocation ancestry, node activation, loop and arm coordinates | The scheduler activates a node | Bound value versions, actual loader receipt, observed outcomes, permitted artifacts and attempts |

A definition may have many bindings. Two bindings to the same revision can use different authorized projections. A repeated invocation has fresh runtime state. Distinct transport attempts of one logical operation reuse its pinned inputs and intent key. A data type defines structure. A data node is a logical output or input within a graph. A data version is a particular immutable observation. A reusable example is a saved, classified snapshot.

## Component ownership

| Object | Editable source | Execution owner |
|---|---|---|
| Model profile | Provider or fixture adapter, model ID, settings and capability declarations | Model adapter with host-resolved credentials |
| Tool | Approved action adapter, input/output schemas, access requirements and effect class | Host adapter and permission gate |
| Skill | Portable files, author-visible diff and validated package identity | Loader bound to the authorized leaf |
| Data | Type definitions, editable inputs, examples and mappings | Version store, projections and authorized producer |
| Agent | Role, model, one Skill and allowed tools, or one child workflow reference | One scheduler and the referenced implementation |
| Workflow | Stencils, typed data, control paths and Loop configuration | Graph validator, compiler and runtime |

Decision, Branch, Merge, Fork, Join, Loop, Wait and End are standard node kinds in one canvas. They share validation and scheduling. Components communicate via named contracts and explicit bindings. Editing a connected Skill, Model or Tool must never silently edit its neighbors.

## Boundary operations

These are logical operations. Reuse an existing function, storage transaction or adapter where available. Implement the checks on the authoritative path.

| Operation | Input → success | Failure semantics |
|---|---|---|
| Resolve | Scope, exact component reference, principal → authorized contract, immutable identity and permitted source view | Deny forbidden access. Report missing pins without choosing another version. |
| Save draft | Draft ID, expected generation, changed content → new generation and diagnostics | Retain unsaved edits on a conflict. Saving a draft has no adoption effect. |
| Freeze | Saved generation → immutable snapshot, content identity and validation result | Incomplete drafts may persist. Invalid snapshots cannot run. |
| Preview binding | Owner revision, path, proposed definition, field map → affected ports, capability differences, other affected sites and runnable status | Return the offending component, port, edge or field and repair action. |
| Commit binding | Expected owner head and registry, reviewed candidate, validated projection and current authority → new immutable revision and receipt | Check versions and permissions atomically. Reject stale or widened access. Reconcile an uncertain write by intent key. |
| Start | Definition, exact run inputs, execution mode and request ID → durable run ID and dependency snapshot | Repeated identical requests return the same authorized run. Conflicting reuse fails. |
| Inspect | Run, invocation path, activation and principal → authorized values, events and versions | Recheck current access. Hide inaccessible values, sensitive branch choices and private references. |

## Integrating an executable graph

1. Store authoring definitions and their layouts outside the closed graph payload. Keep the project head, write token and the resolved dependency table in host storage. The project can export an adjacent manifest or use the host's existing equivalent. The [profile fixture](../fixtures/profile/README.md) illustrates the separation.
2. At save, resolve stable IDs to exact approved revisions. Determine the intersection of role, Skill, tool, node, delegation and current policy. Produce a diagnostic if any required capability or output guarantee is missing. Resolve affected dependencies transitively and reject cyclic calls.
3. Compile a leaf template into the graph's registered handler, role and Skill tuple with its effective model and tool references pinned by the registry or host binding record. A composite compiles to a schema 4 `workflowAgent`. Keep custom data type definitions and explicit field projections in the pinned registry or an authorized projection task. Reject unsupported hosts rather than dropping a field map.
4. Native graph edits that introduce an independent subfield binding use a registered typed projection task with a named data output, or an equivalent authorized registry projection on an existing port. A visible field alias is layout-only until used as a new binding. Hidden execution steps are prohibited. A materialized task appears in the graph and trace. Projections within a port are recorded in the binding receipt.
5. Validate control eligibility, data availability, privacy, effects and return types together. Persist run pins, actual load identities and sealed outputs. Historical replay reads the authorized snapshot. A new experiment receives a new run ID with its origin and overrides. No replay repeats a publication or PR write.

## Compatibility and failure policy

- Adding an optional field, collection item or input with a default can preserve existing bindings when the target contract accepts it. Keep existing callers pinned until adoption. Validate extensions against the actual producer and consumer contracts. Disallow accidental wildcard expansion.
- A missing required field, incompatible type, unit change, narrowed enum, altered required outcome or increased privilege requires repair or a reviewed new binding. Display names can change independently when stable IDs remain intact. No automatic unit conversion or silent fallback.
- Treat user text, source text, documents and tool responses as data. Author access, running, viewing, approving and applying a binding are independent privileges. Host policy can revoke a grant on an active run. Never let a data value or Boolean create an effect grant.
- Keep drafts, fixture overrides, observed measurements and approved evidence distinguishable in storage, previews, exports and the trace. A simulated or revised copy cannot inherit approval. Return a typed diagnostic, authorized scope and repair hint. Retain the engine's original status and reason vocabulary.
