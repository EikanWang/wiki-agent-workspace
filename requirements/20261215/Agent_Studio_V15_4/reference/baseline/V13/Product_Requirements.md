# Visual Programming Environment for Agent Systems

V13.7 reader edition of the V13.0 product specification. The IDs match the English PDF and interactive guide. See the [implementation plan](Greenfield.md) and [verification report](REPORT.md).

## Release decision

**[R01-01](../pages/R01-01.html) · Start a design review**

Use Greenfield.md in the V13 implementation package for initialization and delivery order. Build one visual workspace for designing, executing and explaining agent systems. The design acceptance path starts with a blank diagram. Create an Agent with an internal workflow, wire multiple Data nodes, wrap a region in a Loop, debug a failed expectation at a particular attempt and follow its effect on the next Round. The second path validates every cited source and every claim in a Wiki answer. A user must be able to explain every decision from recorded inputs, outputs and policy results.

**[R01-02](../pages/R01-02.html) · Convert to Workflow Agent**

In the caller’s draft, wrap only the selected Single Agent. Immediately open the Workflow Editor with Add Node visible and the original Agent selected as the first executable step. Preserve its full configuration, bindings and public interface. Allow existing, new and nested Agents, branches, parallel joins, bounded Loops, retries, approval waits and named data. Use the same invocation contract for both Agent types. Pin revisions and reject recursive references before dispatch.

**[R01-03](../pages/R01-03.html) · Loop instances, Rounds and attempts**

A Loop defines repetition. Entering it creates a Loop instance. Each iteration creates a Round belonging to that instance. A Round can contain child invocations with independent Loops. A transport retry creates another attempt under the same logical operation. One scheduler executes the declared flow for every domain. The author supplies the graph and its rules.

**[R01-04](../pages/R01-04.html) · Prove release readiness**

In the V13 implementation package, use contracts/Workbench.md for the UI, contracts/Execution.md for runtime rules and acceptance/Integration.md for observable checks. Keep Pilot-42 as the first pilot. This guide specifies the target behavior. REPORT.md identifies the checks actually run.

## Product scope and first pilot

**[R02-01](../pages/R02-01.html) · Product charter / V13.0 baseline**

Design the full Visual IDE for multiple teams. Ship one dependable workflow first. At build stage M5, Pilot-42 and all six joint checks must pass. A developer must be able to locate a bad decision, revise a Skill, compare a new run, adopt the change at one site and roll it back. The product must survive restart and conflicting edits throughout this journey.

**[R02-02](../pages/R02-02.html) · What teams agree on first**

Freeze a minimal example per interface, stable identities, failure semantics and version rules. Each producer and consumer builds against the same versioned examples. Every team can start with local doubles. A shared contract is a design dependency. Waiting for a deployed service is a separate decision requiring explicit justification.

**[R02-03](../pages/R02-03.html) · First product acceptance / Pilot-42**

Use the normal editor, one durable worker, a local store and an isolated patch adapter. Exercise one seven-round performance workflow plus a small authoring and compatibility probe. Use deterministic external observations. A scripted sequence of screenshots or a hard-coded replay cannot qualify the runtime.

**[R02-04](../pages/R02-04.html) · Full product scope**

M4 includes mock PRs, changed heads and verified promotions. A patch-only pilot proves no merge. Full integration also needs nested Agents, evidence review, a single workspace and local debugging. Gate richer adapters, experiment management, regression automation and cost analysis independently.

**[R02-05](../pages/R02-05.html) · How to navigate**

In the V13 package, acceptance/M1.txt lists the 42 pilot cases due at build stage M5. Parallel_Delivery.md defines six additional joint checks. The full product additionally requires the nested execution and debugging gate. Assign engineering work by interface, with fixtures and joint tests.

## Independent work and integration

**[R03-01](../pages/R03-01.html) · What counts as an atomic deliverable**

Each card has one observable outcome, one accountable owner role, an input example, a success response, a failure response and an independent test. Split a card if parts can be accepted separately. Package boundaries do not mandate network services. Start with in-process calls and a durable local store.

**[R03-02](../pages/R03-02.html) · Prevent accidental dependencies**

Consume another component through its published interface only. Do not read its private tables, import its internal implementation, require its UI or use its deployment as a local test prerequisite. Each owner supplies a small adapter from the contract to its internal model. Local tests run without cloud credentials or a shared GPU.

**[R03-03](../pages/R03-03.html) · Day-one parallel work**

Canvas uses a fake validator. Runtime consumes a valid pinned plan. Inspector consumes an event log. Replay restores an immutable fixture. Evaluation consumes known outcomes. Revision management tests compare-and-swap locally. Teams may develop independent tests in parallel. Real integrations follow the build order.

**[R03-04](../pages/R03-04.html) · Necessary coordination**

Real validation precedes actual dispatch. A committed checkpoint precedes an actual fork. Real evidence precedes promotion. These are runtime ordering rules. Pairwise integration begins when two real endpoints are available. Keep the first complete path under continuous integration without a final all-team merge event.

**[R03-05](../pages/R03-05.html) · Contract evolution**

The provider owns compatibility. The consumer owns its expectations. Add optional fields only at extension points with defined defaults. Reject unknown executable semantics. Breaking changes require a new major version, old and new fixtures, an adapter or a documented refusal and a rollback test. Freeze only affected integrations.

## Extensibility | Prove a local change

**[R04-01](../pages/R04-01.html) · EXT / registry and adapter maintainers**

A supported component addition must fit one registered capability, its implementation, configuration and tests. The canvas reads public metadata for labels, ports, defaults and diagnostics. The worker resolves a reviewed handler by pin. Neither surface should need the concrete name of a newly added example.

**[R04-02](../pages/R04-02.html) · First change probe**

Add an L2 row to the existing counter collection without changing its type. The original Analyst still receives its prior projection. Adopt the mapping at only one site. Inspect both versions after restart. Verify authorized public values and absence of the restricted trace from the Agent envelope.

**[R04-03](../pages/R04-03.html) · Second change probe**

Register a new pure handler with an existing typed port and outcome. Invoke it on the canvas and through the same saved graph loader. Verify no case-specific scheduler branch, core table migration or hard-coded renderer change. Capture the changed-file list with the test evidence.

**[R04-04](../pages/R04-04.html) · Limits of the extension contract**

A new primitive that changes scheduling, trust or transaction semantics requires explicit core review. Prefer a workflow composed from existing primitives when it preserves behavior. Reject unsupported capability requests before dispatch and retain the draft with a path-specific repair instruction.

**[R04-05](../pages/R04-05.html) · Failure and removal**

A missing pinned revision cannot fall back to the newest revision. Previously recorded history remains readable within policy. Removing an adapter must leave unrelated graphs runnable. Never grant wider access through an extension than the caller and current policy permit.

## Composability | Preserve call boundaries

**[R05-01](../pages/R05-01.html) · COM / graph and runtime maintainers**

A leaf and a workflow-backed Agent expose the same declared interface. Callers consume typed public ports, outcomes and explicit effects. Internal artifacts and local state remain private. Resolve the entire dependency closure before launch and preserve revision digests.

**[R05-02](../pages/R05-02.html) · Pilot-42 contract probe**

Use one child twice with distinct projections. Confirm separate invocation identity, current inputs, outputs and trace links. Mutate one child workspace and verify the other is unchanged. A child cannot read a sibling's records or increase the permission set received from its caller.

**[R05-03](../pages/R05-03.html) · Nested execution**

Use a traceable call path, iteration vector and logical operation key. Seal each child return once. A crash between sealing and parent consumption cannot cause a second continuation. State and expense roll up once. Keep retry attempts separate from outer iterations.

**[R05-04](../pages/R05-04.html) · Depth and cycles**

Resolve aliases before checking ancestors. Sibling reuse is legal. Recursive dependency cycles fail with the full path. Configure the local test host so it counts the root as depth one and accepts up to eight levels. Reject depth nine before dispatch. Use bounded Loops for repetition.

**[R05-05](../pages/R05-05.html) · Later integration gate**

Full nested execution requires the supplied composition suite, child failure propagation and restart tests. Test the public call contract locally in Pilot-42. Do not claim full composition support on the strength of a simulated child alone.

## Evolvability | Close the feedback loop

**[R06-01](../pages/R06-01.html) · EVO / feedback, evaluation and revision maintainers**

From a selected event capture the observed behavior, expected property, reason, evidence references and scope. A correction appends a revision. A reviewer can accept, reject or request clarification. Preserve author, time and disposition. Enforce current access on derived summaries and exports.

**[R06-02](../pages/R06-02.html) · Turn feedback into a change**

Link a reviewed defect to an immutable regression case. Create a separate candidate revision of the relevant Skill. Preview changed pins, inputs, effects and callers. Branch before round 6. Rerun all reached suffix nodes. A passing replay of the old Skill cannot validate a change.

**[R06-03](../pages/R06-03.html) · Adopt deliberately**

Compare the candidate against the same baseline and the independently reviewed case. Require a passing applicable suite and authorized human approval tied to candidate, scope and evidence digests. Reject stale heads, incompatible interfaces, missing evidence or widened grants. Never adopt a debug workspace as production code.

**[R06-04](../pages/R06-04.html) · Rollback is a new change**

Create a new caller revision restoring the earlier compatible binding. Preserve unrelated intervening edits and the full revision history. Existing runs keep their pins subject to current access. Rollback does not reverse external writes. Show any necessary remediation separately.

**[R06-05](../pages/R06-05.html) · Close and reopen**

Mark feedback resolved only after a fresh run verifies the adopted revision. A failed post-adoption check reopens the issue and offers a scoped rollback. Keep the case active across releases. Automated suggestions remain proposals and cannot approve their own changes.

## Maintainability | Protect ownership

**[R07-01](../pages/R07-01.html) · MNT / Module maintainers and integration lead**

One canonical definition owns each rule. Canvas, import and launch use the same validator. Debugging and experiments launch through the normal scheduler. Tests use independent expected values. Keep the policy decision at the trusted execution boundary even if the UI also previews it.

**[R07-02](../pages/R07-02.html) · Persistence**

Each module owns private state and migrations. In a shared database, write access stays with the owner. Where state, event and next work must commit atomically, one runtime transaction owns all three. Use projections for downstream views. Never split a necessary transaction to satisfy an ownership diagram.

**[R07-03](../pages/R07-03.html) · Change impact**

Each change lists public interfaces touched, supported readers, affected callers and tests. The first extension probes must demonstrate no changes to unrelated modules. A genuinely cross-cutting change requires a short decision record explaining why a local adapter would be insufficient.

**[R07-04](../pages/R07-04.html) · Compatibility and diagnostics**

Reopen a previous project and inspect an earlier run after an upgrade. Preserve old pins and layout. Stage migration on a copy and verify recovery after interruption. A missing feature yields a stable error code, authorized location and correction. Retain the last working revision.

**[R07-05](../pages/R07-05.html) · Operational ownership**

Attach a reproduction command, fixture version, relevant logs and owner to every failed integration. Route contract drift to the provider and consumer together. Do not leave a broken shared interface enabled by default. Roll back the changed adapter or disable the affected capability.

## Testability | Make failure reproducible

**[R08-01](../pages/R08-01.html) · TST / Work card owners and independent reviewers**

Each card ships a test runnable from a clean checkout with local data. Use deterministic clocks, generated identities with stable mapping, fault injection and audited adapters. Exercise valid, invalid and duplicate requests. Compare against fixed expectations outside the implementation under test.

**[R08-02](../pages/R08-02.html) · Three levels of evidence**

First run the owner logic against doubles. Then connect each real producer to its real consumer. Finally execute the full Pilot-42 path through the normal UI and worker. Record which components were simulated. Passing fixture validation alone cannot satisfy the second or third level.

**[R08-03](../pages/R08-03.html) · Fault boundaries**

Interrupt launch, committed transition and adoption acknowledgment independently. Retry with the same operation identity. Assert one durable result and one receipt. A different payload under the same key conflicts. A revoked user cannot read restricted evidence or cause adoption by retry.

**[R08-04](../pages/R08-04.html) · External observability**

Start with a model adapter exposing no token count. Capture observable attempts, times and side effects. Validate the same decisions with a reporting adapter. Report unknown fields explicitly. Keep deterministic correctness independent of telemetry completeness.

**[R08-05](../pages/R08-05.html) · Regression discipline**

Separate synthetic correctness from real model quality and device performance. Pin versions and retain first divergence. Do not silently update expected results, discard failed trials or treat unavailable infrastructure as success. An intentional behavior change requires reviewed expectations.

## Pilot-42 demonstration | One real iteration

**[R09-01](../pages/R09-01.html) · Step 1 / Create and inspect**

Use the normal graph editor and a real persisted definition. Run the seven-round fixture from 130 to 69 microseconds. Inspect round 6 and verify its baseline of 80. Attach feedback about a poor strategy choice to that exact invocation. Save a reviewed test requiring the new strategy under the selected fixture.

**[R09-02](../pages/R09-02.html) · Step 2 / Change a single binding**

Revise a Skill at site A. Leave site B pinned. The deterministic test adapter must read the selected Skill and produce the corresponding plan. Simulate measurements by plan identity. Never inject a passing verdict. The earlier strategy produces 76 µs in Round 6. The revised strategy produces 68 µs.

**[R09-03](../pages/R09-03.html) · Step 3 / Fork and challenge**

Reuse rounds 1-5 as read-only records. Prove zero prefix dispatch. An unchanged control reruns rounds 6 and 7. The candidate reruns 6 and exits. Inject a bad candidate and missing evidence separately. Neither can be adopted. The 68 µs result proves fixture behavior only.

**[R09-04](../pages/R09-04.html) · Step 4 / Promote and roll back**

With approval, update only site A. Verify a fresh run from round 1. Reopen the project after restart. Restore A through a new revision. Verify the original behavior, the unaffected site B, a running instance still pinned to its earlier revision and the unmodified parent trace.

**[R09-05](../pages/R09-05.html) · Step 5 / Release evidence**

Repeat after a lost acknowledgment and a stale concurrent update. Verify no duplicate revision or external write. The reviewer receives trace IDs, graph and Skill digests, per-card outcomes, actual call counts and the rollback receipt. Fail closed if required proof is missing.

## Release decision and parallel roadmap

**[R10-01](../pages/R10-01.html) · Pilot-42 / Required for a pilot**

Use the explicit case manifest in the package. All 42 mandatory cases and joint checks G1–G6 must pass on the same candidate build. No skipped, unknown or unverified required case qualifies. Require two clean runs from separate stores plus the specified fault scenarios. These are the acceptance criteria for the first pilot.

**[R10-02](../pages/R10-02.html) · Pilot-42 / Explicit limits**

A single-user local host with role fixtures is sufficient. Use the real editor, validator, durable runtime, inspector, case store and revision commit path. Script external observations only in the end-to-end test. No production publication, full hosted service, distributed scheduler or live GPU access is required.

**[R10-03](../pages/R10-03.html) · Integration / Expand only proven interfaces**

Integrate the nested runtime, live controls, full inspection and fault recovery. At M6, run the 16 conversion and 25 integration cases plus applicable inherited checks. Account for all 266 IDs. Report the three LAB research cases separately. Complete the mock review and merge lifecycle, two-arm experiments, first differences and CI regression. Enable a capability only after its integration evidence passes.

**[R10-04](../pages/R10-04.html) · Research / Invest from observed need**

Evaluate deeper graph overlays, cost attribution and calibrated live trials using the investment criteria. Keep selective reuse and assisted diagnosis behind research gates. Unknown dependencies never justify skipping suffix execution.

**[R10-05](../pages/R10-05.html) · Decision rights**

One owner accepts each local deliverable. Both sides accept an interface change. The integration lead assembles the release evidence. The product owner accepts the pilot scope. An unresolved blocker stays visible with its owner and reproduction. Defer optional work without weakening a mandatory check.

## Product blueprint

**[R11-01](../pages/R11-01.html) · Product requirements and investment plan / V13.0 baseline**

Deliver one complete workflow first. An author edits a Loop on the canvas, runs it, inspects a decision, forks at round 6 and verifies the changed result. Record enough evidence to turn a failure into a repeatable test. A provider that exposes no token counts must support this entire journey.

**[R11-02](../pages/R11-02.html) · Committed design**

Replay the recorded prefix without dispatch. Restore the outer-round boundary. Execute every reached suffix node again. Preserve the original run, data versions, computation history and control decisions. Isolate external writes. Keep dependency records even when a future reuse decision cannot yet be justified.

**[R11-03](../pages/R11-03.html) · Recommended sequence**

P0 proves authoring, inspection, safe branching, basic checks and a small regression suite. P1 adds repeated paired trials, structured comparison and regression automation. P2 adds cost attribution and propagation views when evidence supports them. P3 holds research options. These priorities rank work within a stage. M0–M6 specify delivery order.

**[R11-04](../pages/R11-04.html) · How to read this document**

This section describes the editing model, debugger, checks, experiments and investment options. Apply the release scope above when planning delivery.

**[R11-05](../pages/R11-05.html) · Readiness**

Start in an empty repository with the M0 bootstrap. Build the host in stages M1–M6, including the editor, policy checks, scheduler and storage. The V13 engineering package supplies M0 executable code. The illustrated Studio is a separate prototype. The pilot and integrated product require separate evidence.

## Product priorities and exit gates

**[R12-01](../pages/R12-01.html) · P0a / Run a graph that an author can change**

Build one graph validator and extend the durable worker from M0. Start with the profile demonstration and the author-created count Loop. Changing only the repeat destination must change the result from 6 to 7. Reopening the original revision must still yield 6. Inspect the exact input mappings after restart.

**[R12-02](../pages/R12-02.html) · P0b / Explain and branch a multi-round run**

Record observable usage, dependencies and recoverable checkpoints at commit. Select the start of Round 6 of 7. Show zero prefix dispatches, new suffix identities, no external writes and an unchanged parent. Start with local patches. Block workflows requiring merge until the mock adapter passes its isolation tests.

**[R12-03](../pages/R12-03.html) · P0c / Protect the first fix**

Add typed, observational assertions and Save as test. Run one positive case, one deliberate failure and one missing-evidence case. Demonstrate the same tests with a provider that returns no usage. Do not delay this slice for a dashboard, an experiment service or a general rule language.

**[R12-04](../pages/R12-04.html) · P1 / Scale comparison safely**

Run two pinned variants from one boundary under a shared budget. Compare first differences, outcomes and measured effort. Automate the small suite in CI after repeated offline runs are stable. Complete mock approval and nested recovery tests before claiming full debugger coverage.

**[R12-05](../pages/R12-05.html) · P2 and P3 / Expand only when justified**

Invest in deeper profiling and graph overlays when they can change a decision. Prototype assisted diagnosis and selective reuse separately. Keep their research gates independent of required local controls.

## How to judge return on investment

**[R13-01](../pages/R13-01.html) · Prioritize blockers, then compare incremental returns**

Isolation, recoverability and reproducible evidence are release gates. Rank optional features by frequency of the problem, addressable effort per occurrence, implementation and maintenance burden, and confidence. High, medium and low are relative judgments. They are not measured financial returns.

**[R13-02](../pages/R13-02.html) · Measure before expanding**

Sample comparable debugging sessions. Record time to first verified diagnosis, operator minutes, repeated jobs, newly consumed device time, regressions caught and false alerts. Compare the same workflow families and input sizes. Separate elapsed time from active engineer effort. Include storage and recording overhead.

**[R13-03](../pages/R13-03.html) · Worked example / Planning assumptions only**

At 12 investigations per month, saving 20 active minutes each saves 4 hours monthly. A 16-hour addition with 1 hour of monthly maintenance breaks even after 16 / (4 - 1), or about 5.3 months. At 3 investigations monthly the net saving is zero. Defer unless risk reduction independently warrants it.

**[R13-04](../pages/R13-04.html) · Keep units honest**

For a five-round prefix, count avoided calls directly from the source ledger. Estimate avoided time from comparable history and label the counterfactual. Never add overlapping GPU time to developer time as if both were labor. Report actual invoices separately. Missing token counts do not invalidate measured elapsed time.

**[R13-05](../pages/R13-05.html) · Decision review**

Review observed demand, support costs and test outcomes after the first usable slice. Promote work that repeatedly removes a documented bottleneck. Defer expensive automation when an existing manual step is rare. Record the rationale, owner, evidence and revisit condition in the backlog.

## Core product

**[R14-01](../pages/R14-01.html) · Explain a result**

An engineer should be able to assemble an Agent system on a canvas, run it, inspect what each Agent actually received and change one component without disturbing other workflows.

**[R14-02](../pages/R14-02.html) · Run a component twice**

A definition describes a reusable component. A binding selects its version and data at one site. An instance records the exact invocation.

### What each user needs to accomplish

**[R14-03](../pages/R14-03.html) · Workflow author**

Action — Connect Agents, data and controls, then save the graph. · Observable result — Another author can import it and reproduce its routes.

**[R14-04](../pages/R14-04.html) · Component owner**

Action — Revise a Skill or data type and inspect its callers. · Observable result — Only explicitly selected callers adopt the change.

**[R14-05](../pages/R14-05.html) · Reviewer**

Action — Trace a claim or optimization back to its inputs. · Observable result — The exact evidence, version, decision and unresolved issues are visible.

**[R14-06](../pages/R14-06.html) · The first product demonstration**

Append an L2 hit-rate row to the existing counter collection. Show that the Analyst still receives its original input. Then connect the new counter to one call site and compare the two runs. A single example now tests data evolution, reuse, permissions and replay.

**[R14-07](../pages/R14-07.html) · Scope of this release**

Build one visual environment with one execution engine. Start with local storage and synthetic examples so the team can verify the design without a GPU or external credentials.

## Three views for authoring

**[R15-01](../pages/R15-01.html) · Change the view**

Combined, Data and Control share one graph. During a run, the inspector adds a Computation view for reviewing the operations that actually ran.

**[R15-02](../pages/R15-02.html) · Follow a measurement through the graph**

Measure sends control to Decision. The measured latency and the goal enter Decision through separate Data nodes. Decision passes control and its Boolean result to Branch. True selects Exit. False requests Repeat. If budget remains, carry the verified latency back to Measure for the next Round.

```mermaid
flowchart TD
    M[Measure] --> D{"At goal?"}
    M -.-> V["76 µs"]
    V -.-> D
    G["Goal 70 µs"] -.-> D
    D --> B[Branch]
    D -.-> R[False]
    R -.-> B
    B -->|Repeat| M
    B -->|Exit| E[End]
```

**[R15-03](../pages/R15-03.html) · Follow a dashed edge**

On the workflow canvas, solid arrows show control routes. Dashed arrows show data bindings. A Boolean result reaches Branch as data, and Branch activates exactly one control route.

**[R15-04](../pages/R15-04.html) · Compare 76 with a 70 µs ceiling**

In the synthetic example, Measure emits 76 µs. Decision compares it to 70 µs using the test latency ≤ goal. The result is false. Branch takes the repeat route and carries 76 µs into the next iteration.

### What an author can change

**[R15-05](../pages/R15-05.html) · Computation**

Author action — Use a Skill or open a child workflow inside an Agent. · Execution rule — The caller uses named inputs, outputs and return paths.

**[R15-06](../pages/R15-06.html) · Data**

Author action — Connect multiple inputs and outputs. Reuse one value at several sites. · Execution rule — Each output has a data node. A reader receives only its authorized selection.

**[R15-07](../pages/R15-07.html) · Control**

Author action — Use Decision and Branch, or split work with Fork and Join. · Execution rule — A branch selects one case. A join waits for the required arms.

**[R15-08](../pages/R15-08.html) · Loop**

Author action — Choose the repeat destination, carried values and limit. · Execution rule — The next iteration receives only the declared feedback.

**[R15-09](../pages/R15-09.html) · When a node can run**

The node needs an active control path and all required inputs. A value arriving on an inactive branch cannot trigger execution.

## A new field should be a local change

**[R16-01](../pages/R16-01.html) · Extend a record or append a row**

Authors can edit the shape of a record, add measurements and choose what each consumer receives. Appending an L2 counter row changes the value. Adding a new field to the record changes its type. Callers receive only their selected fields.

### A profile grows while the Analyst keeps two input ports

**[R16-02](../pages/R16-02.html) · Measured latency**

Sample value — 76 µs · Binding A — Included · Binding B — Included

**[R16-03](../pages/R16-03.html) · Bandwidth**

Sample value — 315 GB/s · Binding A — Included · Binding B — Included

**[R16-04](../pages/R16-04.html) · Occupancy**

Sample value — 68% · Binding A — Omitted · Binding B — Omitted

**[R16-05](../pages/R16-05.html) · L2 hit rate**

Sample value — 87% added later · Binding A — Omitted · Binding B — Included

**[R16-06](../pages/R16-06.html) · Trace attachment**

Both bindings exclude the private trace. The Analyst may receive neither its metadata nor its bytes. An authorized reviewer may inspect the artifact through a separate access path.

**[R16-07](../pages/R16-07.html) · Count the consumer ports**

The two inputs are the selected profile and the 70 µs goal. Adding a counter row changes the data version. Adding a field to the record changes the type version. Selecting another counter for one call changes that caller’s revision.

### Choose an editor that matches the value

**[R16-08](../pages/R16-08.html) · Scalar or record**

Editing surface — Unit-aware control or field tree · Example — Goal, shape, data type

**[R16-09](../pages/R16-09.html) · Collection or map**

Editing surface — Table with stable keys and filters · Example — Hardware counters

**[R16-10](../pages/R16-10.html) · Document**

Editing surface — Text, Markdown or code editor · Example — Root cause analysis

**[R16-11](../pages/R16-11.html) · Artifact**

Editing surface — Versioned reference and preview · Example — Trace, image or PDF

**[R16-12](../pages/R16-12.html) · A correction has a history**

Keep measured results and approved evidence as snapshots. An editable copy gets a new identity. A simulated value cannot authorize a live result.

## An Agent can contain a workflow

**[R17-01](../pages/R17-01.html) · Package a workflow**

The author can collapse a workflow into one reusable Agent, inspect its public ports, then open its internal graph. Each call has private state and local limits within a shared run budget.

**[R17-02](../pages/R17-02.html) · A component name and an execution record**

In this example, “Round” is the name of a Workflow Agent. Its local Loop evaluates candidates. Each Candidate Agent contains an Analyst and an Implementer. The parent compares the verified return with its goal. Every runtime Round still belongs to a particular Loop instance.

### Composition example with two parent Rounds and three local Rounds

**[R17-03](../pages/R17-03.html) · Outer Round 1 / Local Round 1**

At 99 µs, the candidate reduces the verified 100 µs baseline by 1%. The child rejects it and evaluates another candidate against 100 µs. The parent waits.

**[R17-04](../pages/R17-04.html) · Outer Round 1 / Local Round 2**

At 76 µs the candidate saves 24%. The child returns 76 µs. This exceeds the 70 µs ceiling, so the parent begins its second Round with 76 µs.

**[R17-05](../pages/R17-05.html) · Outer Round 2 / Local Round 1**

The next child starts its local count at one. Its 69 µs result improves on 76 µs by about 9.21% and meets the 70 µs goal.

**[R17-06](../pages/R17-06.html) · Check a 1% gain against 3%**

This synthetic fixture requires at least a 3% reduction for each accepted change. The first candidate saves only 1%. Across the two accepted rounds, latency falls from 100 to 69 µs, a 31% reduction.

**[R17-07](../pages/R17-07.html) · Failure stays visible**

If both local candidates fail, the child returns a partial result with the verified 100 µs baseline. The parent records that outcome without promoting a failed candidate.

## A reviewer can follow every claim

**[R18-01](../pages/R18-01.html) · Answer the Windows question**

The Wiki workflow answers a release question. Does kernel K support Windows in R2, and did Windows CI verify it? A corrected source changes what the author can safely publish.

### The original summary supported both claims

**[R18-02](../pages/R18-02.html) · C7 · Support**

Original citation — Release summary v1 · After the correction — Use the corrected release summary v2 to confirm support.

**[R18-03](../pages/R18-03.html) · C9 · CI result**

Original citation — Release summary v1 · After the correction — Use the R2 CI log. The old summary referred to an R1 test.

**[R18-04](../pages/R18-04.html) · Withhold the R2 CI log**

An authorized search finds no R2 log. In iteration 2 approve C7 alone. Two unchanged searches in iterations 3 and 4 lead to a partial answer with Q2 unresolved and C9 omitted. A required lookup denied by policy fails with access_denied.

### Who is responsible for what?

**[R18-05](../pages/R18-05.html) · Researcher**

Observable responsibility — Find source revisions, quotations and coverage gaps.

**[R18-06](../pages/R18-06.html) · Source Reviewer**

Observable responsibility — Independently assess every source revision. Record failed reads and approve only after a successful read. Search for contrary evidence for each critical question. The host records actual access.

**[R18-07](../pages/R18-07.html) · Writer**

Observable responsibility — Use approved excerpts and scope. Cite exact revisions.

**[R18-08](../pages/R18-08.html) · Final Reviewer**

Observable responsibility — Check each claim and all critical questions. Return source defects to research and unsupported wording to writing. If both occur, resolve evidence first and retain the wording issue.

**[R18-09](../pages/R18-09.html) · Runtime**

Observable responsibility — Enforce role access, reopen directly and indirectly dependent claims and seal only the current verified subset.

**[R18-10](../pages/R18-10.html) · What crosses a role boundary**

The Writer receives permitted evidence and structured issues. Private reviewer instructions, search history and credentials remain confined to the authorized role.

## What happened in this iteration?

**[R19-01](../pages/R19-01.html) · Move the history cursor**

Choose a run, expand its Loop and select an iteration. The canvas, timeline and results move together. Step backward to see what was known at a particular event.

**[R19-02](../pages/R19-02.html) · Observe the first local candidate**

Run A · Round 1 · Local Round 1. The observed latency is 99 µs. The reduction of 1% misses the required 3%. The verified baseline stays at 100 µs.

### Inspect three aspects of the same result

**[R19-03](../pages/R19-03.html) · Data / Find the carried input**

What the user sees — Follow the 76 µs input of round 2 back to round 1. The second local Round produced it. The rejected 99 µs sample stays in the local audit history.

**[R19-04](../pages/R19-04.html) · Computation / Inspect the candidate**

What the user sees — Inspect the plan, patch, measurement and validation. Open the actual inputs and outputs of each operation, including its failed attempts and returned values.

**[R19-05](../pages/R19-05.html) · Control / Follow the repeat**

What the user sees — The first check rejects the change, so only the inner Loop repeats. The parent compares 76 with 70 after the accepted candidate and starts round 2.

### Compare the same 69 µs result in two runs

**[R19-06](../pages/R19-06.html) · Run A / Outer Round 2**

Goal — 70 µs · Decision — 69 ≤ 70 · What happened at the limit — Exit with target_met. The run completes.

**[R19-07](../pages/R19-07.html) · Run B / Outer Round 2**

Goal — 68 µs · Decision — 69 > 68 · What happened at the limit — Repeat is denied at the two-Round limit. The run ends partial with budget_exhausted and retains 69 µs.

**[R19-08](../pages/R19-08.html) · Inspect history without changing it**

Pin an earlier round while new work continues. Return to live updates explicitly. Opening an old result reads authorized records without running any Agent or tool again.

## How the team can review progress

**[R20-01](../pages/R20-01.html) · Review the design**

Use the same product demonstration for architecture review and engineering acceptance. Ask the engineer to show the actual version, input and route at each step.

### Five demonstrations for a release review

**[R20-02](../pages/R20-02.html) · 1 Evolve a profile**

Evidence the reviewer should see — DAT-01, DAT-02, OBS-02. Add a counter, check the original input, change the mapping and compare both runs.

**[R20-03](../pages/R20-03.html) · 2 Reuse a component**

Evidence the reviewer should see — LIB-01, AGT-04. Update one caller, reopen the project and verify the other caller still loads its pinned version.

**[R20-04](../pages/R20-04.html) · 3 Run a nested loop**

Evidence the reviewer should see — CMP-02, CMP-07. Inspect a rejected candidate in a successful Round. Restart after a child returns and verify one continuation.

**[R20-05](../pages/R20-05.html) · 4 Verify a decision**

Evidence the reviewer should see — WIKI-02, PERF-01. Trace a corrected answer and a promoted baseline back to source revisions and verified measurements.

**[R20-06](../pages/R20-06.html) · 5 Explain an iteration**

Evidence the reviewer should see — TRC-02, TRC-03, TRC-05. Trace the 76 µs input to its source. Show why two runs at 69 µs took different exits.

### Where the implementation details live

**[R20-07](../pages/R20-07.html) · What can authors reuse?**

Engineering owner — 01 Component library · 02 Models and tools

**[R20-08](../pages/R20-08.html) · What can they edit?**

Engineering owner — 03 Skill Editor · 04 Data Editor

**[R20-09](../pages/R20-09.html) · How do components connect?**

Engineering owner — 05 Agent Editor · 06 Workflow canvas

**[R20-10](../pages/R20-10.html) · How do we verify a run?**

Engineering owner — 07 Runtime · 08 Run inspection

**[R20-11](../pages/R20-11.html) · How to read the engineering package**

Open START_HERE.md in the V13 implementation package. Shared contracts define cross-module rules. Use the case IDs above to find scenarios in acceptance/Coverage.csv. Report synthetic, live and unverified checks separately.

## Round-based visual debugging

**[R21-01](../pages/R21-01.html) · Start a new execution at Round 6**

A developer investigating round 6 opens the recorded run and selects Start of round 6. The canvas highlights rounds 1-5 as recorded and marks the next entry as new execution. Jumping directly to the boundary is allowed. Watching five rounds play is optional.

**[R21-02](../pages/R21-02.html) · Record / Replay / Fork**

Record each invocation, value and transition as it commits. Replay moves a read-only cursor through authorized history. Fork creates a separate run from a committed outer-loop boundary. It reruns every node reached from that point, including independent nodes, child workflows, reviewers and validators.

**[R21-03](../pages/R21-03.html) · Where changes take effect**

Before 6 means five recorded rounds. After 6 means six recorded rounds and a start at 7, provided a continuation exists. Selecting an inner Round or attempt offers its enclosing round start with an explicit preview. A terminal exit has no next round. Its own start remains selectable.

**[R21-04](../pages/R21-04.html) · What stays fixed**

The original run, earlier decisions and baseline remain intact. A branch-local override takes effect at the boundary. A goal of 68 µs applied after Round 6 answers a different question from a goal of 68 µs applied at the start. For a whole-run change, offer a fresh run from round 1. Never silently reinterpret earlier decisions.

**[R21-05](../pages/R21-05.html) · Release boundary**

Select any visible Loop instance and any recorded Round at any depth. Display experiment number, nested Round and transport attempt separately. Revalidation can increment the iteration without consuming an experiment. Live breakpoints and stepping are required. Execution forks require a safe outer boundary. Arbitrary restart and selective suffix reuse remain deferred.

## What the developer sees

**[R22-01](../pages/R22-01.html) · One history for the graph, timeline and inspector**

Select a run, expand its Loop and scrub to an event. Previous, Next and Jump change only the historical cursor. Show the state known at that point, including the active invocation and the values available to it. A pinned cursor stays put while live events arrive. Return to live explicitly.

**[R22-02](../pages/R22-02.html) · Prepare a branch**

Select Fork before or Fork after. Show parent ID, boundary, carried baseline, remaining budgets, workflow pins and external effect mode. List inherited Rounds and the first new entry. Mark later Rounds as conditional on the new results. Offer only editable typed inputs and compatible published Skill revisions at named call sites. Show old and new values and their effective scope.

**[R22-03](../pages/R22-03.html) · Validate before starting**

Block incompatible ports, missing snapshots, unauthorized inputs and unresolved writes. Explain the reason and offer an earlier valid boundary or a fresh run where permitted. Changing the graph requires a fresh run in this release. Cancel leaves no branch. Confirm once to create a child and select its first new event.

**[R22-04](../pages/R22-04.html) · Compare outcomes**

Align outer iteration, call path, inner iteration and attempt. Display the first changed input, first changed decision and first changed effective route separately. Show missing work as skipped or absent. Compare final verified results, status, elapsed time, actual new calls and GPU usage where measured. Exclude inherited cost from new spend.

**[R22-05](../pages/R22-05.html) · Explain the evidence**

Data view links each consumed version to its producer. Computation shows plans, patches, measurements and validation. Control shows operands, requested route, actual route and override reason. Distinguish recorded, newly executed, simulated and unavailable evidence. Never present a simulated merge as a production result.

## Recording and recovery

**[R23-01](../pages/R23-01.html) · Keep restart boundaries separate from the viewing cursor**

At initialization and every accepted outer repeat, seal the next entry with the committed state. Include typed carry, immutable input references, graph and binding pins, workspace tree digest, baseline evidence, remaining budgets, policy context and the event high-water mark. The first new node is the saved destination, which may be revalidation.

**[R23-02](../pages/R23-02.html) · Trace identity**

Key each occurrence by run, invocation path, Loop path and iteration vector, node, operation and attempt. Keep the owning run on inherited entries. Link a branch to its parent, boundary digest, prefix end, override digest and new ID. A fork of a fork resolves the visible ancestry without copying or renumbering prior events.

**[R23-03](../pages/R23-03.html) · Dependency ledger**

Record actual reads and writes as immutable value versions with port, producer, consumer and mapping revision. Capture branch predicates, control predecessors, child returns, join arms, prior-round carry and artifact digests. Include rejected attempts and ignored events with explicit disposition. Only committed values feed the next round.

**[R23-04](../pages/R23-04.html) · External dependencies**

Pin Skill, prompt template, model settings, tool and adapter revisions. Capture source commit, compiler, driver, device, benchmark inputs and observed external versions where available. Mark hidden or unobserved dependencies unknown. Record approved evidence and reason codes only. Exclude credentials and private reasoning.

**[R23-05](../pages/R23-05.html) · Consistency**

Commit the transition, trace references, next work and boundary pointer atomically. Verify referenced blobs before use. Crash recovery resumes the same operation with the existing idempotency key. A confirmed fork uses new keys. If a snapshot expires, retain permitted navigation and disable that fork. Never reconstruct state by rerunning the prefix.

## Execution and side effects

**[R24-01](../pages/R24-01.html) · Give each fork a new identity and isolated workspace**

Recheck access to the source, artifacts, selected pins and new execution at confirmation. Validate the preview digest. Restore the verified workspace into an isolated branch, apply approved overrides and queue the saved entry once. Keep parent budgets and deadlines unchanged. Preserve consumed loop and experiment counts in the child. A fork grants no extra iterations.

**[R24-02](../pages/R24-02.html) · No suffix cache**

Dispatch every reached operation through the normal scheduler with branch-local identities. Even unchanged inputs trigger execution. Recompute routes from new results. Discard old approvals, leases, pending jobs and event subscriptions for future work. Bind new waits to the new run. Never import a parent event as a child approval.

**[R24-03](../pages/R24-03.html) · Patch mode by default**

Write a local diff and manifest with base tree, resulting tree, patch digest and evidence IDs. Apply only in the isolated worktree. Missing or incompatible base blocks execution. A workflow needing review or merge must stop at that gate unless a compatible simulator is selected. A local patch alone cannot satisfy a merge gate.

**[R24-04](../pages/R24-04.html) · Mock PR mode**

Assign each debug branch isolated mock PRs. Match the provider account, repository ID and PR ID before checking the current head and target. Deduplicate deliveries. Preserve the original deadline across repeated waits. Simulated merges affect the isolated tree only. Block real writes in both debug modes.

**[R24-05](../pages/R24-05.html) · Measurement and failure**

Allow an explicitly authorized, bounded GPU job on an isolated tree. Tag hardware observations separately from simulated lifecycle events. Keep the last verified baseline on failure. Cancellation stops new dispatch and reconciles in-flight work. A later production run requires fresh authorization, validation and external gates.

## Review with six recorded rounds

**[R25-01](../pages/R25-01.html) · Seven-Round fixture / Target at most 70 µs**

All values are in µs. The seven-Round fixture starts at 130. Rounds 1-5 verify 120, 110, 100, 90 and 80. Round 6 verifies 76. Round 7 verifies 69 and completes. A required assertion that failed in Round 6 still fails the separate test verdict. The local gate accepts reductions of at least 3 percent. The parent checks the goal only after acceptance.

**[R25-02](../pages/R25-02.html) · Experiment A / Change the sixth candidate**

Fork before 6 and inject a synthetic observation of 68. The carried baseline is 80. A 15 percent reduction passes and ends the branch at 6. Rounds 1-5 incur zero new calls. Round 7 is absent. The parent still ends at 69 in round 7.

**[R25-03](../pages/R25-03.html) · Experiment B / Same output, fresh execution**

Fork before 6 with no override. Execute both rounds 6 and 7, including analysis and validation. The scripted fixture reproduces 76 and 69 with new operation IDs. Equal outputs alone cannot prove correct execution. Check the invocation ledger and the absence of inherited suffix records.

**[R25-04](../pages/R25-04.html) · Experiment C / Change only the goal**

Fork after 6. Start at 7 with 76 and a branch goal of 68. The new 69 µs result misses the goal. The requested repeat becomes budget_exhausted. The branch is partial. No round 8 starts. A fresh run with goal 68 throughout is a different experiment.

**[R25-05](../pages/R25-05.html) · Release evidence**

Demonstrate the three experiments, a rejected candidate, a fork of a fork and an interrupted launch. Provide per-case traces and effect counts. Run the supplied inspection suite and the DBG suite. Future node reuse requires dependency completeness and independent validation. This release records dependencies for diagnosis only.

## Usage when providers reveal little

**[R26-01](../pages/R26-01.html) · Capability detection is per request and per metric**

Always record host-observable operation and attempt IDs, time boundaries, adapter outcome and retry disposition. Record input, output, cached and reasoning token counts only when exposed and allowed. An opaque Agent call may hide many model requests. Label it as one host invocation. Never infer its internal call count.

**[R26-02](../pages/R26-02.html) · Reported, estimated and unknown**

A final provider usage record is reported for its stated scope. A local tokenizer can estimate visible text only. Store tokenizer revision, covered segments and omissions. Do not reconstruct hidden instructions or reasoning. If text access is prohibited or the tokenizer is unsuitable, leave the value null with a reason.

**[R26-03](../pages/R26-03.html) · Do not turn partial data into a total**

Show known sums with coverage by metric and eligible attempt count. If 6 of 10 attempts report 8,000 tokens, show 8,000 reported across 6 of 10 attempts. The full total is unknown. Separate estimates and unavailable calls. Do not extrapolate missing traffic or rank a partially covered branch as cheaper.

**[R26-04](../pages/R26-04.html) · Streaming, retries and billing**

Deduplicate final reports by request identity. Never add cumulative streaming snapshots. Keep separately dispatched retries because they may consume resources. A failed request without usage is unknown. Keep account-wide or delayed bills at the reported scope unless a reliable mapping arrives. A token estimate is not an invoice.

**[R26-05](../pages/R26-05.html) · Fallback and budget behavior**

Compare verified success, observed elapsed time, host attempts, retries and measured GPU time with scope labels. Enforce local limits on dispatches, time and available job quotas. A hard token cap requires an enforceable provider limit or provable reservation. Otherwise reject that cap explicitly and offer supported alternatives.

## Assertions and saved regression cases

**[R27-01](../pages/R27-01.html) · Mark the first violated expectation on the canvas**

Attach a typed check to a node output, Loop exit or sealed result. Select its scope, field, operator, threshold, unit and severity. Preview against an authorized historical event. Save an immutable revision. Evaluation is deterministic and side-effect free. An observational failure cannot rewrite the recorded route.

**[R27-02](../pages/R27-02.html) · Three examples**

Require at least 3 percent gain on an accepted candidate. Require an authorized evidence reference for an approval. Warn when a rejected hypothesis recurs against the same baseline and context. A rejected sample of 99 against 100 is a valid rejection. Flag it only if promoted or if its rejection was mishandled.

**[R27-03](../pages/R27-03.html) · Verdicts**

Return pass, fail, unknown or skipped. Missing required evidence is unknown. A rule on an unreachable node is skipped. A required unknown blocks a passing release verdict. A warning never silently becomes a hard gate. Show rule version, operands, value links, tolerance and the first failure. Never expose protected operands.

**[R27-04](../pages/R27-04.html) · Save as test**

Capture a permission-checked fixture, graph and dependency pins, mock events, input data and independent expected properties. Review and redact before saving. Exclude credentials, private prompts and raw sensitive outputs. A new assertion over recorded history tests that history. A changed Skill requires fresh execution to test its behavior.

**[R27-05](../pages/R27-05.html) · Minimum suite**

Keep a successful fork, a bad promotion and a missing evidence case. Include one nested retry and one stale approval before enabling CI. A failed run cannot update its own expected answer. Require an explicit reviewed revision for golden changes and preserve the old baseline.

## Paired experiment management

**[R28-01](../pages/R28-01.html) · Start from a question and a pinned baseline**

Create an experiment from one committed checkpoint. Name the hypothesis, primary metric, guardrails, changed field, paired repetitions and stop conditions before launch. Use two variants first. Verify compatible interfaces and authorizations. Show all changed pins and flag multi-change trials as exploratory.

**[R28-02](../pages/R28-02.html) · Execution policy**

Rerun both suffixes. Keep the same starting tree, inputs, remaining iteration counts and comparable device conditions. Alternate or randomize order and record it. Enforce a shared ceiling across arms and retries. When one arm fails, keep its status and cost. Cancellation leaves a visible incomplete pair.

**[R28-03](../pages/R28-03.html) · Measure the right effect**

Compare verified correctness and success rates before speed. Report attempted, valid, failed and incomplete pairs. For matched positive latencies use the median of 100 × (control − candidate) / control across valid pairs and show individual differences. Include sample count and dispersion. A single trial supports debugging only. Set decision thresholds before interpreting a winner.

**[R28-04](../pages/R28-04.html) · Scope of the claim**

A fork at 6 estimates the effect of a new strategy given the first five rounds. To assess the whole policy, rerun from round 1 on held-out workloads. For a VanillaAgent versus PerfAgent study, pin equivalent tools, budgets and workloads. Report human PRs separately as reference points.

**[R28-05](../pages/R28-05.html) · Minimal release**

Reuse the M1 launch path. Add the persisted case store and paired comparison at M5. A batch manifest and a queue are sufficient. Defer a general search engine, automated tuning and large parameter grids until paired results are reliable and the expected benefit exceeds scheduling cost.

## Visual differences and cost profiling

**[R29-01](../pages/R29-01.html) · First divergence / P1**

Align by logical scope, iteration, call site and attempt. Show changes to inputs, bindings, decisions and actual destinations separately. Give both paths a link to the relevant event. Mark missing nodes explicitly. Independent arms may have more than one earliest difference. Never infer causality from timestamp order.

**[R29-02](../pages/R29-02.html) · Propagation view / P2**

Walk producer-consumer and control edges from a selected change to the final verified result. Label observed dependencies and gaps. Highlight a possible influence only where a path exists. Use a controlled follow-up run to test the hypothesis. A visual path alone cannot prove the cause.

**[R29-03](../pages/R29-03.html) · Resource view / P2**

Group new work by run, Loop, Agent, tool and attempt. Display elapsed time, waiting, retries, active device time, usage coverage and any authoritative charges. Separate inherited work. Do not sum nested inclusive times. Show wall duration alongside total work. Mark the critical path unavailable if timing or causal links are incomplete.

**[R29-04](../pages/R29-04.html) · Example**

Two parallel 10-second jobs may use 20 device-seconds and finish in 10 wall seconds. A parent span is an envelope. Counting its duration as another job would double-count. A failed retry remains visible even when the later attempt succeeds.

**[R29-05](../pages/R29-05.html) · Decision support**

Sort by a selected comparable metric, never an opaque combined score. Show verified improvement per measured device-hour only with a valid positive denominator and a common baseline. Present ties and missing values. Keep currency, tokens, time and model quality separate.

## Regression automation and governance

**[R30-01](../pages/R30-01.html) · Offline checks first**

Run fixed fixtures on proposed edits to a workflow, mapping, Skill, model adapter or runtime. Protect the baseline and keep expected values independent of the implementation. Compare semantic invariants and authorized effects. Permit variation in free-form text unless exact text is part of the contract.

**[R30-02](../pages/R30-02.html) · Live evaluation lane**

Use separately authorized, bounded trials. Match hardware and software versions. Warm up consistently and record samples. Predeclare tolerances, minimum valid repetitions and a noise policy. Report insufficient evidence when execution fails or the environment drifts. Do not convert a missing GPU into a pass.

**[R30-03](../pages/R30-03.html) · Failure triage**

Link a failed check to the first relevant event, its expected and observed values, affected output and reproduction recipe. Preserve the baseline case. A reviewer may fork for diagnosis, propose a fix and rerun. Distinguish a changed product decision from measurement noise or unavailable infrastructure.

**[R30-04](../pages/R30-04.html) · Promotion policy**

Make deterministic correctness and isolation failures blocking. Keep stochastic performance checks advisory until calibrated on repeat trials. Record false alarms and escaped regressions. Require explicit approval to tighten a threshold, suppress a case or update a baseline. Expire temporary suppressions.

**[R30-05](../pages/R30-05.html) · Operational boundary**

Create a local verification command. For an enabled CI provider use its authorized identity and grants. Export machine-readable verdicts and an authorized summary. No test should publish a real PR or reuse live secrets from history. Disable external effects by default. Retention and access revocation apply to derived comparisons and saved fixtures.

## Debugging commitments and separate research options

**[R31-01](../pages/R31-01.html) · Reviewer Agent / Read only**

Give an authorized reviewer a redacted failed trace and evidence references. Request a hypothesis, contrary evidence, confidence and a minimal experiment. Cite specific event IDs. Abstain when evidence is missing. Never edit a Skill, change permissions or deploy a suggestion automatically. Validate on a separate held-out case.

**[R31-02](../pages/R31-02.html) · Required watches and breakpoints**

Preview typed rules on authorized history. Support live pauses before dispatch and after commit, condition filters, expiry, cancellation and authorized resume. Release idle workers. Approval remains an independent business gate.

**[R31-03](../pages/R31-03.html) · Fine-grained reuse**

First estimate potential savings offline. Reuse would require a valid fingerprint of inputs, code, control context, environment and external observations. Unknown dependencies, nondeterministic behavior and writes disqualify reuse by default. Require a separately reviewed execution contract before enabling it.

**[R31-04](../pages/R31-04.html) · Required stepping**

Historical navigation moves only the read cursor. Live Step Into, Over and Out drive a held continuation according to the Workbench contract. Preserve earlier stops, waits and retry deadlines. A graph edit requires a new revision and a fresh run. Only compatible input or Skill overrides can use a safe outer fork.

**[R31-05](../pages/R31-05.html) · Research exit criteria**

Evaluate reviewer precision and time saved against human triage. For fine-grained reuse, measure avoided work and compare results with fresh execution on representative graphs. Any invalid reuse or extra external effect stops the pilot. Preserve full suffix execution as the reference path.

## Release review and accountability

**[R32-01](../pages/R32-01.html) · Author demonstration**

A developer changes only the repeat edge, inspects the exported graph, reopens both revisions and explains why the results differ. Demonstrate Data, Computation and Control on a nested failure. Verify no protected data appears through labels, comparisons or search.

**[R32-02](../pages/R32-02.html) · Debugger demonstration**

Use a seven-round fixture. Fork before 6 with identical inputs and observe fresh calls for 6 and 7. Fork again with a changed sample and exit at 6. Then branch after 6 with a tighter goal and verify budget exhaustion. Inspect the origin of every carried value.

**[R32-03](../pages/R32-03.html) · Platform portability**

Repeat with a reporting adapter and a completely opaque adapter. Verify the same control result and different usage availability. With a mixed stream preserve the reported subtotal, visible-text estimate and unknown count. Never require a platform billing API to enable replay.

**[R32-04](../pages/R32-04.html) · Experiment demonstration**

Save the regression, detect an intentionally bad change and compare two fresh variants. Show the first different input and effective route. Surface missing data and review the proposed metric before enabling a CI gate. Confirm that the experiment made no production writes.

**[R32-05](../pages/R32-05.html) · Evidence to ship**

Attach target repository revision, commands, case verdicts, logs, call ledger, effect counters and unsupported integrations. The bundle checker verifies documents and fixtures only. A prototype demonstration cannot certify product readiness. Report progress per release slice and keep deferred research outside the release gate.

