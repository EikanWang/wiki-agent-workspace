# 08 · Run Inspector and iteration history

**Release V13.0 · Required for every executable workflow.** A user can select any authorized run, open any recorded iteration of any Loop and see the values, operations and decisions that produced its outcome. The same selection drives the canvas, result list, event timeline, lineage and details. Inspection works while the run is active, after it finishes and after a restart.

## 1. Start from the user's question

A user opens the second optimization round and asks why the input was 76 µs. Following that value takes them to the first round's verified output, then to the accepted local attempt. The earlier observation of 99 µs is visible to the authorized auditor inside the rejected attempt. It never became the outer baseline. The user can return to the original selected node and see why the next route was taken.

The [three-level project](../contracts/Composition.md) defines the computation. The [expected views](../fixtures/inspection/expected.json) and [interactive example](../../pages/D29.html) illustrate inspection. They contain synthetic data. Use the application's normal scheduler, trace store and authorization checks for acceptance.

## 2. Selection and navigation

1. **Choose a run.** Show project, pinned revision, run ID, start time, execution mode, status, terminal reason if present and last verified result. Include running, waiting, completed, partial, blocked and failed runs. A saved selection resolves the original graph, layout where retained and execution bindings under current access checks.
2. **Choose a Loop instance.** Show the invocation tree with caller and child, enclosing iteration, Loop path and branch arm where applicable. Expand one call at a time. Reusing a child at two sites or invoking a Loop twice creates distinct entries. Show non-loop work in the enclosing invocation, including work before and after a Loop.
3. **Choose an iteration.** Show one row per actual entry, starting at 1, with status, permitted start and end times, duration, key inputs, verified result, outcome and next destination. Include incomplete and interrupted iterations. Offer direct number entry, filtering, pagination and previous/next at the same level. A numerical limit is never evidence that an iteration ran.
4. **Inspect a step.** Selecting a node, value, connector, result row or event updates all panes without changing the selected run. Provide a keyboard-accessible list equivalent to the canvas. Display causal predecessors and successors. Open a nested call at the correct invocation. Return restores the prior selection, scroll, zoom and filters.
5. **Move through time.** The default view is the end of the selected iteration, or its latest committed point while open. Provide step backward, step forward, jump to a recorded event and return to the iteration summary. Display the as-of position. Hide later values, decisions and descendants until their recorded position. A cursor before a decision must not mark an alternative skipped yet.
6. **Follow or pin.** Follow the newest activity only when enabled. Selecting an earlier iteration or stepping backward pins the position. New activity shows an update indicator while the selected snapshot stays fixed. Resume following explicitly. Freeze both sides of a comparison. Refresh on permission changes even for a pinned view.
7. **Compare.** Choose two iterations in the same Loop or two compatible scopes in different runs. Align by stable definition path, call site, public port or field ID and arm. Ignore volatile invocation IDs for alignment while retaining them for navigation. Require a choice for ambiguous matches. Show input, parameter, version, output, route, duration and effect differences. Label added, removed, skipped, unavailable and incompatible separately. Identify the first observed divergence in comparable order. For parallel incomparable differences show the independent differences. Do not infer a cause from timing or an unmatched setting.

Keep filters and selections in the application state. A restorable link carries opaque identifiers and a read position only. It grants no access. A missing or expired selection must show a diagnostic and must never silently open the latest run.

## 3. Combined inspection and three focused views

Authoring offers Combined, Data and Control. In inspection mode add Computation as the fourth choice on the same canvas. The three focused views share one selection with Combined. This changes no graph schema or authoring behavior. Each view is derived from the same pinned graph and recorded execution. Switching focus preserves the selected path, step, iteration and time cursor.

| Focus | Display on the canvas | On selection |
|---|---|---|
| Data | Every declared input and output, values carried in and out, branch-specific availability, version identifiers and producer-consumer links | Open the actual typed value or permitted document, table or artifact. Inspect unit, binding projection, version, source port, immediate readers and feedback mapping. Walk in either direction across authorized boundaries. |
| Computation | The operations that ran, including deterministic tasks, Agents, child calls, tools, waits, validations, returns, failed attempts and retries | Show effective handler, model, Skill and tool identities as applicable, public arguments, results, start and end, wait and execution time if recorded, attempt status and evidence receipts. Show how the recorded input became the recorded output. |
| Control | Active path, skipped alternatives, decisions, fork arms, join arrivals, wait events, repeat, exit and any override | Show the recorded condition, typed operands, operator, result, selected label, requested destination, applicable limit or gate, actual destination and reason. For an Agent outcome show the recorded structured rationale or evidence when available. |
| Combined | Overlay value links and the executed path on the original canvas. Distinguish computation steps from data nodes. | Highlight the selected step, its inputs and outputs, and its preceding and following control transfers together. |

Render a result list for **every** authorized producer and port in the selected scope, including unused outputs. An aggregate final result cannot replace it. Keep observed samples, proposed changes, validation decisions, committed output values and externally confirmed effects distinct. An accepted node transition can legitimately record a rejected candidate. No inner-only sample becomes a parent output through inspection.

Use clear text and shape cues for dormant, waiting, eligible, running, retrying, committed, failed and skipped. A skipped or failed node has no invented output. Preserve explicit null, false, zero and empty values, optional absence and missing data. An open operation can have pending outputs. Explain wait prerequisites, active deadline, resolved event, timeout and retry reason when visible.

## 4. Producer and reader contract

The runtime owns trace facts. Use the existing [transaction and recovery rules](../contracts/Core.md), [native scheduling rules](../contracts/Native.md) and [invocation scopes](../contracts/Composition.md). An implementation can project the following logical records from existing durable state. A separate event database is optional.

| Record | Required identity and evidence |
|---|---|
| Run | Host and project scope, run ID, execution mode, immutable graph and dependency pins, ordered commit sequence, status, reason, verified result and trace availability |
| Iteration | Run ID, invocation ID, Loop path, Loop activation ID, one-based iteration, enclosing call and iteration references, applicable arm, initial versions, entry position, close position if any, final bindings, requested and effective transfers, reason and budget before/after |
| Operation | Activation ID, logical operation ID, transport attempt, node path and binding, phase, source event IDs, actual input and output version maps by port, observed outcome, decision or wait details, error category, effect receipt references and permitted timing |
| Value | Immutable version ID scoped to a run, data ID, type and unit, origin, producer activation and port or initial source, lineage links, visibility and inline data or versioned artifact reference |
| Event | Stable identity and order, owning scopes, event kind, operation or transition reference, causal predecessor IDs, observation time when known and commit time. Several facts in one atomic commit may use a stable ordinal. |

**Write invariants**

- Persist the facts needed to reconstruct a committed transition with that transition, or through the same durable transaction's outbox. A crash cannot leave a visible route without its committed outputs. Keep all facts from one transaction visible at the same as-of boundary. Publish read indexes idempotently. Expose the last fully indexed position if indexing lags.
- On entry capture the actual initial or feedback bindings. On exit record the requested transfer and effective transfer, including a denied repeat or an error. On a repeat with explicit feedback, relate the new current-slot version to the preceding committed source. A copied equal value may have a new identity. Keep schema 2 carry fields, schema 3 slots and schema 4 child calls under their own execution semantics.
- Represent a transport retry under the same operation, input bindings and iteration. A business repeat opens another iteration. A child retry loop consumes its own local iteration. Joining, resuming a wait, duplicate returns and crash recovery cannot introduce an extra iteration or successful output. Preserve individual failed attempts and sanitized error facts.
- Store parent call, child entry, child exit and consumed return as linked records. Distinguish a sealed child from a consumed parent return. Preserve parallel arm identity and causal links. Commit sequence is a stable presentation order. It does not assert serial dependency between independent arms.
- Never recalculate historical control using a newer rule, model, graph, data store head or current threshold. Explanations reference recorded facts. If the old rule, input or outcome is missing, label the gap. If an execution is still open at a crash, show the last durable phase and recovery status.

**Logical reads**

| Read | Request | Result |
|---|---|---|
| List runs and scopes | Authorized project or run, optional caller and Loop, filter, page cursor | Ordered permitted summaries and a snapshot cursor |
| Read iteration | Run, invocation, Loop activation, iteration, optional as-of commit | Pinned graph overlay, results, execution states, transfers, availability and authorized event anchors at one consistent position |
| Read timeline | Scope, as-of position, earlier or later page cursor, optional node or arm | Ordered events, causal references, selection coordinates and continuation |
| Inspect value or operation | Authorized version or operation and attempt, position, direction and page | Typed payload or safe reference, inputs, outputs, sources, consumers, decision, effects and child or caller links as relevant |
| Compare | Two complete selections with fixed positions | Aligned entries, differences, incompatibilities and navigable evidence on both sides |

Index by run and scope, iteration and event position. Resolve producer and consumer links by value version. Support direct selection of a late iteration without replaying prior work or downloading every payload. Page large tables, documents and artifacts. A historical navigation link that moves to a later event must explicitly change the position. A cursor is bound to the query and authorized scope. Reject stale pages after a selection changes.

## 5. Privacy, recovery and verification

Recheck current access on each read, comparison, artifact fetch, deep link and export. Apply restrictions to derived decisions, counts, routes, timing, search and suggestions. Return only an authorized projection. Use opaque cursors when raw sequence gaps reveal hidden events. Do not expose private model reasoning, credentials, unrelated prompts or private reviewer notes. Show validation rules, approved reason codes, permitted evidence and observable inputs and outputs. Restrict raw assembled messages to authorized test instrumentation. Viewer privileges never grant an Agent additional input.

Keep historical views read-only. No navigation or replay can invoke a model, re-run a tool, create a PR, advance a Loop, change a timer or publish. A new simulation is an explicit separate run with origin and overrides. Live reruns use fresh authorization. Retention follows host policy. Mark legitimately expired or never-recorded evidence as unavailable where permitted. Do not substitute a later value. Old projects remain readable even if granular history was never captured.

**Verify** [OBS-01 through OBS-03](../acceptance/Product.md) and [TRC-01 through TRC-14](../acceptance/Inspection.md). Compare actual runtime events, application views and stored state with an independent oracle. Run both domain workflows. The demonstration page is a design reference with selected interactions and cannot satisfy runtime acceptance.

## V13.0 integration | Selection

Pin owner and view run, event, cut and optional version. Recheck visibility for each projection. Test stale responses, child seal versus parent return and the absence of future versions in every panel.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 records operation inputs and outputs. M2 indexes data, computation and control history. M3 binds all three projections to the same commit cut.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Correlate original site, converted call, child invocation, local Round and attempt. Keep each historical snapshot pinned to its own versions.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
