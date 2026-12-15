# One workspace for design and debugging | V13.0

## 1. What the user can do

An author can start on a blank canvas and explain a failed check down to the exact input version without navigating away. Provide one routed workspace with a persistent project, graph viewport, execution selection and unsaved draft. Opening a child, editing a Skill, comparing Rounds and viewing recovery must keep this shell. A second page requires an explicit product decision before implementation.

| Region | Design | Live or recorded run |
|---|---|---|
| Top bar | New, Open, Save revision, Validate, Undo, Redo, Run, Debug | Run selector, state, check verdict, Continue, Into, Over, Out, Stop, History, Fork |
| Left dock | Searchable Data, Agent, Task, Decision, Branch, Merge, Fork, Join, Loop, Wait and End stencils. Human approval presets use Wait. Reusable resources remain visible | Invocation tree grouped by Loop instance and local Round. Show branch and retry badges |
| Center | Pan, zoom, snap, connect by drag or keyboard, collapse and expand, breadcrumb | Same node IDs with Combined, Data, Computation or Control highlighting and a distinct execution pointer |
| Right inspector | Contextual schema and value editors, role bindings, expressions, feedback, limits, rules | Inputs, outputs, versions, selected route, checks, wait reason, attempt details, allowed commands |
| Bottom dock | Diagnostics and mapped source locations | Collapsible and resizable timeline, event log, comparison, tests and recovery status |

Keep inspectors in the dock. Let long editors expand inside the workspace. Reserve a modal for destructive confirmation or a task that demonstrably cannot fit. Restore focus on dismissal. A narrow display uses one dock at a time and keeps the graph selection. Keyboard users can create connections, select a rule, run a step and return through the breadcrumb. Give each status a text label. Start with a visible workflow name, save state, validation count and explicit distinction between the draft revision and pinned run revision.

**Approval in context.** In the same inspector show the exact pending subject, evidence revision, requested action, deadline and current eligibility. Offer Approve and Reject only to an authorized reviewer on the live selection. Show an admitted response as pending until T13 resolves. Reopening a resolved request shows its permitted receipt. Continue, Step and selecting a historical decision cannot answer the request. A default stop must be shown as a stop. Draw a continuation edge only for the actual configured destination.

**Selection reducer.** Keep draft focus and execution focus independently. A run selection carries view run, owner, authorized cursor, as-of commit, invocation path, Loop and Round IDs, operation, attempt, event and optional value version. Resolve them server-side from the cursor. A selection change increments a client request generation. Discard late responses from a prior generation. Every panel renders the same authorized cut or a loading state. A pinned selection stays fixed when other arms advance. Follow Live explicitly returns to the head. Access changes clear cached panels and comparisons before reload. Historical focus disables live commands and never grants a worker lease.

**Round navigation.** Group Rounds by the invocation and Loop instance that own them. In each row provide Entry and Result controls. Entry selects the start event. Result selects the closure event for the same Round and stays disabled with an explanation when no authorized closure is available. For a finished recording, navigation may index all locations the viewer can inspect. Keep results and status scoped to the selected commit. The selection uses immutable IDs. Display labels such as R6.5 cannot be parsed into keys.

Keep the same inspector for all four run views. Combined overlays the three focused views on the canvas. For UIX-04 cycle through the three focused views at one pinned event. For TRC-04 include Combined as well. Data lists the bound input versions and any published observations, retained values and returned outputs. Computation lists node activations and attempts through this commit. Control shows requested and effective routes, reason and remaining iterations when recorded. Show pending only when a producer could still publish at this point. Distinguish a skipped producer, a proven optional absence and an expired record. Preserve zero, false, null and authorized redaction indicators. Hide the existence of a restricted item where required by policy. Opening a version selects its producer under the same authorization. Back restores the previous selected event, focus, view and draft. Switching a rule in a teaching example never rewrites recorded history.

**Acceptance example.** In the [seven-Round recording](../../pages/D31.html), select the R6.4 close and R6.5 entry at commit 44. The former retains 80 µs and reports zero savings. The latter has a fresh input of 80 µs and no sample. At commit 50, the child has 76 µs while its caller still has 80 µs. The parent receives 76 µs at 52. At 59 the execution completes with 69 µs and the required R6.5 check remains failed. Repeat the selection after revoking access and confirm that the server returns no restricted locations or values.

## 2. Graph authoring

1. Drag a definition onto the canvas to create a binding. Resource definitions, layout and workflow revisions remain independent. A leaf Agent resolves its explicit Skill, model and tools under its current role. A workflow Agent pins a child interface. Composite calls create no model context. A Skill can be reused only through an explicit authorized binding. Moving or duplicating a node never copies private context or expands authority.
2. Each graph-visible output has its own typed Data node. A consumer can bind many named inputs. Fan out one immutable version to multiple readers. Use an ordered collection constructor for multiple sources at one list port. Use Merge for alternatives and Join for enabled parallel arms. Keep control edges visually distinct with labels. Rendering a control token never manufactures a data producer.
3. Click a Data node to edit type, structure, fields, initial values, visibility and mapping. Provide a tree or table for records and lists, a text or Markdown editor for documents and a reference plus metadata editor for binary artifacts. Show optional fields, unit and explicit missing versus null. A document can have typed metadata and immutable content. Validate references on save and access. An output sample is only a preview. Editing a produced result requires a new producer revision or an authorized simulated fork.
4. Add an optional field to a draft and show the producer/consumer impact before saving. Keep old projections unchanged. New consumers opt in by field ID. A required-field addition without a valid binding, a changed unit, a dropped selected field or a wider audience blocks adoption. Retain the draft, pinpoint the incompatible ports and offer explicit remapping. A saved run keeps all prior mappings. Never forward an entire evolving record by default.
5. Wire Decision to typed operands, expose its Boolean, then connect Branch to named control routes. Validate completeness and reachable data on every route. A Loop owns initial slots, iteration output, repeat destinations, feedback, exits and limits. Its body can contain pinned Agent calls. Round is a runtime record. Do not add a Round stencil or an Agent that decides which interpreter instruction to run.
6. When grouping an inner Loop, preview the named boundary and conversion to a pinned private workflow. Preserve IDs through a source map and use the [schema 4 call contract](Composition.md). Reject implicit capture of an outer mutable slot. If conversion cannot preserve routes, authority, limits or effects, keep the draft with a location diagnostic. No invented schema or flattened counters.

## 3. Rules and live commands

Use a separate immutable debug plan pinned to an executable plan and caller path. Store rule revisions in host metadata. A new plan applies to a new run or a compatible fork. Existing runs retain their pins. Use [selection.json](../reference/selection.json) as the concrete rule and cursor example. The assertion inherits exactly the listed selector fields. It cannot inherit the before predicate, hit policy or phase.

**Rule validation.** Validate an accessible path, phase, operand, scalar type, operator, unit and scope at save and launch. Resolve the full ordered path of call sites, Loop definitions and local ordinals, branch ancestry and stable node ID. An omitted ordinal matches every iteration at that level. A missing level never means a wildcard over arbitrary ancestors. For a reused child, require the call site. Before reads frozen inputs. After commit reads committed outputs. Support eq, ne, lt, lte, gt and gte under [Native](Native.md) comparison rules. Reject executable expressions, private values, mismatched units, inaccessible selectors and future outputs at a before stop. A history preview has no execution effects.

**Evaluation.** Evaluate all applicable rules in stable rule-ID order as part of publishing the boundary. Persist the rule revision, phase, operand references, verdict, reason and continuation. One held continuation can name multiple matching rules. Resume consumes the matching set once. A conditional breakpoint with an unavailable optional input records unknown and does not match. A required missing operand of a business operation prevents dispatch. Observe assertions on committed results. A required failure or an unexempted unknown or skipped result prevents a passing check verdict. Distinguish a recorded failure from a run that failed to execute. A workflow changes its route only at a declared control gate. At End, report a verdict without creating a phantom successor to pause.

**Command envelope.** Bind authenticated project, actor and permissions on the server. Require request ID, run ID, expected head sequence, generation, command and, for a held step, opaque gate token. Resolve the token to a scope, continuation, phase, matched rule revisions and expiry. Check current rights before returning a prior receipt. Apply [Execution §4](Execution.md) receipt and compare-and-swap ordering. Return a committed receipt with head, generation, run status and authorized cursor. A step can remain pending through many commits. Reconnect using the receipt and re-read the current step status. Never retry a mutation under a newly generated ID after a lost acknowledgment without resolving the first request.

| Command | Required transition | Next visible stop |
|---|---|---|
| Debug | Validate plan, pins and limits, launch once with debug plan | First matching rule or terminal result |
| Continue | Consume the exact gate and release the continuation | Next independent hit, wait or terminal state |
| Step Into | Consume gate and persist a scope-specific step intent | First eligible child entry before dispatch. For a leaf, its next committed result. After a result, the next eligible before boundary |
| Step Over | At a before stop, advance the selected operation including descendants. After a result, advance to the next caller-level before boundary | Hold the successor after the selected operation commits. For a call, wait through parent consumption |
| Step Out | Advance until the containing invocation returns | Hold the parent's successor after consumption. Disable at root with a reason |
| Stop | Fence generation and drain obligations under T15 | Terminal or reconciliation view, with the last verified value |
| Previous, Next, Replay | Move only the authorized history cursor, using local Loop instance for Round navigation | The requested existing position. No dispatch or clock change |
| Fork execution | Preview and confirm a safe sealed outer boundary, original cutoff, pins, overrides and remaining budget | A new run with inherited prefix and freshly executed suffix |

**Interruptions.** Persist step intent with origin operation, invocation, target condition, arm and generation. An earlier rule stops first and clears the step intent with an interrupted reason. A wait or backoff suspends the intent and keeps the original deadline. Wake only on the authorized event or timer. A retry remains part of the same logical operation. A once-per-operation rule cannot hit again on retry. Explicit per-attempt rules include the next attempt number. A terminal result, cancellation or failed call ends the intent with its reason. If the target and another rule coincide, emit one gate with both reasons. Never skip an approval, prior wait or policy check.

**Parallel arms.** Default to an arm-local hold. Independent arms continue. A Join cannot consume the held arrival early. Stepping into a Fork holds the newly enabled arms before dispatch and asks for an arm selection in the inspector. Keep separate continuations for other arms. Over a Fork waits for its matching Join. Focus on a paused sibling to resume it. A requested run-wide hold prevents new dispatches in every arm, records work already in flight and lets committed results settle. Display the achieved scope explicitly. A pause retains no worker. Expiration at or after the deadline cancels under T15 for this release. Recheck authority even when resuming from the same window.

| Error | Response |
|---|---|
| stale_head or generation_changed | No state change. Refresh the authorized head and require a fresh decision |
| request_conflict | Reject changed payload under one request ID |
| gate_expired or gate_consumed | Do not dispatch. Resolve expiration once or show the prior resolution |
| forbidden or inaccessible cursor | Clear protected details, even counts and hints. No existence oracle |
| unsafe_fork or missing_snapshot | Keep history readable where authorized and show a permitted earlier entry if available |
| unsupported_profile or invalid_mapping | Preserve the draft and point to the first offending location |

## 4. Interface ownership

| Producer → consumer | Hand off | Consumer invariant |
|---|---|---|
| 01 → 02, 03, 04, 05 | Scoped immutable definition, revision, digest and grants | Resolve exactly the approved binding. Reject floating or conflicting adoption |
| 02, 03 → 05, 07 | Adapter capability, leaf package digest, role, loader receipt and tool grants | Use a fresh context for each leaf, with no automatic Skill, prompt, memory or credential inheritance |
| 04, 05 → 06, 07 | Typed public port IDs, projections, outcomes, unit, visibility and digest | Use the same validator at design, import and launch |
| 06 → 07 | Pinned executable graph, entry, budgets, source map and separate debug plan | One engine owns control and sequencing. Saving layout cannot change execution |
| 07 → 08 | Ordered commits, activations, versions, links, gates and redaction checks | Read a consistent authorized cut without executing handlers |
| 08 → 09, 10 | Selected immutable event, owner, cutoff, exact ancestry and visible evidence | A history cursor cannot serve as a live token |
| 09 → 07 | Authorized command or confirmed fork preview | One receipt per command identity. No duplicated work after reconnect |
| 10 → 07, 08 | Pinned typed check definition, result and versioned evidence | Commit with result publication. Report independent business outcome and check verdict |
| 01–10 → 11 | Build identity, fixture pins, receipts, executed commands, observations and gaps | Reject a claim that lacks evidence from the relevant boundary |

## 5. Two end-to-end scenarios

**Evidence review.** Apply [Wiki](Wiki.md) to every submitted source revision and every active factual claim. Verify the original location, authority, scope, freshness and conflicts with independent read receipts. Require an exact, still-valid approval for each active claim at publication. Reuse an unchanged approval only under the domain contract. A stale source returns to Researcher and invalidates dependent claims. A wording defect returns to Writer. Keep unsupported scope explicit in a partial result. Block publication of the invalid draft. Reviewers never transfer their Skills or private notes with the findings.

**Optimization.** Use [Execution §1](Execution.md) for the nested example. Display an accepted 5% improvement at 76 µs and a failed 70 µs assertion together. Stepping out reaches the public return. Continuing the declared repeat binds a fresh 76 µs baseline for outer R7. R7 reaches 69 µs. The earlier required failure remains visible. The [production performance workflow](Performance.md) additionally enforces measurement validity, PR review and promotion obligations. The synthetic runtime example proves none of those external actions.

## Workflow Agent conversion

From an editable Single Agent choose Convert to Workflow Agent. Automatically enter the child, select the preserved original step and show Add Node, Save version and Back to caller. Keep layout and history in one workspace. See [Conversion](Conversion.md) for the conversion command and its invariants.
