# One visual designer and debugger

**MVP interface contract · S1–S5**  
The author starts in **New project**, creates a graph, runs it, stops inside a nested call and follows the selected output to the exact value that supplied it. The author can change a wire and run again while the previous execution retains its graph. Wiki review and performance tuning must both pass this sequence in the same application.

## 1. Keep one workspace

Use a single route. Keep the canvas mounted when entering a child, reviewing an approval, editing a Skill or opening a trace. Expand a dock for large documents. On a narrow display, show one dock at a time. Reserve a modal for a destructive confirmation or a task that cannot fit the expanded dock. Restore selection, viewport and keyboard focus on return.

| Region | Design selection | Run selection |
|---|---|---|
| Top | Project, root, draft generation, unsaved state, New, Open, Undo, Redo, Save draft, Validate, Freeze, Run, Debug | Run ID, pinned root revision, execution state, check verdict, Into, Over, Out, Continue, Stop, Follow live |
| Left | Searchable stencils and reusable definitions with kind, revision and permitted usage | Invocation tree grouped by site, Loop instance and Round, with arm and retry badges |
| Canvas | Typed ports, first-class Data nodes, control routes, breadcrumb, pan, zoom, arrange, fold and expand | Frozen layout with execution pointer, selected event and skipped, blocked or committed paths |
| Right | Contextual definition, call binding, data, Skill, control and rule editors | Selected inputs, outputs, checks, observed work, control reason, versions, source links and pending decisions |
| Bottom | Actionable diagnostics linking to exact fields, ports and routes | Resizable timeline, event log, Round comparison and recovery state |

Provide drag connections and a keyboard equivalent. Start on a port, select a compatible target, preview the change and confirm. Escape cancels. Use a labeled solid edge for control and a labeled dashed edge for data. Use a distinct labeled return path for feedback. Keyboard navigation and text statuses must expose the same information as color. An auto-layout operation cannot change a binding, semantic digest or execution order.

Design offers **Combined**, **Data** and **Control** views over one editable graph. Keep coordinates, focus and selection when switching views. Allow drag or keyboard placement, rename, fit, zoom to selection, grouping and reversible delete. Deleting a producer previews all affected bindings, rules and routes. Keep dangling references as repairable draft diagnostics until fixed. Derive connectors from the boundary, port, case, arm, feedback and route mappings. Store only geometry and folding in layout. A rewire is one undoable semantic edit, including any adapter the author explicitly confirms.

The UI has one active selection and retains the other mode's position. In design, key selection by project, root draft generation, ordered site path, object ID and optional port or field ID. In history, resolve a server cursor under current permissions. Keep both the selected event and the authorized commit visible. On changing selection advance a request generation and discard late responses. Every panel shows the same cut or a loading state. Clear cached details on access changes. Editing a draft never changes the pinned graph under a running invocation.

## 2. S1 · Build a working graph from an empty project

An authorized operator installs approved adapters, typed capabilities, local doubles, compatible End handlers and host grants. The tester receives a blank user graph and the authorized catalog. The author can create and revise all seven component kinds without writing an adapter. No project import, prewired subgraph, source edit, raw JSON graph, executable expression or template-specific button may be required to build the two MVP workflows. Entering prompts, evidence, measurements and values in normal controls is expected. The local rehearsal uses a different file format and admits expression text.

1. **New project** creates a named root draft with an input boundary and an unconfigured End. Expose **Add input**, **Add Node** and **Open project**. An incomplete draft can be saved and reopened. Run stays blocked with repair locations.
2. **Add input** opens the Data editor. Choose a pinned type, public name, unit if relevant, optionality and permitted visibility. Choose an existing compatible input version or enter a value. Freeze it independently. A changed value creates a new version.
3. **Add Node** opens a searchable list. Place a Task or Agent. The inspector distinguishes the reusable definition from the selected site. Pick an exact handler and review named I/O, required grants, available outcomes, retries and effect class. For a leaf, create or select a role binding, model profile, one Skill and an allowed tool subset. Show the resolved versions before launch.
4. Wire at least two named inputs and two named outputs. Every published port has its own typed Data node, including unused outputs. Each Data node has one source, any number of readers and no control ports. Every executable or control node exposes data, using the registered typed completion record when it has no payload. Folding leaves the stable ID and connection list intact. Wire the control destination independently. Offer explicit insertion on a named route. Preview every rewired edge and leave unrelated consumers untouched. Activation and resolved required inputs are both necessary. Bound optional inputs wait for a value or proven absence. Denial or producer failure cannot select a default. Keep invalid text visible when an edit loses focus. Before running the edited draft, flush all its controls and confirm the saved generation. An unresolved edit blocks this launch. Never fall back to a prior revision. A separate Run Time submission to an explicitly selected frozen revision displays that revision and leaves all draft edits untouched.
5. Choose the End handler by its typed result contract. Bind each public result and inspect the status policy. In a child the visual label **Return** denotes its End. Do not introduce a separate executable Return kind.
6. **Validate** locates missing mappings, inaccessible pins, unit errors, incompatible outcomes, disconnected paths and missing producers. A diagnostic identifies the site path, port, reason and repair action. Freeze the dependency closure, bind the input versions and run the selected root. Show that root's name at launch even when editing a child. A separate child test requires its own explicit input bindings.

### Independent editing is a product requirement

Use [Component Editors](Component_Editors.md) for Models, Tools, Skills, Data, Agents, Workflows and Policies. A preset or dropdown alone fails the creation test. Show definition revision, binding and effective access separately. Require whole-draft Undo, Redo and failed-save recovery for conversion under WFA-02 and WFA-15. The current public layout and selected site must survive.

### Data editing and evolution

| Selected content | Editor and invariant |
|---|---|
| Type definition | Stable field IDs, nested type tree, units, optional and nullable flags, visibility and extension locations. Save as a new revision. |
| Scalar, record, collection or map | Value box, property tree or keyed rows. Preserve missing, null, false, zero and empty collection. Sorting rows does not change identity. Reject duplicate keys. |
| Document or artifact | Safe text or Markdown editor with typed metadata. Use an authorized picker for binary or large content. Store digest, media type and immutable reference. Never execute imported content. |
| Consumer input | Choose an authorized field projection. Preview the type and unit, and an authorized sample or bound value if available. Label samples. A preview never executes the producer. Bind one source per input. Use an ordered typed constructor for several sources at a list port. Fan-out reads one immutable version. Each compiled input names one Data ID. Use registered projections or insert a visible typed Task for construction or conversion. Never store executable expressions in a wire. |
| Generated value | Read-only version, producer, consumers and history. A correction is new evidence with fresh checks. Use a separate labeled simulation for a hypothetical value. |

Append a new source row to an evidence collection without a schema change. Adding an optional field to that row type requires a new schema revision and a binding preview. Existing consumers retain their original projections. A new counter can be a row in a declared collection. Changing a measured latency from microseconds to milliseconds requires an explicit conversion and review. Block automatic adoption when a required field is absent, a selected field disappears, exposure expands or an expected unit changes.

### Skill authoring and isolation

**Open bound Skill** resolves the exact pinned package and permitted origin. Show source, safe preview, diff, diagnostics, generation and use sites inside the same dock. Support create, edit in a private draft, save, reopen, check, export and explicit adoption. Preserve unedited package bytes. Display a conflict without replacing local edits. A new Skill revision affects only sites that adopt it.

At dispatch, enforce the intersection of role, Skill, policy, site and delegated grants. Each leaf gets a fresh context, projected inputs and exactly its approved package. A composite introduces no Skill session, prompt, model or private memory. Display the permitted package digest and tool-use receipts in Debug. Inject a private marker into the Source Reviewer package and test that Writer cannot resolve that package, see private memory or invoke the review tool. Test a forbidden binding and unauthorized history access independently. A hidden menu item is insufficient evidence of isolation.

## 3. S2 · Compose, reuse and revise

| User operation | Inspector and compiler behavior |
|---|---|
| Decision and Branch | Choose typed operands by field and operator from eq, ne, lt, lte, gt, gte. Wire the Boolean to a Branch or bind an enum directly. Require exactly one route for each allowed case. Show the selected case as data. |
| Merge | Select the matching Branch and map each case to common typed outputs, or explicitly merge control only. A skipped arm must never block progress. |
| Fork and Join | Define ordered named arms, a matching Join and its input map. Fork activates every declared arm. Require one arrival per arm for the same Fork activation before Join succeeds. Use a Branch and matching Merge inside an arm for optional work. Prevent data leakage between independent arms. |
| Retry | Choose eligible transient failures, additional attempts and timeout at the leaf. Reveal the attempt cap. A retry retains the activation and input versions. |
| Approval | Insert a Wait preset. Bind subject, evidence, reviewer eligibility, expiry and declared outcome handling. Show unresolved or timed-out waits separately. Continue cannot approve. |
| Loop | Edit entry, iteration output, positive maximum, named current slots, feedback by repeat target, named exits and public outputs. Show the effective limit inherited from the caller. |

**Build feedback without code.** For every slot choose a typed initial source and its local current-value node. For every repeat destination choose a body producer or an explicit self-carry. Read constants from declared immutable inputs. Select a Branch outcome and choose **Repeat at** or **Exit with reason**. Map all public outputs for every exit, including `budget_exhausted`. The host supplies `reason`. Define the destination and End policy for every exit. For schema 4, store ordinary destinations as tagged node, repeat or exit objects. Use a bare outer node ID for each `loop.next[reason]`. Its keys must equal the publication keys. Reject a carry from an unavailable branch, an unmapped exit or an unrestricted control cycle. A Round is a recorded iteration and has no stencil. On changing a body output, preview every affected feedback mapping, publication and downstream reader. Clear unresolved bindings visibly and block freeze. Never substitute a similarly named field or silently reset to the initial input.

**Nest a Loop.** Open a body, add a Workflow Agent and give its child a local Loop. A nested visual Loop shortcut previews the equivalent private pinned child and mappings. Each schema 4 definition has a loop-free body or one local top-level Loop followed by one End. Compose multiple repeating regions as separate calls. Show all crossing inputs, returns, permissions, effects, budgets and source locations before lowering. Reject an implicit mutable capture or a lossy transformation. Each new invocation starts its own local Round count.

**Convert to Workflow Agent.** Save valid edits. Obtain the generation and server-issued site digest. Convert only the selected call. Open its child editor immediately at Step 1 with **Add Node** visible.

- The first executable step retains the full original configuration by immutable reference plus exact overrides, including defaults, private references, model, role, Skill, retrieval, tools, extensions, timeouts and retries. Never copy credentials, active sessions, approvals or earlier run results.
- The caller retains site and externally visible data IDs, outputs, control destinations, feedback, caller limits, layout and public checks. A private handler rule follows Step 1 through an explicit validated mapping. Flag ambiguity for repair. Keep prior runs unchanged.
- Offer **Use existing Agent**, **Create Single Agent**, **Nest Workflow Agent** and the normal control and data stencils. **Use as Agent** exposes a workflow with a declared interface. **Extract as Agent** previews crossing ports and rejects a region that cuts feedback, a fork pair or an authority boundary.
- Preserve the unified invocation interface. The compiled caller uses the child's nonempty declared subset of `completed` and `partial`. A collapsed and expanded call expose the same boundary ports. Allow Enter to open the child and an explicit return to restore caller focus. No outside wire may target a child internal value. Map each return to its original public outcome, preserving its destination. Reject a lossy mapping. A three-way leaf may require a reviewed explicit discriminator and caller Branch.
- Freeze dependencies from leaves upward. Preview affected callers, maps, budgets and permissions. **Apply to this call** commits only the reviewed binding. A stale preview cannot publish a partial parent. An independent version may remain in the catalog. Editing another site requires separate adoption.

At MS1 exercise **Roll back this call** after saving an unrelated parent change. Select the prior site binding, preview its application against the current parent head and commit a new parent revision. Inspect both sites and the unrelated edit. Use [Component Editors §5](Component_Editors.md) for conflict handling, same-store export and re-import. These checks apply to manually authored graphs. Import cannot substitute for building either lab.

Resolve aliases and inspect every branch and nested definition before insertion, adoption, import, freeze and run. The server checks the active ancestry by canonical project and workflow identity across revisions. Reject an ancestor or alias cycle. Allow two sibling uses of the same revision. Check depth on each path, including previously visited dependencies. Under the fixture policy, root counts as one, eight levels pass and nine fail. Show the authorized dependency path and a repair action.

## 4. S3 · Debug the authored graph

1. Set a conditional **Before** breakpoint and a required **After** assertion in the typed rule builder. Select the exact call-site ancestry and Loop levels, optional local ordinals, arm, node and operand. An omitted ordinal matches every Round at that level. Pin rules separately from graph and geometry. A before rule can inspect frozen inputs. An after rule can inspect committed outputs.
2. Start Debug. At a stop, show matched rules, current inputs, available commands and the live target. Explain any disabled command. Disable Out at the root. Into enters the child, Over waits for its consumed return and Out reaches the caller successor. Reveal intervening waits, rule hits and interrupted steps. In an independent arm, a pause cannot release its Join early.
3. Select an invocation and a Round. **Entry** selects the initial event. **Result** selects that Round's closure only when available. Choose an operation, attempt and phase. Compare two explicit selections by field IDs, units, versions and route. Link each read to its producer, including carried values, child returns and Merge selections. Expose visible evidence and observable computations only.
4. At one selected event switch among **Combined**, **Data**, **Computation** and **Control**. Distinguish pending, skipped, unavailable, optional absence and restricted values as permitted. Keep the historical view fixed while live events arrive. **Follow live** refreshes authority and command eligibility. History performs zero provider calls. A read-only Watch pins an authorized port or field projection to the selected occurrence and cut. It reads the recorded version without evaluating arbitrary code or fetching uncommitted state.
5. Show business outcome and check verdict independently. Continue after an assertion failure retains that failure. An authenticated decision must match the pending subject and wait revision. A read-only replay cannot answer it.

### Branching and usage

Place **Fork from Round** beside historical navigation and **Usage** in the existing inspector. Use [Historical Fork](Historical_Fork.md) for boundary validation and [Usage](Usage.md) for current versus inherited amounts. Keep ordinary parallel Fork/Join in the design palette. Selecting a historical event stays read-only until explicit confirmation opens a new run. In MS2 extend the same workspace with [evaluation and scoped adoption](Evaluation.md).

## 5. Service boundary and acceptance

Use the existing service under `/api/v1`. The [Greenfield route table](../reference/baseline/V13/Greenfield.md) owns the original payloads, conflicts, authority and receipts. The interaction routes below, the editor operations in [Component Editors](Component_Editors.md) and the two historical fork commands use those same authorization, receipt and error conventions.

| Action | Existing route family |
|---|---|
| Save, validate and freeze | POST drafts, PUT drafts/{id}, POST drafts/{id}/validate and drafts/{id}/freeze. Freeze typed input versions separately. |
| Convert or rebind | POST drafts/{id}/convert-single, drafts/{id}/bindings/preview and drafts/{id}/bindings/commit |
| Run and inspect | POST runs, GET runs/{id} and runs/{id}/events with the authorized cursor |
| Clarify | POST runs/{id}/waits/{waitId}/answers for addressed user data. See [Runtime §7](Runtime.md). |
| Propose draft changes | From G1 use [the proposal service](Design_Time.md) under drafts/{draftId}/proposals. |
| Step or decide | POST runs/{id}/commands for debugging. POST runs/{id}/waits/{waitId}/decisions for authorization. |

Test through visible UI controls with the service and worker active. Capture graph revisions, action sequence, edge diff, run IDs, selected event coordinates, expected and actual values and rejected requests. The following checks supplement the [runtime contract](Runtime.md).

| Gate | Required observation |
|---|---|
| S1 | Change only B.width from the small input to the large one in [the two-site exercise](../reference/docs/Unified_Product.md). Results move from (7, 2) to (5, 4). The original run still resolves the old wire. Inspect the attempt usage ledger and check the independent editors as they become available. Complete the seven-kind trial by U01. |
| S2 | Convert A, keep B unchanged, then explicitly bind both to one released child. Reopen the editor. Confirm two sites and two invocation identities. Reopen a same-store export with its bindings and layout intact. Reject a cyclic reference without changing the saved parent. Demonstrate scoped rollback after an unrelated edit. |
| S3 | Stop only at A in outer Round 2. The committed result of 5 fails the required check. B never triggers A's rule. Continue to (0, 1) with a failed check verdict. Verify the two-Round budget exit separately. For H01 fork from an eligible outer boundary, apply one permitted change and verify no new work or charges for the inherited prefix. |
| S4W | In [Wiki](Wiki.md), a stale evidence decision returns to research. A wording-only finding returns to writing. The Writer's projected inputs exclude rejected evidence. |
| S4P | In [Performance](Performance.md), change measured ranking inputs, inspect the new selection and show a rejected candidate leaving the accepted baseline intact. |
| S5 | Remove templates and recordings. An independent author constructs both projects from empty graphs using the same frozen build. Verify a new binding, both sides of a decision and one prior run in each. |

**Scope boundary.** V14's local editor supports child graphs and simple feedback. It uses expression fields, dynamically named values, in-memory run history and sequential parallel arms. The native MVP needs typed binding forms, independent version adoption, durable history, enforced isolation and precise occurrence targeting. MS1 includes the isolated historical fork in H01. Later gates extend fork coverage, evaluation, governance and portability. Live integrations remain optional. Apply the [workbench](../reference/baseline/V13/contracts/Workbench.md), [conversion](../reference/baseline/V13/contracts/Conversion.md), [data](../reference/baseline/V13/modules/04-Data.md) and [Skill](../reference/baseline/V13/modules/03-Skills.md) contracts.

## 6. Interaction Panel and language stencils · V15.4

See [Natural Language](Natural_Language.md) for the binding types, [Runtime §7](Runtime.md) for message and Wait commits, and [Design Time](Design_Time.md) for authoring proposals. Keep the canvas mounted throughout. This panel shares the selection with the other docks.

| Control | Required observable behavior |
|---|---|
| Interact | Open a resizable dock next to or tabbed with History. Keep the target, active question and mode in the dock header. Focus returns to the last selected node on close. |
| Mode | Choose Run Time or Design Time independently of the Design and Debug view buttons. Show the unavailable authoring option with its G1 explanation before enablement. Preserve unsent text separately by target. Mode changes never move a draft message or acknowledge a Wait. |
| User Input | Choose the default message form, permitted structured fields and references, bind the public port and preview the authorized value. The user sees a text composer, with no JSON requirement. |
| Task Understanding Agent | Add a Single Agent or existing Workflow Agent through Add Node. Select the pinned task contract and Skill where applicable. Configure the field mapping independently of the model and the validation Task. |
| Clarification | Add a Wait with purpose clarification and a question editor for allowed field IDs, respondent policy, accepted content, deadline and missing-field text. Show the feedback edge, reply cap and timeout exit. |
| User Output | Select the End projection for text, references, citations and gaps. The same response in History navigates to the producing execution. |
| Details | Inspect original message, attributed candidates, normalization, validation failures, policy defaults, reply links and actual task sent to the child. Redact unavailable fields. A selected source link focuses the relevant node, version and event with a return path. |

The author must be able to draw the direct route and the guarded route from a blank project. Show every generated Data node, closed branch outcome and typed boundary in expanded view. An empty branch, missing timeout route, incompatible projection or unbounded clarification path is a validation error. Changing the active editor does not change a pending reply's target. Display stale or expired questions read-only with a reason. Never request a secret to repair a denied binding.

For a long conversation keep each reply visually associated with its question, show the active run ID and expose explicit **Answer**, **Stop**, **Start run** and **View trace** actions as applicable. A user returning from another project must neither send a draft to the wrong run nor accidentally submit a queued answer. A screen reader must announce pending questions, validation errors, completion and failure without relying on color. Separate approval controls show the action, actor requirement and exact subject.

For the authoring MVP, the existing structured-input editor remains valid. The user must also be able to send an ordinary sentence in both labs. The independent trial begins with an empty graph and manual wiring. After G1, rerun that manual trial with the design assistant disabled and test proposal-based authoring separately.
