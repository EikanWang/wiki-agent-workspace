# Composition and child invocations · Schema 4

[Module guide](../START_HERE.md) · [Section map and version rules](Shared.md)

**Naming in this fixture.** The workflow Agent with the display name Round is a reusable definition. Its local candidate loop creates runtime Rounds. Legacy local attempt labels in this fixture refer to candidate iterations. A transport attempt always belongs to one logical operation.

### H. Canvas behavior

1. **One Agent stencil.** For a new site choose **Single Agent** (one bound Skill) or **Workflow Agent**. On a configured leaf, use **Convert to Workflow Agent** to retain it as Step 1. Choosing a different existing Agent is a separate replacement with a binding preview. For Workflow, select an accessible revision or create a child from the current public ports. Show the resolved revision, inputs, outputs, possible outcomes and missing bindings. Permit this choice wherever an Agent is legal, including inside a child, a branch or a loop.
2. **Collapsed and expanded views.** Show a collapsed Agent with its typed ports and implementation badge. Double-click or press Enter to open its child canvas. Also support inline expansion, a breadcrumb path, return to caller and focus restoration. Draw the interface ports at the boundary. External connections terminate at the boundary even when expanded. Folding, expanding and navigating are layout actions.
3. **Reusable definitions.** Allow **Use as Agent** on any eligible workflow with a declared interface. Allow **Extract as Agent** for a region with one entry and well-defined exits. Convert crossing data edges into named ports. Keep internal data private. Preview input/output mappings, return routes, effective access and affected callers. Reject selection that cuts a Loop feedback edge, an unmatched fork/join or a required authorization boundary. Identify the missing region or port.
4. **Changing implementation.** Reuse compatible port names and data IDs. Require explicit remapping for changed types, names, outcomes or access. Keep outgoing control routes visible. Preserve unrelated nodes and bindings. Save the modified caller as a new immutable revision after validation. A newly saved child revision affects only callers that explicitly adopt it.
5. **Run inspection.** The collapsed node shows waiting, completion or failure and its public results. Drill down into one authorized invocation, displaying its full path, parent iteration, child iteration, active node, call inputs, returned versions and local retry history. Select the two calls to the same child independently. Use opaque references or a restricted label for inaccessible details. A hidden node's name, selected route or error text can disclose sensitive data.
6. **Editing a shared child.** Open an immutable revision read-only. Offer a draft or fork where permitted. Show the callers visible to the author, then offer adoption for the selected call site. Keep a historical run linked to the exact child and leaf Skill versions it used.

### I. Definition and boundary contract

**Version scope.** The V6 engine contract introduced schema 4 for composition. It extends the [schema 3 vocabulary in part D](Native.md). Preserve the schema 2 and 3 loaders, their original node types and their canonical imports. Detect the host's composition capability before an integrated run. A draft can remain editable when a required host capability is unavailable.

- A schema 4 graph has the fields in D plus a required `returns` array. Use a nonempty unique subset of `completed` and `partial`. Require one reachable End and an exact result contract for both standalone and child execution. For straight-line or branching graphs, allow a top-level body ending at End without a wrapper Loop. Such a body uses `next` destinations of the form `{"node":"id"}` and has no local repeat. Also support the Loop-to-End structure from D. Every body supports `workflowAgent`. A Loop within a child is local to that definition. Support one local top-level Loop followed by End, or a straight-line or branching body without a local Loop. Lower a nested visual Loop to a separate pinned workflow only under the equivalence conditions of Execution. Do not place a raw Loop inside a Loop body.
- Derive public input ports from the outer data records' `input` names and types. Derive public output ports from the End node's `out` keys and their data types. Require unique input names and one validated producer per output. Validate the resolved End handler's allowed statuses against `returns`. Status is runtime metadata. A public port named `status` is optional and must agree with that metadata if present.
- A `workflowAgent` requires exactly `kind`, `workflow`, `in`, `out` and `next`. The `workflow` reference has a stable `id` and a positive integer `revision`. Resolve it within the authenticated project. No floating names or model-generated targets are allowed. The host grants each call site permission to invoke a specific child. A composite node loads no Skill or model session of its own. Each leaf Agent retains its own role, handler and exactly one authorized Skill.
- The caller binds each required child input to a data ID in its own scope. Optional inputs follow B. Resolve optionality, nullability and defaults from the pinned public contract, outside the closed JSON data record. In a standalone native graph with no such metadata, all declared boundary inputs are required. Reject a mismatch between the public contract and graph port names or types. The caller maps each declared public output to a distinct new data ID. Check type, units, projection and visibility across the boundary. A child receives only the mapped inputs. Internal node IDs, state paths, credentials, hidden prompts, scratch data, audit records and private tool outputs are outside the public interface.
- The call's `next` keys exactly match the child's declared returns. Commit all mapped outputs together for either declared return. A partial result must be explicitly handled. Ordinary data-dependent routing uses a declared output and a caller-side Decision or Branch. Only the caller may choose a parent route, repeat or exit. The child cannot address a caller node, modify caller counters or publish to undeclared parent fields.
- In this profile the callable definition is schema 4. Make an earlier workflow callable through a separately versioned, validated native conversion with explicit inputs and sealed outputs. Keep the original definition runnable by its own loader. If the host cannot prove equivalent handler behavior, grants, routing and result sealing, identify the missing capability and prevent adoption.
- Resolve the full dependency graph before dispatch. Validate each required pin, registry, handler, Skill, port, grant and return route. Pin a content digest for each resolved definition in the run snapshot along with its dependency identities. Save a portable project with a root reference, the exact reachable definitions and their layouts or immutable host-resolvable references. Resolve the same pins after restart. An unavailable dependency produces a diagnostic at the caller path.
- **Nesting and recursion.** Support repeated composition across different definitions. Reject a reference back to an active ancestor, including indirect cycles and aliases. Resolve identities before cycle detection. Reusing one child in sibling branches is valid. Enforce a configurable maximum call depth, counting the root as 1. Use depth 8 for the test host. Report the full failing reference path to authorized viewers. Redact restricted segments and private identities in all other diagnostics. Loops provide explicitly bounded repetition.

### J. One scheduler, separate invocations

| Stage | Required behavior |
|---|---|
| Enter | Apply B's readiness rule. Capture the exact input versions. Commit the parent waiting state, invocation record and child start work item atomically. Release the worker. A single-worker executor must be able to drive the child to completion. |
| Execute | Use the same durable scheduler for child work. Scope every node, datum, staged handoff, approval, event and effect intent to the invocation. An external wait inside a child suspends its dependent call chain. Unrelated enabled fork arms can advance. |
| Return | Use the pure registered End projection to prepare and seal the child result at T07. The child has a delivery to its parent at T08. T10–T11 are the root Loop finish path. A flat root uses T11 directly. Do not schedule a second finalization for the child. Validate the child's status, public ports, current permissions and payload. Commit a once-only consumption record, mapped output versions, selected parent route and next work item together. If the parent has already advanced, record a duplicate without advancing it again. |
| Recover | A restart reuses a recorded child and any completed effects. Reconcile an in-flight external write by its original intent key. Deliver an already sealed child result to the original parent activation. Never rerun the child solely because the caller missed its completion notification. |
| Stop | An undeclared result or invalid payload fails with `invalid_output` before publication. A child reaching `blocked` or `failed` propagates that state and a sanitized cause up the call chain. Apply the existing group failure rules for an enclosing Fork. An unresolved write produces terminal `blocked / effect_unknown`. A later reconciliation may support a separately authorized recovery run. It never reopens this run. |

**Identity.** Give the root a run ID and each call a durable invocation ID unique on the parent invocation and the caller's logical operation. Include the full lexical path, parent Loop iteration and enclosing arm activation in that operation. Transport attempts share one operation ID. Distinct parent iterations, sibling sites or arm activations receive fresh child invocations even with identical inputs. Use the complete invocation ancestry in operation, cache, receipt and authorization keys. A trace might read `optimize/tune[1]/roundAgent → round-cycle/attempts[2]/build → candidate/implement`.

**Limits.** Each Loop owns its iteration counter and feedback slots. A child retry consumes only the applicable child allowance. The root's total work, elapsed deadline and shared resource budgets cover all descendants. A child may tighten them. Reserve shared resources against the same root ledger under concurrency. Count a logical reservation once across retries. For the test host use a root limit of 100 executable node activations, counting each control node, leaf, call site and End once per activation. Loop containers and data records add no charge. If no further activation is allowed, stop with `blocked / root_budget_exhausted`, retain the last verified state and fence pending descendants. A Loop exhausting its own iteration budget still follows its declared exit.

**Privileges.** Compute effective access from current host policy, authenticated principal, explicit per-call delegation, child workflow policy and the leaf's role, node and Skill grants. A caller can delegate a bounded execution capability without receiving credentials or visibility of child internals. Recheck every hop. Use approved input and output projections on both sides of the call. Include derived status, errors and trace details in visibility checks. A trusted adapter issues authority records. A child Boolean, model response or copied artifact ID cannot authorize a parent effect.

**Editor integration.** The [Skill Editor brief §4.2](../modules/03-Skills.md) specifies six legacy binding paths. Preserve all six and the existing handler/role differences. On a composite call show **Open workflow**. On a leaf show **Open bound Skill** only when the host resolves the exact pinned package and permissions. Include the child workflow ID, child revision, leaf path and caller ancestry when requesting the binding. A local Skill draft cannot change a running child. Native composition is an engine capability. The package editor needs no scheduler.

### K. Three-level reference project

Load the following three definitions under the test-only registry `composition-fixture@1`. Index by ID and revision and run `optimize@1` with `{"startUs":100,"goalUs":70}`. The handoff supplies graph definitions and expected observations. Implement the test registry, handler adapters and two isolated read-only Skill packages in the new repository. Bind `demo.analyst@1` and `demo.engineer@1` to the corresponding roles in Candidate, with distinct package identities, scripted model responses and no external permissions. Use the regular loader, record actual digests and fail a missing pin before dispatch. Derive the fixture signatures from the named port maps and data types below. Freeze them in the test registry independently of any later graph edits. The real Wiki release, PR creation and merge checks in §§5–6 still apply to those production workflows.

**K1 · Parent workflow.** The outer Loop controls the target. It invokes a Round Agent with two inputs and receives two outputs. A partial round returns directly to a partial result.

**Canonical file** [optimize.json](../fixtures/graphs/optimize.json)

**K2 · Round Agent implementation.** Each call starts an independent local Loop. A rejected candidate repeats only the inner loop. The trusted measurement task evaluates the candidate. The two return values are always safe for the parent to read.

**Canonical file** [round-cycle.json](../fixtures/graphs/round-cycle.json)

**K3 · Candidate Agent implementation.** A straight-line workflow calls two leaf Agents. Only the declared plan and patch cross the return boundary.

**Canonical file** [candidate.json](../fixtures/graphs/candidate.json)

**Fixture handlers and expected observations**

Use the scalar types in part D and two immutable artifact reference types, `PlanRef` and `PatchRef`. Bind each to the producer invocation, baseline and the pair of iteration numbers. The implementation creates a patch for the referenced plan. Verify the association in the trusted task. The scripted model receives its named inputs and returns references. It never supplies measurements or route decisions.

| Outer round | Local Round | Base | Analyst plan | Synthetic observed latency | Expected task outcome |
|---|---|---:|---|---:|---|
| 1 | 1 | 100 µs | `layout` | 99 µs | rejected |
| 1 | 2 | 100 µs | `spill` | 76 µs | accepted |
| 2 | 1 | 76 µs | `sync` | 69 µs | accepted |

- `demo.analyze` chooses the row by the three inputs. `demo.implement` returns a distinct patch bound to that plan. `demo.returnCandidate` returns the approved references under the given public names with status `completed`. The authorization is limited to the receiving call and the measurement job.
- `demo.check` reads the observed latency from the trusted fixture using the bound patch. Accept if `100 × (base − observed) ≥ 3 × base`. On acceptance emit the observation and the saving. On rejection emit the previous verified base and zero saving. Keep rejected samples in the local audit record only. A rejected measurement requests a business repeat with the next local Round number and the same outer baseline. A transport retry retains the same table row, Round and input versions.
- `demo.returnRound` publishes both fields. The inner `accepted` exit maps to `completed`. The local `budget_exhausted` exit maps to `partial`. `demo.finish` returns the final latency with `completed` only for `target_met`. Both other parent exits produce `partial`.
- Expect one root invocation, two distinct Round invocations and three distinct Candidate invocations. Expect three Analyst and three Implementer calls. The parent receives (76, 24) and (69, 7) in µs. Its comparison executes twice, never on the rejected 99 µs sample. The final latency is 69 µs. There are two outer Rounds and three local Rounds across the two child calls. Test a transport retry inside one local Round separately. It increases the attempt count only.

### L. Acceptance tests

| ID | Action | Required evidence |
|---|---|---|
| CMP-01 | Build the three definitions through the canvas. Collapse and expand twice, export and reopen. | Identical executable graph, typed boundaries and restored layout. Inspect the authorized leaf bindings. |
| CMP-02 | Run K1 with the three measurements. | Exact nesting, input versions, invocation counts and 69 µs result in K. The second outer call starts at local Round 1. |
| CMP-03 | Override the second observation to 98 µs. | Two rejected local Rounds. Return `partial` with 100 µs and zero saving. Parent exits `round_exhausted` with no comparison or second outer call. |
| CMP-04 | Set goal to 76, then 68 in a new run. | First stops after one parent round. Second exhausts the outer loop at 69 µs while both child rounds completed. |
| CMP-05 | Reference an ancestor through another definition. Separately reuse one child at sibling sites. | Reject the cycle with its path. Accept siblings with separate invocation state. |
| CMP-06 | Omit a required input, change a unit, reference an internal value or omit a required return route. | Each import fails at the relevant call port or outcome. |
| CMP-07 | Crash after child creation and after a child seal before caller commit. Deliver duplicate returns. | Reuse the existing invocation. One effective continuation and one mapped output set. |
| CMP-08 | Place a Wait inside one child of a fork and restart. Complete another arm first. | The other arm advances. The matching event resumes only its child. Join fires once after both returns. |
| CMP-09 | Use private markers in an Analyst Skill and local tool trace. Attempt to export one through a caller mapping. | Deny unauthorized access. No marker in the sibling, parent, author preview or ordinary trace. |
| CMP-10 | Start a pinned run and adopt a new child revision in a new caller revision. | Old run and replay resolve original bytes. Only the new caller uses the new child. |
| CMP-11 | Exhaust the root depth or work limit. Separately inject an uncertain external write. | Reject excess depth before launch. Block excess work and preserve verified state. Unknown writes propagate `effect_unknown` with no duplicate write. |
| CMP-12 | Reopen original schema 2 and 3 projects. Open the Analyst leaf and its composite caller in the native project. | Preserve original definitions and execution. Show Skill actions for the leaf and workflow actions for the caller. |

## Host integration

Preserve this profile's stored syntax and declared outcomes. Use [Execution](Execution.md) for actual activation, attempt, Round and commit identity, and [Workbench](Workbench.md) for debug controls. A graph that cannot express the required scope must remain an editable draft until an explicit compatible conversion succeeds.

## Workflow Agent conversion

Binding an existing workflow and converting a Single Agent are distinct commands. Conversion creates a new workflow with the exact original leaf as Step 1. Resolve aliases and compare canonical workflow identity on each active path. See [Conversion](Conversion.md) for the conversion command and its invariants.

## Reproducing the three inspection runs

Keep the three definitions and `composition-fixture@1` fixed. Use a fresh run ID and versioned script of raw provider observations per case. Pin its digest in the run. Only the test harness reads the [inspection assertions](../fixtures/inspection/expected.json).

| Case | Public inputs in µs | Provider input |
|---|---|---|
| A | `startUs=100`, `goalUs=70` | Three observations from the table in K3 |
| B | `startUs=100`, `goalUs=68` | Same observations as A |
| C | `startUs=100`, `goalUs=70` | For outer 1, local 2, base 100, use 98 µs in place of 76 µs. Keep the `spill` plan. |

Match the tuple of outer ordinal, local ordinal and base inside this run's script. An unconfigured tuple is a fixture error. Never advance an observation cursor on retry. Materialize distinct plan and patch references for each logical Candidate invocation. Verify the full bound identity even when another run has identical inputs. The field `attempts[].local` in the expected views indexes business iterations. Actual transport attempts belong to their operation.

For C the second measurement misses the 3% threshold. The inner repeat request exhausts its cap. The child returns 100 and 0 with `partial`. Show the outer comparison as skipped. The `null` in C's expected `decision` means that no comparison ran and no Boolean version exists.
