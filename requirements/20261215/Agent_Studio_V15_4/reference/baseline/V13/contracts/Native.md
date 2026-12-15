# Typed canvas and control semantics · Schema 3

[Module guide](../START_HERE.md) · [Section map and version rules](Shared.md)

### A. Authoring experience

Provide a stencil palette, a central canvas, a properties inspector and a run inspector. Support placement by drag or keyboard, port-to-port connections, label editing, grouping into a Loop, undo, redo, zoom to selection and fit to graph. The canvas has three synchronized views. **Combined** is the default. **Data** emphasizes producers, consumers and versions. **Control** emphasizes order, conditions, active paths and repeats. Selection and coordinates persist between views. All views edit the same definition.

| Stencil | Author configuration | What appears on the canvas |
|---|---|---|
| Data | Name, type, origin, visibility, optional display format | A distinct value node. A selected value highlights its producer and every consumer. |
| Agent / Task / Wait | Registered handler, named inputs and outputs, allowed outcomes. An Agent also pins a role and Skill. | A processing step. Each output port creates its own data node, including a typed outcome record when the step has no payload. |
| Decision | Typed operands and a comparison, including a configurable threshold | A diamond that writes one Boolean. It emits one control completion. Its Boolean can feed multiple consumers. |
| Branch | One Boolean or enum input and labeled cases | An exclusive switch. It writes the selected case as a data node and activates exactly one outgoing control path. |
| Merge | Matching Branch, case-to-input mapping and common output types | The selected path's data becomes available downstream. Inactive paths create no wait. |
| Fork / Join | Named arms and their matching Join | Fork enables every arm. Join waits for all enabled arms. Each produces a typed record of the arm names. |
| Loop | Body entry, initial values, feedback, repeat destination, exits and positive iteration limit | An expandable container with current-value nodes inside and named result nodes outside. |
| End | Named public result fields and result policy | A terminal step with inspectable result data nodes. |

**How wiring works**

1. Drop a processing node. Instantiate one data node for each registered output, attach it to its producer port and offer a short default label. Keep the output's stable identifier independent of the label and position. A direct drag between compatible output and input ports inserts or reuses the corresponding data node. Dragging again from the same output reuses its value.
2. Connect any number of data nodes to distinct named input ports. One input port has one binding. For a list input, use a typed list constructor with a declared order. For alternative writers, use Merge. Multiple consumers of one datum share its immutable version.
3. Draw solid labeled control arrows between executable nodes. Draw dashed data connectors from output port to data node and from data node to input port. Give repeat routes a return arrow and show the feedback mapping at the Loop boundary. Include text or shape cues for all distinctions. Data nodes have no control ports.
4. Selecting a data node shows type, producer path, port, version, iteration, permitted preview, consumers and lineage. Selecting an executable node shows the control predecessor, missing input names, bound versions, outputs and chosen outcome. For a Decision show actual operands and result. For a Branch show the selected case and the skipped cases.
5. Support a compact view with folded data nodes. Preserve all links, types, ownership and identities while folded. Show each folded output by name and let the author expand it. Disconnecting a consumer removes only that input link. Before deleting a producer show affected consumers, feedback and result bindings. Keep incomplete drafts editable, mark their diagnostics and block execution until valid.
6. During replay, select a run and an iteration. Dim inactive paths, distinguish pending inputs from skipped inputs and show the exact values used by that iteration. Never substitute a newer value for a historical one. The data inspector applies the viewing principal's current access policy.

### B. Execution model

**The scheduling rule.** For a particular activation, run a node once when its control requirement is satisfied and every required named input resolves to an authorized, type-compatible value for that activation. Bound optional inputs must resolve to a value or proven absence. A value can exist for an inactive branch. Its presence alone never schedules a consumer. Conversely, an early control arrival waits for the missing inputs.

| Control received | Input resolution complete | State |
|---|---|---|
| No | Either | Dormant, or skipped if its enclosing case was excluded |
| Yes | No | Waiting for named inputs, with producer information |
| Yes | Yes | Eligible for one T02 binding, subject to the operation and gate state |
| Already committed | Either | Return the committed operation on replay |

- At T02 consume the activation token once and bind an immutable input snapshot. Evaluate the before-execution breakpoint against that snapshot before dispatch. Persist the run, pinned revision, full invocation and Round ancestry, fork and arm ancestry, node path and operation ID. T03 allocates an attempt only for an actual dispatch. Retries reuse the logical operation and bound versions. Reject stale delivery from another run, iteration, arm or superseded attempt. Record the actual version IDs and provenance for each output.
- A logical data node has a single producer port or boundary source. Its runtime value carries a type, scope, version, provenance and either a payload or an authorized artifact reference. A definition contains bindings. Keep run values and private model messages in separate authorized execution scopes. Store only opaque credential references. The authorized adapter resolves secrets at use. A view of a value never grants access to its underlying artifact.
- Validate the entire output set against the chosen outcome. Commit output versions, applicable state updates, operation completion, chosen control routes and durable work records together. A partially written or failed result releases no downstream activation. Reconcile external effects under §3.1. Retry and duplicate events cannot schedule another activation.
- Validate typed paths and role projections before dispatch. Missing, explicit null, false, zero and empty lists are distinct. Only an optional input may be unbound. A declared default applies only to proven absence, such as an omitted binding or an excluded producer. A bound optional input waits while its producer can still supply it. Check these dependencies for cycles too. Denied access or a failed producer never selects a default. Null requires a nullable type. Branch, comparison and Loop budget fields require non-null values. Reject implicit string-to-number, Boolean-to-number or unit conversions.
- Reject a required input if there is a reachable path on which it cannot arrive. Check control, data dependencies and loop boundaries together, including a consumer that must finish before its own producer can run. Before reporting a stall, recheck the committed run state. A live debug hold, wait, lease, pending return, recovery or timer can still allow progress. Only when no legal continuation can resolve a stranded activation, fail with `unsatisfied_dependency`. Report the authorized blocked port and expected producer identity. A missing output has no version ID.

**Decision and exclusive Branch.** Use a closed expression builder. The comparison operators are `eq`, `ne`, `lt`, `lte`, `gt` and `gte`. Equality requires matching scalar types. Ordering requires matching numeric types and units. Evaluate only selected data bindings. Reject arbitrary scripts and prompt text as conditions. A Decision always completes via `done` and emits `value: Boolean`. Branch reads a Boolean or a declared enum. It emits `selected` and selects the corresponding control label. Cover both Boolean cases or all declared enum keys. Reject duplicate and missing cases. Multiple Decisions can be composed using registered Boolean functions.

**Exclusive Merge.** A reconverging Branch has a matching Merge, identified by the Merge’s `branch` field. Each case reaches one matching arrival. The Merge resolves only the selected case's bindings, including when another case has no value. Output types and names agree across cases. Cases that all terminate at explicit exits or repeats need no Merge. An exclusive Branch never feeds an all-arms Join. A shared value with three consumers is data fan-out and creates zero additional control activations.

**Fork and Join.** Fork opens one activation per arm and publishes the declared arm names in order. Join matches the run, invocation, Round ancestry, enclosing arm path and exact fork activation. Persist one arrival per arm. After all required arrivals and input values are present, Join fires once and emits `completedArms` in declaration order. A worker may execute arms sequentially or concurrently. An arm failure after allowed retries fails the group, fences late completions and prevents successful Join. Resume from committed arms after restart. Sibling arms have distinct output ownership. No arm can consume a sibling’s in-flight output. After Join, resolve arm data only from the accepted arrivals of that activation. Preserve the producing version IDs and enforce the same projections. Place a common effect or repeat after the Join. Reject crossings between open regions and repeats inside an unfinished fork.

**Loop.** On entry create iteration 1, bind the current slots from the initial sources and publish the iteration number. Before a repeat, resolve every feedback source from the just-committed iteration. Check the limit, then atomically create fresh current-slot versions and the next activation. No prior output is implicitly visible. An unchanged slot needs an explicit self-carry. Preserve immutable run inputs, history and engine-owned records. An exit projects its named results and reason outward before releasing the next control node. If a repeat would exceed the limit, take `budget_exhausted` and project the last verified values. An explicit successful exit on the final allowed iteration wins. Repeat and transport retry have separate counters.

### C. Versioning and integration

| Project | Execution representation | Compatibility requirement |
|---|---|---|
| Existing V4 Wiki and performance definitions | Schema 2, workflow revision 4, `reference@4` | Resolve the authoritative node and port mappings with the V4 registry. Display data nodes and existing outcomes as a derived view. Preserve the executable definitions and existing run IDs. |
| Canvas project targeting the V5 host | Schema 3, separately allocated workflow revision, approved registry | Store first-class data definitions, typed bindings, explicit control nodes and Loop boundaries. Compile into the same durable scheduler. |
| Layout-only edit | `layout.json` keyed by workflow ID, revision and full node or data path | Preserve omitted maps, pinned release, bindings and executable revision. |

A schema 2 outcome may be drawn as a derived switch marked **handler outcome**. Keep its real producer visible. A derived switch contributes no extra runtime step, independent decision or grant. Where several V4 handlers update a state field, show distinct producer-port versions and the resolved read at the consumer. Preserve V4's named state patches and approval checks. A producer with no public payload may expose a safe completion record.

**Compatibility with the Skill Editor.** Keep all six original Agent paths, handler IDs, role IDs, Skill revisions, outcomes and successors from the [final editor brief §4.2](../modules/03-Skills.md). Show **Open bound Skill** only on Agent nodes. Resolve by host, workflow, revision and full node path. New data, Decision, Branch, Merge, Fork, Join and Loop nodes receive no Skills. Mapping a private reviewer artifact into a Writer input must fail even if its structural type fits. Apply data visibility checks to previews, replay, exports, copied nodes, branch labels, Decision results and derived values. Use the most restrictive input visibility unless a trusted projection is explicitly authorized. Treat branch selection itself as a possible disclosure.

**Editing legacy projects.** A change expressible in schema 2 follows its original save and adoption rules. Creating a native-only construct requires an explicit **Save as native revision** operation. The host first resolves every original mapping, carry rule, grant and handler contract. Preview changes and require equivalent fixture behavior before adoption. If the destination host or Skill Editor lacks schema 3 support, retain the draft and identify the missing capability. Keep the V4 project available through its original loader. Do not add native fields to a closed schema 2 object.

**One source of truth.** Store control routes in `next`, with the declared `arms` list serving as the sole route table for a Fork. Store data connections in boundary bindings, conditional Merge cases and port maps. Derive visible connectors from these fields. Save coordinates, folding and connector bends only in layout. Never maintain an independent editable edge array that could contradict the maps. Any semantic change gets a new immutable revision. The host owns version allocation, evaluation, publication and rollback.

### D. Native schema 3 contract

Support one top-level Loop followed by End in this first native profile. Its body supports the stencils above and all structured routes. This keeps the two V4 patterns and the native example within a single execution model. Reject unsupported nesting with a location diagnostic. The native controls in this contract apply to schema 3 and its [schema 4 extension](Composition.md). Earlier projects continue under their pinned definitions.

- A project requires `schemaVersion`, `id`, `revision`, `registry`, `entry`, `data` and `nodes`. Definition objects are closed. Native `kind` values are `agent`, `task`, `wait`, `decision`, `branch`, `merge`, `fork`, `join`, `loop` and `end`. Schema 4 adds `workflowAgent`. IDs are stable, unique within a map and case-sensitive. The body and outer data maps use disjoint IDs for simple resolution. A body may read immutable outer inputs and constants. It may export only declared Loop results.
- A data record declares `type` and optionally one `input` name or one `literal`. Otherwise exactly one output, iteration binding or current slot must produce it. The type vocabulary is pinned by the registry. The example uses `LatencyUs` for positive integer microseconds, `DeltaUs` for signed integer differences, `Iteration` for positive integers, `Boolean`, `Case` for branch label strings and `ExitReason` for named exits.
- `in` maps named input ports to data IDs. `out` maps each named public output port to a distinct data ID. A handler's registry defines the required and optional ports, authorized projections, outcomes and the output set for each outcome. Every processing or control node must expose at least one typed output. For handlers with no public payload the host supplies a typed `completion` record. Each conditional output must be available on every path on which a consumer requires it.
- Agent, Task and Wait retain the V4 `handler`, Agent `role` and `skill`, and Wait `config` constraints. Native nodes use `in` and `out` for data bindings. The compiler resolves them to authorized handler port projections. Native maps and schema 2 path maps cannot coexist on a node.
- Ordinary nodes use `next` with exactly one destination per outcome. A destination is one of `{"node":"id"}`, `{"repeat":"id"}` or `{"exit":"reason"}`. Route keys for a Decision are `done`. Its `op` compares ports `left` and `right`. A Branch reads `selector` and uses lowercase `true` and `false` or exact enum labels as keys. Its `selected` output is the chosen key.
- A Merge declares `branch`, `cases`, `out` and `next.done` in addition to `kind`. Its `cases` map associates each originating case with a map from common result port to that arm's data ID. Treat these as conditional input bindings. If a Merge only combines control, use empty maps and a host-generated `completion` output. The incoming activation carries the original case identity.
- A Fork declares `arms`, an ordered array of unique `{id,node}` pairs, `out.openedArms` and `join`. Its arm list is its sole control route table. A Join declares `fork`, `in`, `out.completedArms` and `next.done`. Require matching pairs and exactly one arrival per declared arm. Both arm-list outputs use the registry's `ArmList` type.
- The Loop declares `entry`, `maxIterations`, `iteration`, `slots`, `data`, `nodes`, `publish`, `out` and `next`. A slot names an outer `initial` source, a body `current` ID and `feedback` keyed by each repeat destination. `publish` maps every exit to the body data IDs for each public result port. The host supplies the reserved `reason` port. Every exit, including `budget_exhausted`, must have a complete publication and an outer destination. Unlike a body route, `loop.next[reason]` stores a bare outer node ID such as `"finish"` in both schemas 3 and 4. The keys must match `publish` exactly. For each reason the keys inside its publication equal the keys of `out` except `reason`. The runtime supplies that last value. Do not serialize a body destination object here. The End handler binds its named inputs and emits one or more terminal data nodes. It has no outgoing control path.
- Control nodes have no authority to grant access, approve evidence, validate a candidate, create a PR or promote a commit. Bind effect and release policies to the actual data versions under §§2–6. A Boolean computed from a latency cannot substitute for an authenticated verification.

### E. Runnable contract example for the implementation agent

Import the linked `latency-canvas.json` fixture. Supply the test-only release `canvas-fixture@1` with the two handlers described below. The graph is an executable input for an implementation of the proposed schema. All values are synthetic.

- `fixture.measure` consumes `baseline: LatencyUs` and `round: Iteration`. For the pairs (100, 1) and (76, 2), emit `verified` equal to 76 and 69 respectively. Emit `saved: DeltaUs` equal to baseline minus verified. Return `done`. Any unexpected pair fails the test. This simulates the verified output of the full optimization cycle.
- `fixture.finish` consumes `latency: LatencyUs` and `reason: ExitReason`. Emit `final: LatencyUs` and `status: RunStatus`. Map `target_met` to `completed` and `budget_exhausted` to `partial`. No external side effects.
- Use the run input `{"startUs":100,"goalUs":70}`. One logical data node per output port is visible in Combined mode. Even unused `saved` and `selected` outputs remain inspectable.

**Canonical file** [latency-canvas.json](../fixtures/graphs/latency-canvas.json)

**Expected run.** For each iteration the scheduler commits `measure.done`, `compare.done` and exactly one Branch case. Project the Loop results and then run `finish` once.

| Iteration | current | verified | saved | met | selected | Effective control |
|---|---:|---:|---:|---|---|---|
| 1 | 100 | 76 | 24 | false | `"false"` | Repeat at measure and bind 76 as current |
| 2 | 76 | 69 | 7 | true | `"true"` | Publish 69 and target_met |

The data history contains `verified` versions 76 and 69. The second `current` references the first `verified`. The first comparison reads 76 and 70. The second reads 69 and 70. Final latency is 69 µs. Total saving is 31 µs, or 31% of 100 µs. The per-round reduction in the second pass is 7 µs.

### F. Applying the design to the existing workflows

**Wiki.** Show the Writer's question, approved evidence, prior draft and projected review issues as independent inputs. Show the draft and its claims as typed output data using a read-only authorized projection of the original draft. Let the review gate publish its existing outcome and the permitted finding IDs. A switch on the outcome sends evidence failures to Researcher, writing issues to Writer and an approved result to the release path. A full or partial release still requires the sealed result in §5.3. A fresh research pass cannot read a reviewer’s private rationale through a connector.

**Kernel optimization.** Show the current baseline, profile and workloads as inputs to the analyst. The selector consumes a proposed plan list and the retained inventory. Show the selected plan and slot reservation as separate outputs. For a native alternate design, fork independent correctness and benchmark checks on the same pinned candidate. Require both arms to complete before a deterministic validation gate consumes their results. The candidate must still pass all thresholds and the PR and post-merge rules in §6. Display the activated commit and exact measurement IDs on both the data and control views. Keep the V4 control trace intact for existing imports.

### G. Acceptance and handoff

Run the following tests through the editor and the same durable engine used by the legacy fixtures. Preserve the V4 acceptance suite in §8 and the applicable Skill Editor integration tests. Report compatibility separately for existing schema 2 hosts and native schema 3 hosts.

| ID | Action | Required observation |
|---|---|---|
| CAN-01 | Recreate part E with the stencil palette, export and re-import. | Equivalent typed bindings, outcome routes, slot mapping and result fields. Both outputs of Measure have separately selectable data nodes. |
| CAN-02 | Run the default example and inspect both rounds. | The trace, inputs, outputs and terminal status match part E. No iteration 3. |
| CAN-03 | Set the goal to 76. Then use goal 68 in a fresh run. | Exit in round 1 at equality in the first run. Exit partial at 69 after round 2 in the second. Preserve the denied repeat and the effective exit. |
| CAN-04 | Deliver the two inputs in either order, then duplicate a notification and replay after restart. | No premature work. Exactly one committed call per activation. Both outputs and routing survive together. |
| CAN-05 | Supply all data to a consumer on an inactive branch. Then try a graph requiring a missing input from the other exclusive arm. | The inactive consumer never runs. The invalid graph identifies the unreachable input before dispatch. |
| CAN-06 | Route true and false through different tasks and a matching Merge. | Each run executes one task and one Merge. The Merge reads only that arm's data. |
| CAN-07 | Fork two arms. Restart after the first completes, then deliver its duplicate before the second arrives. | No early Join. One Join after both, with stable arm order. Repeat with a failed arm and verify no success path. |
| CAN-08 | Add one consumer of verified and disconnect another. Fold and expand all values. | Shared identity survives. A layout-only change preserves the executable revision. A required disconnected input blocks execution. |
| CAN-09 | Use a wrong unit, two producers, a dangling data ID, duplicate cases, a missing repeat mapping and a control/data cycle in separate imports. | Each import identifies the offending path and a repair. No run starts. |
| CAN-10 | Replay a delayed first-round value after entering round 2. Crash after feedback commit. | The second Measure sees 76 and round 2 once. No value from an earlier iteration replaces an input. |
| CAN-11 | Connect private reviewer data to Writer, then route a Decision derived from it to a lower-privilege viewer. | Deny both transfers. Keep values, case selection and sensitive lineage out of unauthorized traces and previews. |
| CAN-12 | Import both V4 definitions. Move and fold derived values, then export. | Original schema, pinned registry, six Agent bindings, default-map omission, traces, test results and active run identities are preserved. |
| CAN-13 | Change only the threshold, then change the false route in a native draft. | A run input change preserves the graph revision. A route edit creates a new revision. The original revision remains replayable. |
| CAN-14 | Connect an ordinary Boolean to a privileged promotion action. | Reject the missing grant at validation and dispatch. A true value alone has no effect authority. |

Deliver the stencil UI, serialized projects, validation diagnostics, shared scheduler integration and reproducible tests. Include exact launch and test commands. Demonstrate the combined canvas and iteration replay with synthetic data. Record unverified host features and external integrations separately.

---

## Host integration

Preserve this profile's stored syntax and declared outcomes. Use [Execution](Execution.md) for actual activation, attempt, Round and commit identity, and [Workbench](Workbench.md) for debug controls. A graph that cannot express the required scope must remain an editable draft until an explicit compatible conversion succeeds.

## Validation at the graph boundary

Read JSON without dropping duplicate keys. Validate positive integers as integers, excluding Booleans. Reject unknown keys, unreachable nodes and undeclared outcomes before scheduling. The following additional checks apply to native schemas 3 and 4.

| Scope | Accepted representation |
|---|---|
| Ordinary node | Required `kind`, `in`, `out` and `next`. An `agent` also requires `handler`, `role` and `skill`. A `task` requires `handler` and a `wait` requires `handler` and approved `config`. Retry settings and expanded Agent configuration belong to the immutable binding. |
| Control | A `decision` also requires `op`. A `branch` uses its routes as its case table. Use exactly the special fields in part D for `fork`, `join`, `merge` and `loop`, always with `kind`. A terminal `end` has only `kind`, `handler`, `in` and `out`. For `workflowAgent` use Composition I. |
| Local routes | A normal `node` edge stays in the current scope. The graph of forward control edges, including fork arms, must be acyclic. Only a Loop body may use `repeat` and `exit`. Every repeat targets a declared body node. The keys of each slot's `feedback` equal the set of repeat target IDs. Validate the producer on **every** route to a shared target. |
| Reachability | Start with graph entry. Follow ordinary paths, each arm, all repeat entries and every permitted exit. Require each reachable path to reach its declared completion, repeat or exit. A body cannot have a second End or address a caller node. |
| Iteration limit | On each requested repeat, check whether the next Round is allowed. If denied, use the current committed Round's `budget_exhausted` publication. Every repeat site needs those values even where a normal exit would publish different ones. |
