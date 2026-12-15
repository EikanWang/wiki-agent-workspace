# Convert to Workflow Agent | Composite Pattern

**V13.0 · Normative for modules 01, 04–09 and 11.** Apply alongside Composition H–K, Native B/D, Workbench and Execution. This contract owns the editing operation and the mapping from the public Agent interface to the existing engine. The executable syntax remains schema 4. Earlier loaders retain their old behavior.

## 1. Product decision

A Workflow Agent is a reusable Agent implemented by a workflow. Its internal graph may begin with a single executable Agent. Users can grow it into a graph that includes Single Agents, other Workflow Agents, data and explicit control logic. The parent continues to see one Agent. Conversion can succeed before a second Agent is added.

Convert the selected **call site** by default. For example, two workflows A and B both call Analyst version 7. When the author converts A's analyze node, the editor creates a new workflow draft W with Analyst version 7 as its first executable node. A's draft previews W. B, the published A, Analyst version 7, pending approvals and all running executions remain unchanged. After explicit adoption A's next revision calls W version 1. A third workflow C may now select W version 1 from the Agent library. Revising W to version 2 updates neither binding until adoption.

Distinguish three commands. **Convert to Workflow Agent** wraps the selected leaf. **Use existing Workflow Agent** binds an already published interface. **Extract as Agent** moves a selected region with a valid boundary. Only conversion promises retention of the entire selected leaf. Do not offer Convert on a composite. Show **Open Workflow Editor** there. Inside the editor, any eligible Single Agent may be converted again.

## 2. Composite interface and stored model

Implement one service operation for both implementations. A normal caller never sends a variant-specific request or branches on the child's internal shape.

```text
invoke(agentRef, namedInputVersions, context, operationId) -> InvocationReceipt
inspect(invocationId, asOfCommit, principal) -> AuthorizedInvocation
```

| Field | Contract |
|---|---|
| agentRef | Exact project-scoped Agent definition ID and positive revision. The host resolves the immutable digest and effective public contract before work. |
| namedInputVersions | Map of public port ID to an authorized immutable value version. Resolve optional defaults at the declared boundary exactly once. |
| context | Server-created actor, project, parent invocation, call path, Loop instances, Round IDs, fork activation, delegation, deadline, cancellation and root budget handle. Client fields cannot establish authority. |
| operationId | One stable logical operation for this activation. Duplicate dispatch with identical pinned inputs finds the same receipt. Different input digest for the same ID conflicts. |
| InvocationReceipt | Invocation identity, operation identity, state, last commit, optional sealed public outcome and output version map or a typed failure. Active and waiting receipts have no final outputs. Use Execution's existing states. |
| AuthorizedInvocation | Filtered view of the receipt, permitted events and lineage. Identical query shape for leaf and composite, with child expansion only where authorized. |

**Implementation split.** The compiler resolves the catalog binding before dispatch. For a Single Agent it emits the existing `agent` node, invoking its approved handler in the leaf's isolated context. For a Workflow Agent it emits the existing `workflowAgent` call, suspends the caller and resumes after durable return consumption. Keep one operation ledger, one budget, one scheduler and one command API. A leaf can project its existing operation as its invocation receipt. No synthetic child execution, artificial Loop or second model session is required for a leaf. A composite creates one child invocation per logical caller operation and has no independent prompt, model, Skill, provider retry or memory session.

**Invocation lookup.** The public invocation ID is an opaque, project-authorized handle. Resolve it internally to the owner run and either the Single Agent operation or the Workflow Agent invocation. Keep these namespaces distinct. A leaf retry returns the same handle and the original input digest. A business repeat allocates a new one. Expose the last committed position and a sealed outcome only at the requested cut. The inspector must resolve the handle without guessing from a node label or creating a child row for a leaf.

### Logical records in existing storage

| Existing owner | Required fields and uniqueness |
|---|---|
| component_revision | Project, immutable agentId, revision, contentDigest, contractDigest, public inputs, outputs, outcomes and visibility. The implementation is a tagged union. A Single references a pinned leaf configuration. A Workflow references an exact workflow ID and revision. Enforce exactly one variant. |
| workflow_revision | Existing schema 4 executable graph, graph digest and registry pin. Step 1 is the graph entry in the initial wrapper. Data inputs are boundary declarations, never predecessor Agent calls. |
| binding | Key by project, caller revision and full call-site path. Record resolved agent reference, call-specific overrides, input and output maps, outcome translation and delegation. Index the reverse lookup by target ID and revision. Derive usage from bindings. |
| draft | Draft ID, generation, source revision and site, immutable source snapshot or reviewed draft digest, proposed child, interface diff and parent overlay. Store provenance here and in the change receipt. Unfrozen draft IDs cannot enter an executable graph. |
| layout_revision and debug_plan | Independent geometry and breakpoints. Keep the caller's position and selection. Rebind rules only through a validated mapping to the new path. Preserve prior run pins. |
| command_receipt and existing invocation tables | Store conversion and adoption request IDs, actor, request digest and resulting identities. Use the runtime's call activation, return seal, consumption and attempt records for execution. |

These are fields on existing logical records. Extend the planned 003–005 migrations before release or append the next migration if already applied. Do not create an independent graph registry, mutable dependency graph, cloned Agent per call, new workflow language or schema 5. The design-time dependency index uses existing binding rows and is rebuildable. The executable graph is generated together with the bindings at freeze. A mismatch blocks execution. Importing a native graph builds the binding projection from pinned data without inventing missing configuration.

### Worked schema 4 example

Use `fixtures/graphs/candidate.json` as the original caller. The leaf `analyze` accepts base, outerRound and attempt and emits plan. The conversion fixtures contain the complete proposed parent, child and catalog mapping. The new parent node contains exactly the following five keys.

```json
{
  "kind": "workflowAgent",
  "workflow": {"id": "analyze-wrapper", "revision": 1},
  "in": {"base": "base", "outerRound": "outer", "attempt": "attemptNo"},
  "out": {"plan": "plan"},
  "next": {"completed": {"node": "implement"}}
}
```

The new child starts at `work`. Its local input IDs differ from the parent IDs. Its original handler, role and Skill pin remain intact. Its `done` edge points to an End handler that seals the typed plan. The test importer registers composition-conversion@1 with all composition-fixture@1 signatures unchanged and one additional pure End handler, fixture.sealPlan. Its input and output are the same PlanRef value on different data IDs. The file `binding.json` describes the catalog delta for this fixture. It carries no proof of the original binaries or caller authority. Verify exact existing implementation digests in the host catalog before changing the registry pin. Failure to prove this additive change blocks activation. The caller keeps its original data ID `plan` as the sole produced ID at that location in the new revision. Fresh runtime value versions are mandatory. End output IDs are child-local. The host-side outcome adapter maps the child's `completed` to the original public `done`. The raw parent's route is keyed by `completed`. Keep the public mapping in the catalog binding, outside executable JSON.

## 3. Conversion algorithm and configuration ownership

1. Resolve the selected site from the editable parent revision and expected generation. Check project scope, read, bind and edit authority. Refuse archived or running snapshots. Offer an independently editable draft when permitted. First save valid local edits to the parent draft with its generation check. Snapshot that exact generation as a private immutable draft dependency for conversion. Preserve invalid input for repair without falling back to the last published configuration. Never silently bind the catalog head.
2. Capture every configured field, including inherited defaults with their source release, the complete override set and opaque extension bytes. Prefer pinning the original definition and immutable release plus overrides. Leave inaccessible fields behind the host's opaque reference. If a host cannot preserve an extension or confidential reference losslessly, stop before changing the parent. A screenshot or a subset of known fields is insufficient.
3. Allocate a fresh workflow identity, separate from the original Single Agent ID. Create a draft Agent of variant Workflow referencing that draft. The child has an input boundary, one executable step bound to the full source definition and a typed Return boundary. Entry points to the original Agent step. Preserve port IDs, types, units, cardinality, optionality, projections, default semantics and exposure. Allocate independent local data IDs and explicit maps. Apply each transform once. Integrate registered End handlers only.
4. Stage replacement at exactly the selected parent path. Preserve inbound and outbound edges, externally visible node ID, layout, parent inputs, parent-owned loop feedback, result destinations and caller-only permissions. Keep a reversible origin map of old node path to wrapper and first step. Validate the proposed dependency closure, interface and authority before committing the conversion group. An incomplete or ambiguous mapping leaves a repairable draft with blocking diagnostics and no new runnable parent. A declared `partial` outcome is valid when fully mapped.
5. Commit the editor draft group and conversion receipt in one short transaction. Open its Workflow Editor immediately, select the original step, focus the inspector and expose **Add Node**. Run no provider, model, tool or external write during conversion. Undo removes the local overlay and restores the exact pre-conversion draft. Redo restores the same draft identities if still current. An independently saved reusable version stays available.
6. Freeze dependencies bottom up. Freeze changes to the original leaf as a separate revision or private fork when necessary. Save the child and Workflow Agent as immutable pins after validation. Explicit **Apply to this call** compares the parent head, source binding, draft generation, registry, policy and any required approval again. Publish the new parent revision, binding rows, audit record and receipt atomically. On failure a previously saved, unreferenced version is harmless. Never expose an unresolved parent pin.

| Configuration | Where it lives after conversion |
|---|---|
| Name, description, role, system and task prompts, template variables, model revision and parameters, tools, Skill revision, retrieval, memory policy, guardrails, output parser and extension configuration | Original first step by immutable reference and exact overrides. Wrapper display name starts from the source name and can change independently. Preserve conflict and omission semantics. |
| Secret IDs, grants, service identity and memory namespace policy | Keep references and restrictions. No copied credential values, historical session, hidden context, cached token, transient result or approval token. Check the caller, child and leaf intersection on dispatch. Require review if the changed invocation path changes memory visibility. |
| Retry, per-attempt timeout and handler idempotency | First step only. The wrapper adds no automatic full-child retry. Retry increments attempt under the same operation and inputs. A deliberate Loop repeat creates a new Round and operation. |
| Parent request deadline, cancellation, root limits, call-site policy and branch membership | Stay at the caller. Descendants can tighten limits only. Extra call and End activations count toward the existing budget. If the old limit becomes insufficient, flag it in preview and require explicit resolution. |
| Input projections, output selectors, outcome routes and validation | Keep caller wiring and external names. Bind the normalized child inputs to the leaf once. Publish each mapped output precisely once. A caller assertion on a public output stays at the boundary. A private handler rule targets the inner step. Mark ambiguous rules unresolved. |
| Prior trace, breakpoint history, approvals, feedback, usage and in-flight calls | Continue pointing to the old executable revision. Never copy approval authority to a new revision. New execution has its own call path and receipts. |

**Outcome compatibility.** In schema 4 a child returns only declared `completed` or `partial`. A standard one-outcome leaf needs a registered, type-compatible End and an explicit one-to-one binding translation. Compile each return key `r` to `old.next[publicOutcomeByReturn[r]]`. Validate that the map covers the complete return set and preserves every original public outcome exactly once for a direct conversion. The scheduler follows that raw route once. Translate the label only in the public receipt. Preserve any existing caller destination, including a Loop repeat or exit. If several semantic outcomes cannot be represented losslessly, keep conversion as a draft. Offer a reviewed typed discriminator plus caller Decision and Branch, or a revised public contract with explicit rewiring. Never silently fold error, reject or retry into success. Missing outputs on partial, changed grants, unsupported handler, required new port or incompatible public visibility block adoption. Transport errors follow Execution failure propagation.

**Legacy engine.** A schema 1–3 caller stays runnable through its own loader. Offer a separately versioned schema 4 migration with explicit pins, route preview and equivalence tests. For an engine with only V4/schema 2 support, retain editable drafts and return `COMPOSITION_UNAVAILABLE` before any dispatch or activation. Never insert a schema 4 node into an older document. Compatibility here means existing files and callers retain their behavior. The new executable path requires the composition capability.


## 4. Single-workspace editor

The right inspector offers **Convert to Workflow Agent** only on an eligible Single Agent. The default needs no wizard. Show the current call-site scope before the action. Enter the child on the same canvas, restore its zoom and selection on return, and keep the parent breadcrumb available. The converted view must immediately explain what was retained, where to add another step and how to return. Show the whole flow even if it has only one business step.

| Action | Required behavior |
|---|---|
| Add existing Agent | Filter accessible versions by compatible ports. Display ID, revision, interface, impact and permission delta. Pin the selected version and create a distinct call-site ID. Never share editable node state. |
| Create new Agent | Open the ordinary Single Agent inspector inline. Choose a model, one Skill and allowed tools, bind named data and save the new definition. A draft reference blocks execution until resolved. |
| Nest Workflow Agent | Select a reusable workflow-backed Agent by exact revision. Preview its dependency path. Recurse in the same workbench. A sibling may reuse the same revision. |
| Condition | Insert a Decision with a Boolean output, a Branch with explicit cases and a Merge where paths reconverge. Select the insertion arm. Require a destination for every case and type-compatible data on every incoming path. |
| Parallel | Insert a matched Fork/Join region. Assign independent arm activation IDs and an immutable input snapshot. Require disjoint outputs and an explicit named mapping at Join. One contribution per opened arm. Cancel or fence remaining work on failure under the existing group rule. |
| Loop | Select the region, entry, exit, finite limit, carry mapping and stop condition. A child Loop owns its own instance and local Rounds. Never encode a Loop as recursive Agent references. |
| Retry | Edit a leaf's existing retry policy. Additional attempts exclude the first call. Allow only classified transient failures with replay-safe effects. A lost external receipt triggers reconciliation. A retry is not a graph node. |
| Human approval | Configure an existing durable Wait with actor scope, evidence digest, timeout and approve, reject and expiry routes. An approval binds one activation and exact subject revision. A paused debugger is separate from a human wait. Continue cannot grant approval. |
| Data and Return | Use explicit named output → Data → input mappings. Support multiple outputs and fan-out. Insert on the selected control edge. Auto-connect data only for a unique compatible match. Keep existing consumers unchanged unless the author confirms a changed source. Require a sealed public output on every successful path. |
| Save and reuse | Save draft, validate, save an immutable version to the library, compare versions, review the impact and apply to this call. Open the original pinned version read-only when following a published reference. Choosing Edit creates a site-local draft. |

Preserve the original leaf as the first executable node immediately after conversion. Subsequent intentional moves, wrapping, deletion or entry changes are ordinary edits subject to validation. Distinguish the blank-graph creation path from converting a configured node. A denied request, invalid source configuration or failed write preserves the previous view and user edits. A successful pre-save stays saved. A valid source with an incomplete new mapping opens an editable conversion draft with activation blocked.

## 5. Versioning, cycles and transaction boundaries

- **Identity.** Resolve project-qualified aliases to an exact reference. Distinguish the Agent revision, underlying workflow revision, caller revision, site ID and runtime invocation. A revision never contains a floating binding. Authoring provenance is a non-executable link. Do not traverse it as a dependency.
- **Dependency edges.** Resolve each workflow-backed Agent to its underlying workflow before checking ancestry. Include calls inside all case arms, Loop bodies, disabled draft branches and nested graphs. Canonicalize alias chains with a visited set before traversal. Alias loops, missing pins and digest mismatches fail closed. The active ancestor key is the canonical project and workflow identity, regardless of revision. This deliberately prevents using an older revision of the same workflow to bypass the recursion rule. An original Single Agent is a leaf and creates no reference to its new wrapper.
- **Validation points.** Recheck on insertion, import, version change, freeze, binding commit and run admission. The scheduler also checks the actual invocation ancestry before dispatch. A speculative UI check never authorizes a save. Return an ordered path including workflow ID, revision, site and remediation. Mask restricted identifiers in user diagnostics and retain authorized audit details.
- **Depth.** Count the root as 1. Accept eight levels under the fixture policy. Reject the ninth before side effects. Check depth on every path, even when a shared subgraph was previously reached through a shorter path. Cache resolved immutable adjacency by exact version and digest. Do not use a global visited set to authorize a traversal.

```python
def verify(ref, ancestors, path, resolve, limit=8):
    wf = resolve(ref, tuple(path))  # Reauthorize this path even if resolution is cached.
    key = (wf.project, wf.workflow_id)
    here = path + [(wf.project, wf.workflow_id, wf.revision)]
    if key in ancestors:
        raise ValueError("REFERENCE_CYCLE", here)
    if len(ancestors) + 1 > limit:
        raise ValueError("CALL_DEPTH", here)
    for site, child_ref in wf.all_composite_calls():
        verify(child_ref, ancestors + (key,), here + [site], resolve, limit)

# At validation, traverse the prospective whole caller including the selected overlay.
# Start with verify(root_ref, (), [], resolve). Include the root in the depth count.
```

The resolver receives the authenticated root context and the ordered prefix ending at the incoming call site. Each site includes its branch and Loop containment within its caller. Verify the Agent and workflow pins, their digests and the remaining delegated permissions along that prefix. Resolve a shared definition's bytes once if useful, but calculate each caller's authority independently. For example, if only the left call has permission to use a required tool, checking it first must not let the right call pass. Validate leaf bindings under the same path policy. This traversal shows only the composite depth and cycle checks.

**Service commands.** Extend the draft service with `convertSingle(requestId, parentDraftId, expectedGeneration, sitePath, sourceDigest)`. Return `draftGroupId, parentGeneration, workflowDraftId, workflowAgentDraftId, firstNodeId, originMap, diagnostics`. Project and actor come from trusted context. Save any valid unsaved edit at the expected generation before sending the conversion command. Use the resulting generation and server-issued source digest. Keep the pre-conversion content for undo. Use existing validate, freeze, preview binding and commit binding operations for subsequent steps. No network service per Agent or separate mutation API for each node kind.

| Failure point | Observable result and recovery |
|---|---|
| Before draft transaction commits | Neither child draft nor parent overlay becomes visible. Retry with the same request key. |
| Commit succeeds, reply is lost | Reauthorize and return the saved IDs. Same key with different digest conflicts. On first success enter the Workflow Editor at Step 1. Receipt replay returns the original IDs and loads the current authorized draft without reversing later edits or undo. |
| Child saved, parent became stale | Keep the reusable pin and draft. No caller change. Rebase, revalidate transitive grants and request a new review before applying. |
| Approval or returned child arrives twice | Match activation, subject, attempt fence and operation key. Consume once. Reuse the same continuation and debit. Reject obsolete decisions. |
| Stop after a parent version change | Old live runs and historical reads use old pins. Rollback creates a later parent revision restoring only the selected binding after a new comparison. Preserve unrelated edits and historical receipts. |

## 6. Developer review and implementation order

| Finding | Decision | Verification |
|---|---|---|
| The previous conversion helper kept an inline child, rewrote outputs and left the parent selected. | Use a catalog pin and a local overlay. Preserve the full source and select the first step. | WFA-01 through WFA-04 |
| An implementation selector confused replacing the leaf with preserving it. | Split Convert, Use existing and Extract. Show a stable interface and an explicit return map. | WFA-05 through WFA-07 |
| A recursive Agent runner could bypass the workflow scheduler's leases, budget and approvals. | Compile both variants to the native operations. Use the existing T01–T15 transitions and existing Wait and effect ledger. | WFA-08 through WFA-11 |
| Global references risk accidental mass upgrades and indirect cycles. | Bind per site, freeze immutable versions, validate aliases and the entire active path, allow siblings. | WFA-12 through WFA-14 |
| A reversible UI operation can leave partial metadata after a crash. | Save the overlay group atomically, then separately publish the reviewed caller. Preserve legacy loaders. | WFA-15 and WFA-16 |

**Merge sequence.** M0 is unchanged. In M1 implement the two-variant contract, canonical snapshot, port compatibility and shared resolution under modules 01, 04 and 05. In M2 first implement convert and receipt replay, then the editor, pin selection, dependency walk, native compilation, child call and return. Add branch, parallel, Loop, retry and Wait controls using the existing runtime. In M3 verify authorization on resume, history, step into and out, recovery and single consumption. M4 exercises a reviewer composite and a performance composite. M5 tests one-site version adoption and rollback. M6 requires the sixteen conversion cases plus the inherited release gates. Keep all 22 original work cards. See Build_Order.json for owners and inputs.

**Scope of proof.** The browser demonstration uses local version snapshots, fixture model operations, a two-arm deterministic interleaving and an in-memory approval pause. Its export is a demo document. It is not a schema 4 import file. The separate JSON fixture and checker exercise the native storage shape, ID preservation and dependency rules. Only the product implementation can establish real authorization, crash-safe publication, asynchronous workers and provider behavior. Never use either demonstration as production evidence.



## 7. Delivery checklist for implementers

| User-visible requirement | Implementation owner | Release checks |
|---|---|---|
| Preserve every configured setting and begin with the original Agent | 01 Library, 02 Adapters, 03 Skills, 05 Agents | WFA-01–04 |
| Enter the same workspace, add an existing or new Agent and reopen a nested workflow | 05 Agents, 06 Canvas | WFA-01, WFA-05–06 |
| Keep the external interface stable with typed returns | 04 Data, 05 Agents, 07 Runtime | WFA-03, WFA-06–07 |
| Support explicit decisions, parallel arms, bounded repetition, retry and human gates | 06 Canvas, 07 Runtime, 09 Debugger | WFA-08–11 |
| Pin shared versions, detect cycles and support one-site upgrade or rollback | 01 Library, 05 Agents, 08 Inspection, 10 Evaluation | WFA-12–14 |
| Retain prior loaders, recover lost responses and prevent stale writes | 07 Runtime, 11 Architecture | WFA-15–16 |

**Minimum adoption evidence.** Execute the original caller and unchanged wrapper with identical approved fixture inputs. Compare handler identity, normalized input content, model settings, exposed tools, per-leaf dispatch count, public values, mapped outcome, downstream route and externally observed effects. Compare immutable version contents independently of freshly allocated IDs. Record new child identities and any additional scheduler budget. Repeat after a restart. Repeat after editing a single pin with a sibling still using the original version. Keep a failing example for each rejected conversion category.

**Prototype and production differences.** The [Studio demonstration](../../pages/Studio.html) applies edits to a local draft immediately and stores local versions in browser storage. The demonstration supports an active two-arm pair with one Agent in each arm, a bounded retry simulation on a Single Agent, local approval and a case-specific editable Result. The production design additionally requires per-project immutable storage, draft publication with compare-and-swap, authenticated evidence, crash-safe waits, real worker concurrency and arbitrary valid regions. Treat the demonstration as a way to test interaction, never as an alternative serialization or authorization system.

## 8. Conversion and runtime checks

**Lost response.** Key a command by project, actor, command kind and request ID. Compute its digest over the full normalized request including draft, expected generation, ordered site path, source digest and any command-specific pins. After authentication and current authorization, check for a receipt before evaluating the old generation. An identical request returns the same authorized identities, even after the first write advanced the generation. A different digest conflicts. Never restore an overlay that was subsequently undone. If no receipt exists, compare current generation, binding and source inside the write transaction. On a racing first commit, roll back and resolve the winning key again. Adoption uses a separate receipt and generation check.

**Defaults and projections.** A missing optional argument remains absent until the original public default is evaluated. Preserve explicit null where nullable. At the boundary record input presence, the projected immutable versions and their origins. Pass these through the wrapper without repeating defaults, selectors or transforms at Step 1. A default-free absent input may flow only to a port that accepts absence. Do not wait on a producer for an unbound optional input. The End projection and the parent output adapter must have one declared owner for each transform. Validate both sides before any dispatch.

**Return and retry.** A child inside a caller Loop may complete via a parent repeat or exit. At T08 publish the mapped parent versions and selected route with a durable pending transfer. Apply T09 for a permitted repeat, T10 for a root Loop exit or T07 for an enclosing child exit. Apply the transfer once under the same activation, either in the same commit or by consuming the pending transfer. An interrupted delivery must not create a second child or next Round. Distinguish a recoverable infrastructure retry from a fresh business repeat. A child failure, revoked delegation or undeclared result cannot reuse a successful route.

**Approval routing.** For the local schema 4 acceptance profile, register a Wait handler with `event` equal to `human.decision`, `correlateBy` equal to `["waitId","subjectDigest"]` and a positive integer `timeoutSeconds` in its `config`. Bind the typed subject and evidence through named input ports. Resolve the eligible reviewer policy from the pinned binding. The host publishes exactly one typed resolution record for the winning outcome among `approved`, `rejected` and `expired`. Require explicit destinations for all three outcomes. A record is evidence of a resolution. The authority to dispatch belongs to the separate host grant in [Execution T13](Execution.md). Preserve the existing schema 2 PR Wait and its outcome names. Adding work on one route must leave the other two destinations unchanged.

**Unsupported outcomes.** If a leaf has three semantic outcomes, a simple `completed` / `partial` renaming cannot retain them. To adopt a discriminator design, first review the changed interface and caller graph. Use an approved enum output, route every admissible return through a caller Branch and validate output availability on each route. Until that review succeeds, retain an invalid draft. Never discard an original route.

## 9. Domain calls at M4

Run both published schema 2 templates unchanged as the reference. Then exercise the two calls below in separate schema 4 test graphs using the same registered leaf implementations, policy checks and gate logic. Use named data ports and a pinned compatible test registry. A caller with a legacy state path needs an explicit typed projection. Never place a `workflowAgent` in schema 2 JSON or label a single call test as migration of the full template.

| Selected leaf | Mapped inputs and sealed return | Independent consumer check |
|---|---|---|
| `wiki.source_review` | Supply the authorized batch, question IDs, scope and permitted source access through delegation. Return only the typed assessment reference for the authorized gate. | Validate reads, searches, role, leaf binding, operation and accepted attempt at the original reviewer. A private query or rationale must never enter the public Writer projection. |
| `perf.propose` | Supply a pinned baseline, scoped profile and workload inputs. Return the typed proposal batch and coverage reference for selection. | The selector independently checks feasibility, prior dispositions and the reservation. Reject an Analyst response that attempts to choose the route or reserve a slot. |

First run the leaf directly. Then convert that one site and rerun with equivalent inputs. Both fixtures use the leaf’s `done` outcome, a pure End that seals its permitted projection and the binding’s `completed` to `done` map. At T08 record the parent version and its derivation from the child seal. Preserve the original producer’s identity through the mapping. The trusted gate resolves the exact staged record under that identity. Neither a wrapper receipt nor another leaf’s matching payload proves a reviewer read. Crash after sealing and redeliver to verify one parent handoff. Deny a sibling’s reference, a stale attempt and an unauthorized projection before the consumer acts.
