# Agent Systems · A general visual designer and debugger

**V14 product correction · Implementation contract for the development team**

## 1. What must ship

A user opens a blank project, designs a workflow the developers have never seen, runs it, stops inside a reused Agent and traces the result back to the exact input that produced it. Editing a wire changes the next run. The previous run still opens on the diagram that actually executed.

**The deliverable is one workbench.** Its primary document is the user's project. A project has a selected root workflow, referenced component definitions, site bindings and layouts. Nested workflows are part of the same reachable dependency graph. One canvas shows the current scope. The same node, port and edge identities connect construction, validation, execution and debugging. A screen that can play a recorded example but cannot run the user's edited graph fails this contract.

The earlier guide is useful as a catalog of checks. Its local executor includes fixed handlers, measured sample arrays and question-specific responses. That can illustrate expected behavior for a named scenario. It cannot establish that a new diagram determines execution. The acceptance test in Section 6 removes every supplied workflow and recording before starting.

### Authority and boundaries

V14 sets the product entry point, integration order within stages and cumulative acceptance gates. The [existing implementation baseline](../baseline/V13/Greenfield.md) still owns repository setup, infrastructure and stage dependencies. [Shared](../baseline/V13/contracts/Shared.md), [Native](../baseline/V13/contracts/Native.md), [Composition](../baseline/V13/contracts/Composition.md) and [Conversion](../baseline/V13/contracts/Conversion.md) govern graph and binding formats. [Execution](../baseline/V13/contracts/Execution.md) governs durability and recovery. [Workbench](../baseline/V13/contracts/Workbench.md) governs interaction. All inherited required checks remain in force.

| Layer | Use it for | Implementation boundary |
|---|---|---|
| Product | New authored projects, durable runs, recovery and access control | Existing schema 4, one compiler and one scheduler. Use the specified compatibility loaders for schemas 1–3. V14 identifies this product direction. |
| Offline example | Trying graph edits, local deterministic operations and debugging without credentials | `graph-lab/1` is a separate teaching format. Its expressions, inline rules, identifiers and event positions are local. Its browser state has no authority to grant access or approve a product action. The fixture may fail on Loop exhaustion. Native plans always publish and route that outcome. |
| Earlier fixtures | Compatibility and regression evidence | Load on explicit request through the appropriate test adapter. Keep them out of a new user's project and out of the execution engine's decision logic. |

Never pass example JSON to the native loader as schema 4. No translation is required for initial delivery. A future importer must explicitly resolve every pin, permission, typed port, return, rule and Loop boundary, then validate equivalence or reject the affected construct. Never execute arbitrary code from imported text.

## 2. One place to work

The default entry opens **New project** or the last authorized project. The empty canvas offers **Add input**, **Add Node** and **Open project**. A template creates an ordinary editable project. A gallery, training index or case selector cannot be the required path to Run.

| Surface | Author a graph | Inspect the same graph |
|---|---|---|
| Left library | Find versioned Data types, Skills, Models, Tools, Agents and workflows. Drag, click or use the keyboard to bind a component. | Show the versions actually loaded and the selected invocation stack. Keep inaccessible dependencies concealed. |
| Center canvas | Place nodes, connect ports, move, group, zoom, undo and redo. Show Combined, Data or Control. Open a child in place using the breadcrumb. | Render the frozen revision and its source map. Highlight executed, waiting, skipped and failed edges. Add Computation focus. Pin the exact occurrence when a definition runs repeatedly. |
| Right inspector | Edit the selected definition or its call-site binding. Display scope, affected callers and validation errors. Offer **Open bound Skill**, **Convert to Workflow Agent**, **Open Workflow Editor** and **Add Node** where applicable. | Show inputs, outputs, producer links, effective route, attempt, rules and permission-filtered evidence at the selected commit. Navigate to either end of a data dependency. |
| Bottom history | Show validation issues linked to the offending component, field, port or route. | Select run, invocation, arm, Loop instance, Round, operation, attempt and event. Compare two occurrences. Keep a historical selection fixed until **Follow live** is chosen. |
| Top controls | Save, validate, freeze, Run and Debug operate on the active root and its reachable dependency closure. Clearly show the root while editing a child. | Continue, Step Into, Over, Out, Stop, replay, compare and fork operate on explicit execution targets. Explain disabled controls. |

A modal is reserved for a task that cannot fit the inspector. Preserve the parent viewport, draft, focus and selected call site across nested edits. Opening a reusable definition identifies every affected binding before adoption. Entering a run restores its original layout or a compatible view keyed by stable IDs. Returning to the draft restores unsaved edits. Coordinates and folding can change without a new executable revision.

Maintain one selection in the shell. In design mode it carries project, root draft and generation, ordered site path, selected node or data ID, port and focus. In history mode it carries run, pinned revision, exact event identity, authorized commit cut and focus. Each panel derives its view from the same selection. A live command additionally needs the current held continuation and state version. A historical selection cannot accidentally resume a different activation.

## 3. Composability rules

### Definitions, bindings and execution instances

- A **definition** is reusable. Identify it by project, kind, stable ID and immutable revision with a measured digest. Draft edits never rewrite published bytes.
- A **binding** places an exact definition at an owner revision, full site path and slot. Store field projections, overrides, grants and dependency pins. A caller may opt in to a new revision after compatibility preview. Sibling sites remain pinned.
- An **instance** belongs to a run and a concrete activation. Two uses of one Agent have distinct invocations, local state and observations. A retry retains the operation ID and bound value versions while creating a new attempt. A Loop repeat creates a new Round and new activations.

Use the existing catalog, binding records and revision store. Preserve graph-local IDs and resolve their meaning through the owner revision and call path. Never resolve a runtime location by display name, screen coordinates, latest revision or last matching Round.

### Nodes and connections

1. **Data.** Every emitted port owns a distinct typed Data node, even when compact display folds it into the producer. Support records, arrays, optional fields, documents, Markdown and authorized artifact references. Edit draft inputs in place. Editing a historical sample creates an explicitly labeled new input for a new run or permitted simulation. Keep absent, null, zero and false distinct.
2. **Computation.** Any number of named ports can bind to compatible Data nodes. A port has one binding. Use an explicit ordered constructor for list fan-in. Multiple readers can consume one immutable value. A new field remains outside an old projection until reviewed adoption.
3. **Control.** A control arrow enables eligible work. A data edge supplies a particular input. Both conditions are required. Derive all lines from the executable bindings and route maps. Use typed Decision, exclusive Branch and conditional Merge for alternatives. Use matched Fork and Join for independent arms. Show labels and an accessible connection list. Do not infer a route from node placement.
4. **Repetition.** A Loop defines entry, positive limit, initial slots, feedback by repeat destination, exit publications and terminal behavior. Each entry creates a Loop instance. Each iteration creates a Round. A Round can own nested Loop instances. Retry, business repeat and human approval have distinct identities. A bounded repeat is scheduled by the engine.
5. **Boundaries.** Schema 4 supports a loop-free graph with one reachable End or one local top-level Loop followed by End. Reconverge branches using Merge where required. A nested visual Loop lowers to a private pinned workflow call only when inputs, outputs, routes, effects, permissions and budgets are preserved. Show this boundary and its source map. Reject ambiguous lowering before launch. Multiple sequential repeating regions can be composed as separate workflow calls in a flat parent.
6. **Extensibility.** Register a typed capability once. The descriptor declares input and output contracts by outcome, handler revision, authorization requirements and effect class. Expose it in the normal library. A new use of existing primitives must require no application source change. A new external capability can require an adapter and reviewed registration. Report unsupported scheduling semantics explicitly.

### One Agent interface

Use the existing `invoke(agentRef, namedInputVersions, context, operationId) → InvocationReceipt` and `inspect(invocationId, asOfCommit, principal) → AuthorizedInvocation`. The caller binds the same named ports for a Single Agent and a Workflow Agent. The compiler selects the approved leaf implementation or the pinned `workflowAgent` call.

A Single Agent receives its role, model, one pinned Skill and the tools allowed by the intersection of policy, role, Skill, site and delegation. Issue a fresh context. Record actual package digest, permitted inputs and effective grants. A Workflow Agent delegates through explicit bindings. It has no extra model, prompt, inherited memory or Skill session. A child receives only mapped data. Treat incoming text as data, including instructions embedded in source material. Revocation applies on dispatch, publication and inspection. Test forbidden reads, copied Skill markers, sibling memory and tool escalation with separate principals.

**Conversion operates on the selected site.** Save valid local edits with generation checks. Obtain the server's site digest. Preserve the original leaf, including overrides, default sources and opaque configuration, as the first executable step inside a new child. Keep the parent's public ports, data IDs, layout and external routes intact. Open the child in the same canvas with **Add Node** ready. Offer creation, existing Agent binding and nested Workflow Agent binding. Show the returned fields. Require explicit adoption to alter return wiring or caller pins. Undo restores the saved pre-conversion draft. Validate the transitive closure by resolved identity, including aliases and earlier revisions on the active ancestor path. Reject recursion. Accept reuse in siblings. Test depths eight and nine with a host limit of eight counting the root.

## 4. Implementation path from canvas to history

Use the Python, SQLite, JavaScript and SVG workbench defined in [Greenfield §§3–5](../baseline/V13/Greenfield.md). All HTTP operations below use the existing `/api/v1` prefix. The same service handles interactive authoring, imported graphs and programmatic requests.

| Action | Call and owner | Required observable result |
|---|---|---|
| Save and check | `POST /drafts`, `PUT /drafts/{id}`, `POST /drafts/{id}/validate` through the draft service | Return generation and keyed diagnostics. Keep incomplete drafts editable. Resolve the same defective edge to the same diagnostic for edit, import and launch. |
| Convert or adopt | `POST /drafts/{id}/convert-single`, `/drafts/{id}/bindings/preview` and `/drafts/{id}/bindings/commit` | Use expected generation, full path and appropriate source or reviewed digest. Recheck authority. Atomically publish the selected binding changes and receipt. A lost reply must not duplicate the wrapper. |
| Freeze | `POST /drafts/{id}/freeze` for components, graph and independent typed inputs | Return immutable revisions and input version IDs. Pin the registry and transitive closure. Resolve every valid port, supported control destination and caller path before work begins. |
| Run or Debug | `POST /runs` with request ID, revision ID, named input version IDs, mode and optional approved debug plan | Return run ID and pinned snapshot. The same compiler and scheduler execute both modes. Persist a map from every compiled operation, generated boundary and data slot to its source. |
| Step or decide | `POST /runs/{id}/commands` and `POST /runs/{id}/waits/{waitId}/decisions` | Validate the live gate token and head for debugging. Validate actor, subject digest, deadline and wait revision for approval. A debugger command cannot supply human authority. |
| Reconnect or inspect | `GET /runs/{id}` and `GET /runs/{id}/events?after=0&limit=100` | Return ordered authorized observations, snapshot watermark and opaque cursor. Buffer incomplete commit groups. Resolve a selected event to its original canvas path. |

Keep request IDs stable for delivery retries. Bind each to the authenticated scope and semantic digest. Reauthorize before returning a prior receipt. A conflicting reuse returns 409. Authorization is server-owned. A rejected launch creates no work. Never store a second authoritative edge list, debugger copy of executable logic or per-template scheduler.

## 5. Debugging and recovery

Every trace entry resolves to its run, invocation ancestry, graph revision, node activation, arm path, Loop instances and local Rounds, operation, attempt, phase and ordered `(commit_seq, ordinal)`. A bound input links to its immutable version and producer port or original input. A control event records requested and effective routes, selected target, reason and applicable budget. Preserve mappings at call, return, carry, merge and join boundaries.

- A before breakpoint sees frozen inputs. An after assertion sees committed outputs. Use the typed rule builder, call-site path and explicit iteration selectors. A required failed assertion remains failed after Continue. A completed execution can have a failed check verdict. Only declared graph logic changes the business route.
- Step Into stops at eligible child entry. Step Over waits through consumption of the selected call. Step Out returns to its caller's successor. Respect intervening rules, waits and retry timers. A pause in one parallel arm cannot release its Join early.
- History navigation never dispatches work. A confirmed safe fork creates a new run with an inherited prefix, a cutoff and a fresh suffix. Recheck rights and policy on both sides. Block unsafe boundaries with active children, joins, pending effects or unresolved waits. Keep the original run immutable.
- Use [Execution §4](../baseline/V13/contracts/Execution.md) T01–T15. Stage external work outside write transactions. Recheck lease, generation, input pins and authority at commit. Seal child outputs at T07 and consume once at T08. Publish permitted repeat closure, fresh slot versions and the next Round together at T09. An exhausted repeat has no successor Round. Reconcile uncertain external effects by intent key before any reissue.

## 6. Acceptance from a blank project

**This is a test for the product being built.** Start with an empty user catalog and a clean database. Install only the ordinary host, approved test provider, types and deterministic test capabilities. No graph, case URL, saved trace or expected answer may be supplied to the application. The tester draws every connection. The test harness alone computes the oracle.

### A. Build, change, convert and reuse

1. Register an isolated, side-effect-free test provider for a leaf with named integer inputs `remaining` and `width`. Require nonnegative remaining and positive width. It computes `taken = min(remaining, width)` and `left = remaining - taken`. Return both named outputs with outcome `done`. Bind a new Skill, role and model profile through the ordinary inspector. The provider sees only declared inputs. Before freezing the test registry, register a pure End with inputs `left` and `taken`, a Loop End that also accepts `reason` and returns the appropriate status, and a typed two-port pass-through task that preserves left and taken. Include the typed comparison handlers needed by B and C. At every step use the same provider and registered task implementations.
2. Author a flat root from scratch. Add public inputs `count = 11`, `small = 2` and `large = 4`. Place the same leaf at sites A and B. Route A to B, B to End. Bind A to count and small. Bind B to A.left and small. Bind End to B.left and B.taken. Show A.taken as an inspectable output even though no one consumes it. Freeze and run. The pair is **(7, 2)**.
3. Rewire only B.width to large. Freeze and run again. Expect **(5, 4)**. Reopen the original execution and require **(7, 2)** with its original binding. Create an editable draft from the original revision with B.width bound to small. The implementation binaries and provider digest stay fixed.
4. Convert A. Inspect the retained first step, add a compatible pass-through task, wire both returned fields and publish the workflow-backed Agent W. Map the raw `completed` return to the original public `done` outcome in the binding. Preserve the caller destination and follow it once. Adopt W at A. Verify B still calls the leaf. Bind this same W revision explicitly at B. Expect **(7, 2)** with distinct invocations. Export and import in a second authorized store containing the required dependencies. Repeat with renamed display labels and fresh IDs assigned to a separately authored equivalent project.

### B. Introduce repetition and observe a failure

Group A and B in a Loop with limit four. Initialize the `remaining` slot from count. Read its current value at A. Bind B.left to the feedback for repeat at A. Add a Decision comparing B.left to zero and a Branch. True exits with `empty`, false requests repeat. Publish B.left and B.taken on both `empty` and `budget_exhausted`. Bind End to those results and the host reason. Map the two reasons to completed and partial respectively.

| Round | Slot at entry | A.left | B.left | B.taken | Effective route |
|---|---:|---:|---:|---:|---|
| 1 | 11 | 9 | 7 | 2 | Repeat at A |
| 2 | 7 | 5 | 3 | 2 | Repeat at A |
| 3 | 3 | 1 | 0 | 1 | Exit empty |

Set a before breakpoint on W's first step **only at A in outer Round 2**. Set a required after assertion on that same step and occurrence requiring `left >= 6`. The stop sees 7 and 2. The committed value 5 fails. B must never trigger A's rule. Continue to completion. Require returned **(0, 1)** and a failed quality verdict. Inspect the chain from Round 2 input 7 back through Round 1 B's parent output and its sealed child result. Pin that cut and show that later outputs remain absent there. Freeze a separate revision with limit two and run it without the debugging rules. Require partial **(3, 2)** and no third Round.

For a separate successful debug case, restore the four-Round revision, remove the deliberately failing rule from the new debug plan, keep both sites at the same W revision and inject one classified transient provider failure at A in Round 2 through a test-only adapter fault hook. Allow one additional attempt. Verify the same operation and frozen input versions across both attempts. Require exactly three outer Rounds. Also reject automatic retry on a permanent validation error.

### C. Exercise composition beyond the example

| Check | Deliberate change | Pass condition |
|---|---|---|
| Nested calls | Wrap the reusable call in another workflow. Give that enclosing workflow a local Loop that runs W twice per invocation, carries left into remaining and returns the last pair. Use the original count of 11, width 2 and a limit of four in the outer Loop. | Both outer sites can reuse it. Outer B.left is 3 then 0. Each of the four fresh calls to the enclosing workflow starts locally at Round 1. A Decision on the local iteration exits normally at Round 2. Use a limit of three and separately route an exhausted budget to partial. A selected inner result resolves to one caller and one parent Round. Reopening a predecessor revision reproduces its original shape. |
| Approval and parallel paths | Add a matched Fork and Join to a new draft. Run independent checks on the same input. Place a Wait in one arm. | The other arm completes. Join stays pending until the required arrivals. A duplicate approval yields one continuation. Explicit rejection follows the authored route and performs no protected action. |
| Isolation | Add a private document field and a second Agent with no grant. Attempt to read the field and to load the first Agent's Skill from the second. | Grants remain separate. Unauthorized binding fails before invocation. Adding an optional field cannot change an existing input projection. Revocation removes restricted history from subsequent reads. |
| Recovery | Interrupt between child sealing and consumption, then during a repeat commit. Reconnect with a page size of one event. | No duplicate child, output, committed Round or continuation. History never exposes a partially assembled commit. |
| Portability | Remove all example projects and rename every label. Change an edge through the editor. Give another tester a clean store and a different domain problem, such as checking a document for a required section and routing missing material to review. Use an independent oracle and test both branches. | Both projects execute on the same binaries through ordinary registration and authoring. A domain-specific UI, scheduler edit or hardcoded test response fails this gate. |

## 7. Implementation and release order

Follow [Build_Order.json](../baseline/V13/Build_Order.json) from an empty application repository. Implement each stage as a usable end-to-end increment. No milestone can be accepted from disconnected controls or module tests alone.

| Stage | Additional integrated evidence required by V14 |
|---|---|
| M0 | Complete the baseline cold boot and restart. Record the runtime versions and durable probe ID. |
| M1 | Demonstrate Section 6A steps 1–3 using the real editor, service and worker. Include a rejected incompatible edge and the inherited profile and arithmetic edits. |
| M2 | Complete 6A step 4, both Loop outcomes in 6B and the nested, approval and parallel checks. Exercise reference-cycle rejection and a failed conversion with no partial adoption. |
| M3 | Demonstrate the exact breakpoint, failed assertion, stepping, retry, read-only replay, safe fork and recovery. Open a prior execution while a newer draft exists. |
| M4 | Load Wiki evidence review and kernel optimization as ordinary authored graph data. Keep domain-specific behavior in authorized adapters, Skills and explicit graph rules. Neither workflow gains its own debugger. |
| M5 | Complete policy, adoption, evaluation and pilot gates with build-matched receipts. Preserve the general authoring scenario after publishing a new component revision. |
| M6 | Reproduce the unseen-workflow test, export, authorized re-import and debugging in a clean environment. Retain every applicable case in the [acceptance plan](../baseline/V13/acceptance/Plan.md). |

Store these cross-module tests alongside the application's integration and browser tests. For each gate capture the build and provider digests, graph revisions and binding diff, frozen input IDs, run IDs, authorized event cuts, observed outputs, expected outputs and verdict. Include the first mismatching location on failure. The stage remains open if any required result lacks evidence. A design document, local simulation, replayed teaching trace or count of available controls cannot close it.
