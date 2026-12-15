# Nested Loop and Round execution | V13.0

A Loop definition describes repetition. Entering it creates a Loop instance. Each actual iteration creates a Round. A Round may own zero or more child Loop instances. Each child starts its own numbering at 1. Only declared values cross boundaries. Store immutable history.

This contract owns runtime identities, lifecycle, transactional publication and recovery for the visual programming environment. [Native](Native.md) B and D and [Composition](Composition.md) I–K govern graph syntax and call scope. [Workbench](Workbench.md) governs live interaction. File names for the executable example are relative to [reference](../reference/README.md).

**Main invariant.** A visible R6 closure requesting an effective repeat must have exactly one matching R7 entry, fresh current-slot versions and durable body work at the same commit. If the process stops before that commit, R6 is still open. If it stops after that commit, a replay returns the existing receipt.

## 1. A debugging question that fixes the model

**Why did outer Round 7 start at 76 µs when the previous assertion failed?**

At outer R6 the baseline was 80 µs. The Engineer call opened a local build Loop. Its first four candidates measured 79, 80, 81 and 79 µs. None met the 3% gain gate. Local R5 measured 76 µs. The first transport attempt to check it timed out. The second used the same input versions and passed the 3% gate with a 5% gain. The separate expectation of reaching 70 µs by that point failed. The trace records both facts.

The child sealed 76 µs and a 4 µs saving. The parent consumed that return once. The parent's decision compared 76 with 70 and repeated. Its explicit feedback mapping bound a **new** baseline version of 76 µs to R7. R7 reached 69 µs. Execution completed and the required assertion still failed. These are independent result fields.

| Human selection | Example identity in run A | Meaning |
|---|---|---|
| Optimization | L0 in invocation root | One activation of optimizer@1/tune |
| Outer R6 | R6 | Local number 6 within L0 |
| Engineer call | call:6 → I6 | A particular call to engineer@1 from R6 |
| Build | L6 in I6 | A new activation of engineer@1/build owned by R6 |
| Inner R5 | R6.5 | Local number 5 within L6 |
| Check | check:R6.5 | One logical node activation with one input snapshot |
| Retry | (check:R6.5, 2) | Second transport attempt |
| Failed expectation | e50.1 at commit 50 | An exact immutable event and a consistent read position |

Identifiers such as R6.5 are **opaque fixture IDs**. Never parse them or construct keys from display labels. Local R1 under L5 and local R1 under L6 are different objects. Two calls in the same outer Round may also both reach local R5. A breadcrumb is useful for display and insufficient as a key.

## 2. Static contract and compatibility

Keep the existing executable graph pinned by immutable revision and dependency digest. Treat layout revision separately. Node names can change. Stable IDs for definitions, call sites, ports, fields, slots and routes drive binding and comparison.

| Definition | Required content |
|---|---|
| WorkflowRevision | Project, workflow ID, revision, entry, node and data definitions, public inputs, End outputs, accepted return outcomes, registry and policy pins |
| LoopDef | Owner revision and lexical ID, body entry, positive limit, iteration data ID, slots, allowed repeat targets, exit-to-publication maps and successor routes |
| SlotDef | Slot ID, type, unit, initial source, current data ID, one explicit feedback source for every repeat target |
| CallSite | Calling node ID, pinned child workflow and revision, named argument and result mappings, declared return routes, delegated access |
| Binding | Stable producer port and data ID, consumer port, field projection, type and unit, mapping revision and ordered fan-in policy |

Example mapping for the fixture, shown as a normalized view of the executable pins.

| Scope | Entry | Repeat | Exit |
|---|---|---|---|
| tune.base | Run input baseline | Engineer.verified | Publish verified baseline on target or limit |
| build.base | Engineer input base | Check.verified, equal to the old base on rejection | Publish verified and saved together |
| build.sample | Produced inside one local Round | No feedback | Private observation, excluded from parent inputs |

Graph schema 3 accepts one top-level Loop in its native profile. Schema 4 supports composition through pinned workflow Agents, each with a local Loop or a straight-line body. Use this path first. A visually nested region can be lowered to a private, pinned child workflow only if its interface, outcomes, grants, effects and budgets are preserved. Keep a source map to the original canvas IDs. Reject unsupported lowering with a location diagnostic. Direct arbitrary inline nesting requires an explicit new host capability. Preserve schema 2–4 loaders and the schema 1 compatibility resolver. Keep breakpoints, events and inspection state outside executable graph JSON.

The runtime relation below supports arbitrary nesting depth within configured policy and resource limits. A child invocation with no Loop creates no artificial Round. Standalone setup and finalization also require no fake R0. Reject recursive calls to an active ancestor. A sibling may reuse the same definition.

## 3. Runtime identities and cardinality

```mermaid
erDiagram
    RUN ||--|{ INVOCATION : contains
    INVOCATION ||--o{ LOOP_INSTANCE : enters
    LOOP_INSTANCE ||--|{ ROUND : iterates
    ROUND o|--o{ LOOP_INSTANCE : encloses
    INVOCATION ||--o{ OPERATION : runs
    ROUND o|--o{ OPERATION : scopes
    OPERATION o|--o| INVOCATION : calls
    OPERATION ||--o{ ATTEMPT : dispatches
    OPERATION ||--o{ VALUE_VERSION : publishes
    VALUE_VERSION ||--o{ INPUT_EDGE : supplies
    OPERATION ||--o{ INPUT_EDGE : consumes
```

All physical keys below are scoped by the owning project and run. The sample uses one database per project. A production API resolves the tenant from the authenticated context. IDs survive retries, failover, paging and reload.

| Record | Identity or unique constraint | What creates one |
|---|---|---|
| Run | run_id | Explicit launch or fork, with pinned plan, mode, origin, budget ledger and result |
| Invocation | inv_id, unique caller_op for non-root, one null caller per run | Root entry or one logical workflow-Agent call |
| LoopInstance | loop_id, unique (inv_id, loop_def, entry_key) | A distinct entry token. Repeating inside the same Loop keeps this ID |
| Round | round_id, unique (loop_id, local_no) | Initial entry or an effective repeat. local_no starts at 1 |
| RoundClose | round_id, at most one | Durable closure with requested transfer, effective transfer, destination, reason and budget |
| Operation | op_id, unique (inv_id, activation_key) | One control activation after input binding. Use one logical operation per activation here |
| Attempt | (op_id, attempt_no) | A physical dispatch. Local pure transitions may have zero attempts |
| ValueVersion | version_id, unique (producer_op, output_port) | A committed named publication. A collection is one typed result |
| InputEdge | (consumer_op, input_port, member) | One resolved source version per ordered input member |
| Derivation | (producer_op, output_port, input_port, member) | Exact declared transformation of an input into an output |
| Event | event_id, unique (commit_seq, ordinal) | One observed transition fact. Several events may share an atomic commit |
| Cause | (before_event, after_event, relation) | A real control, call, retry, return, wait or join predecessor |

**Parentage.** LoopInstance.parent_round is the nearest actively enclosing Round. Resolve it from the local stack or from the caller ancestry if a workflow boundary intervenes. It is null at the top level. Each Round belongs to exactly one Loop instance and shares its invocation. For an operation outside local Loops, round_id is null. Follow its invocation and caller to recover enclosing Rounds. The invocation tree captures calls without Loops. The Round tree captures nesting independent of call depth. Validate both relations on write. An ancestor must already be open and cannot be a descendant of the new entry.

**Parallel work.** branch_ref addresses the complete ordered ancestry of (fork_activation_id, arm_id) pairs. activation_key is a stable token allocated once per firing, including full invocation, Round and branch scope, node ID and occurrence. Key joins by invocation, enclosing Round, fork activation and declared arm. A child waits only on its own dependencies. A matching node, payload or clock timestamp in another arm gives no provenance.

**Costs.** Keep outer Round number, local Round number, business experiment ordinal and transport attempt separate. Charge a logical reservation once. Record actual provider observations against their own attempt IDs. Every child inherits the remaining root budget and deadline and may tighten them. A pause releases idle workers. The scheduler keeps the original resource policy in force.

## 4. State machines, transactions and recovery

**Normative rule.** The host commits a transition and its continuation together. A transition is visible at a single run-local commit sequence. A restart reads durable evidence, classifies outstanding work and executes only a legal next transition. Never rebuild state by rerunning a model, reading live source heads or inferring completion from a loop counter.

### 4.1 Ownership of state

Containment and lifecycle are independent. Do not give a child authority to advance its parent. In a parallel run a paused arm and an executing sibling can coexist. Persist lifecycle facts per owner and derive the UI summary at the selected cut.

| Owner | State source | Sole writer and scope |
|---|---|---|
| Run | rt_head plus lifecycle events | Scheduler for one tenant, project and owner run. Holds generation, sequence, status, reason, last verified public version and independent aggregate check verdict |
| Invocation | Entry, caller's waiting work, result seal, consumed marker and stop facts | Child seals public results. Caller validates and consumes once. The root's End consumes the root seal |
| Loop instance | Entry, open Round and effective close | Loop controller in the owning invocation. The configured limit is immutable |
| Round | Immutable round_instance and optional round_close | One owner per (loop instance, local number). A repeat closes one row and creates the next in one commit |
| Operation | Bound identity, attempt facts, control receipts and terminal event | One logical firing. Persist inputs once. A retry does not bind a new snapshot |
| Attempt | attempt row plus events | One lease epoch. Only a current, authorized worker may supply a result |
| Work item | work_item and its generation | Durable continuation, indexable without replay. It can dispatch a pure operation, gate, seal, return, join, wait, decide or render End |
| Pause and wait | pause_gate or wait_slot, plus inbox and events | Supervisor consumes a one-use pause. A wait resolver arbitrates a verified event against the original absolute deadline |
| Effect | effect_intent and authoritative receipt | Authorized adapter, one immutable intent for each independently observable write |

Use a separate check verdict of `pending`, `passed`, `failed`, `incomplete` or `not_applicable`. Keep the business outcome and last verified state independent. A claim, rejected proposal, observed sample, sealed public result and accepted parent baseline represent different facts. The UI must be able to show `execution=completed`, `reason=target_met` and `checks=failed` together.

#### Run lifecycle

| Current | Trigger and guard | Next and required effect |
|---|---|---|
| Absent | Authorized launch with pinned inputs, plan and budget | running. Create root invocation, ledger and initial work |
| running | No runnable or currently executing work. Every unresolved path has a wait, gate, backoff, child or receipt to await | waiting. Record blockers, earliest wake and original deadlines |
| waiting | A valid wake wins and at least one path can make progress | running. Release only work for the matched continuation |
| running or waiting | Cancel, fatal condition or root stop | stopping. Revoke generation, prevent new claims, close or fence child work and reconcile possible writes |
| running | End consumes the validated immutable root seal | completed or partial according to the pinned outcome table |
| stopping | All active scopes are fenced. Record known external receipts and residual uncertainty | cancelled for a safe cancellation, failed for a definite fault, blocked for unresolved effects or a specific blocked policy |
| Any terminal status | Duplicate, late callback, manual resume or historical replay | No state change. Return the prior receipt if authorized or record an audit-only rejection |

A stop can be completed inside one transaction when no work needs draining. `cancelled` and the transient `stopping` are runtime lifecycle extensions. For closed legacy public enums, expose an explicit compatibility projection. While draining, expose `waiting` with reason `stopping`. Map cancelled to terminal `blocked` with reason `cancelled` if that host accepts the reason, otherwise require a versioned read endpoint. Keep the true lifecycle in trace metadata. A blocked run is terminal under this profile. Operator resolution can create a new authorized recovery run. It cannot rewrite the old run's head.

A run waiting on a parent call may still be running in a child. Derive run status across the entire frontier. A stranded required port with no valid producer, worker, future retry, child, gate, wait, effect resolution or pending continuation fails with `unsatisfied_dependency`. Report the missing port and expected producer in the permitted scope. Do not mark a live child or a due timer as deadlock.

#### Invocation, Loop and Round lifecycle

| Owner / state | Event or guard | Target | Persisted consequence |
|---|---|---|---|
| Invocation absent | Eligible call reaches an authorized child | active | Freeze input mapping, create invocation and parent wait together. Root has no parent |
| Invocation active | Nested work can make no progress yet | active, with projected waiting or paused activity | Preserve caller, stack, root deadline and scope grants. Release the worker |
| Invocation active | Valid completed or declared partial result | sealed | Immutable result kind, reason, typed version manifest, digest and delivery work. Child cannot choose the parent route |
| Invocation sealed | Parent verifies status, ports, delegation and one-use consumption | consumed | Parent public versions, route and next work. For root, render End from the same manifest |
| Invocation active or sealed | Parent cancelled or access or result invalid | fenced | Prevent consumption and success propagation. Retain a sealed but unconsumed manifest for audit |
| Loop absent | First entry for its stable token | active | Create local R1 and all initial slots. No empty instance is visible |
| Loop active | Current Round requests repeat with valid feedback and remaining allowance | active | Same instance, new Round and new slots |
| Loop active | A declared exit wins or repeat is denied by the local limit | exited | Record effective exit, mapped outputs and reason, then route or seal |
| Loop active | Fatal fault or ancestor stop | fenced | Mark any open Round interrupted and suppress successors |
| Round absent | Initial entry or permitted repeat | open | Local ordinal starts at 1. Allocate exactly one immutable round_id |
| Round open | Scoped work finishes and an effective transfer is committed | closed | Save requested and effective routes, remaining iterations and close position |
| Round open | Abort, cancellation or unrecoverable failure | interrupted | Save one closure with reason and last verified reference. Do not emit a normal successor |
| Round closed or interrupted | Late result, resume or restart | Same terminal state | Reject stale work. Never reopen a historical Round |

Within an open Round derive activity from its descendants. Display running if any descendant is executing or eligible, otherwise show paused, waiting for child, waiting for event or retry delay with all applicable blockers. An expired lease first needs recovery classification. A child exit closes its local Round only. An outer Round remains open until the parent's effective transfer. Sequential Loops allow one open Round per instance. Concurrency uses distinct fork arms or independent instances.

#### Operation, attempt and work lifecycle

```mermaid
flowchart TD
    B["Bound inputs"] --> Q{"Before pause?"}
    Q -->|Yes| H["Held work"]
    H -->|Resume once| D["Claim attempt"]
    Q -->|No| D
    D --> A{"Result"}
    A -->|Transient| R["Retry delay"]
    R -->|Due| D
    A -->|Uncertain write| U["Reconcile intent"]
    U -->|Proven| C["Committed"]
    U -->|Unresolved| X["Blocked"]
    A -->|Valid| C
    A -->|Invalid| F["Failed"]
    C --> G{"After pause?"}
    G -->|Yes| P["Hold successor"]
    G -->|No| N["Ready successor"]
    P -->|Resume once| N
```

| Record | Allowed transitions | Guard |
|---|---|---|
| Pure operation | bound → running → committed, failed or cancelled. running → retry_wait → running | Complete typed input set and authorized control activation. Same op_id and inputs through retries. One terminal publication |
| Call or wait | bound → waiting_child or waiting_event → committed, failed or cancelled | Active matching child or wait only. Validate every return. The registered handler maps timeout to a declared outcome |
| Effect operation | bound → prepared → in_flight → confirmed → committed, or in_flight → reconciliation → confirmed or blocked | A proven negative finding permits retry only under the effect rules below |
| Attempt | started → succeeded, retryable_error, failed or cancelled | One completion per attempt. Expiry of a pure claim may yield retryable_error. For ambiguous external work retain an uncertainty record until classified |
| Work | ready → held, leased, waiting or done. held → ready or leased. leased → done or retry_wait. retry_wait → leased when due. waiting → done on resolution | An atomic local transition may complete directly without a physical attempt. A stop fences all nonterminal work |
| Pause | open → resumed, cancelled or expired | Resume may release work in the same commit. A pause after a result holds the successor. Committed operations never become pending again |
| Wait | open → matched, timeout or cancelled | One winner under the common inbox and timeout serialization boundary |
| Parallel group | open → joined or fenced | Persist one arrival per expected arm and join once. An exhausted failing arm fences the group. Committed siblings remain inspectable |

The diagram shows the normal attempt path. Apply these additional edges under the same transactional rules.

- A before-execution gate holds the already bound operation. For an in-process control, child call or Wait, resume may go directly from held to ready and then consume the token in the corresponding local transition. No synthetic dispatch is necessary.
- Under T15 an unstarted bound operation, a retry in backoff or an unsent prepared intent can close as cancelled. Close its work as done with a fenced reason. Report a definite operation fault as failed. Preserve every committed result and deny ordinary continuation. A known external receipt remains a fact even when cancellation suppresses downstream work. T15 can close a confirmed effect as committed for accounting alone, with its ordinary successor fenced.
- If a write may have escaped, move the affected operation to reconciliation and keep it there until classified. A matching receipt permits confirmation. An inconclusive result at the reconciliation limit yields blocked. Reconciliation may return to prepared only after a proven negative and all reissue guards in §4.4 pass. Keep the effect key and request digest, issue a new send claim and record a new attempt. Never reissue while stopping. A proven absent effect under stop may close as cancelled.

Only listed transitions and explicitly atomic combinations are legal. A duplicate identical command returns its receipt without creating a transition. A rejected stale command has no state mutation. Each accepted transition gets one commit position. An administrative reject may be logged separately. Counters for business experiments, local repeats, transport attempts and external effect slots remain separate.

### 4.2 Durable records and concurrency protocol

The physical reference adds eight runtime tables to the 12 trace tables. They form one consistency boundary in the local SQLite example.

| Table | Identity | Critical fields and constraints |
|---|---|---|
| rt_head | run | seq, generation, status, reason, last_verified, check_verdict. Compare-and-swap on the expected owner run, sequence and generation |
| work_item | run + continuation key | kind, round, operation, state, generation, epoch, worker, due, lease expiry and attempt number. Key generated from the logical successor token |
| command_receipt | run + actor + request ID | Canonical request digest, result reference and committed seq. Same key with altered payload conflicts |
| pause_gate | run + opaque token reference | Operation, phase, rule revision, held work, generation, expiry and one resolution. Fixture supports one gate per rule, operation and phase |
| result_seal | run + invocation | Status, manifest of versioned public outputs, digest, sealed and consumed sequences. Only consumption may be filled once |
| effect_intent | run + operation + effect slot | Provider namespace, account, stable intent key, immutable request digest, state and authoritative receipt reference |
| inbox | provider + account + delivery ID | Authenticated event, resource, head, provider kind, trusted commit time, total ingestion order and content digest |
| wait_slot | run + wait operation | Expected provider, account, resource, head, kind, original deadline, winning inbox reference and resolution position |

Production records also carry tenant scope, policy references, command actor, access classification, audit time, budgets, attempt deadlines, reservation IDs and retention leases. Build these records in the application store. The fixtures use a single authorized scope and virtual seconds. Keep the authoritative time outside untrusted request fields. Store token digests and use authenticated principals. The human-readable test tokens are deliberately local.

**Transaction template**

1. Check current authorization and validate the request envelope. Open a short write transaction. Recheck authority or the policy epoch at the protected transition. Look up the actor-scoped request ID. If found, verify the canonical request hash and current disclosure permissions. Return the stored result or reject a conflicting payload. This lookup precedes the stale-sequence check.
2. Lock the authoritative run head or compare and swap on (owner_run, expected_seq, generation). Check scope, work state, identity, worker lease epoch and deadline where applicable. Every writer, including callback, timer and debugger resume, must use this authority.
3. Validate business result, units, version pins and budget. Prepare all writes in one transaction. Append events in ordinal order and publish every next work item, gate or terminal fact. Store the command receipt. If any guard fails, roll back all changes including the sequence increment.
4. Commit before acknowledging the request or making a queued task visible to another process. If the acknowledgement is lost, retry the identical request ID and payload. If an unrelated arm advanced the run, reread, revalidate that this activation is still eligible and submit a fresh command. Keep the logical op ID and any existing effect key.
5. Execute remote communication outside the transaction. In a distributed deployment, publish committed outbox entries at least once and deduplicate each consumer. Never hold a database lock during a model request, profile job, human review or debug pause.

The immutable command body includes action, request ID, authorized principal scope, target, expected version, input references, lease tuple when applicable and typed parameters. The receipt stores the winning committed position and an authorized result reference. Exclude connection metadata and the current wall clock from a production request digest. In the deterministic fixture the explicit virtual time is part of the recorded test command. Replays send that exact same command. A fresh request must obtain current trusted time.

The run sequence establishes ordering. The run generation invalidates an entire family of outstanding work on stop. A work epoch invalidates superseded leases independently. All three checks matter. A late worker cannot acquire authority by reading the new sequence. An attempt is accepted only with its exact work owner, generation, epoch and attempt number, and only while trusted time is strictly before expiry. A committed result with a lost acknowledgement is resolved through the receipt path.

### 4.3 Transaction boundaries

T01–T11 each describe one atomic publication set. T12–T15 describe multi-step protocols. Each explicitly separate step is its own atomic publication set. Adjacent local sets may share a transaction if no external action or required observable pause lies between them. Never split the writes within one set. Output data, selected control and downstream work become visible together. Large artifacts may be staged ahead of time. Commit only durable, digest-verified references and collect unreachable staging objects after a safety interval.

| ID | Trigger | Must commit together | Evidence on restart |
|---|---|---|---|
| T01 | Launch or enter a Loop | Pinned instance and activation, initial versions, entry facts, applicable reservation and initial work. Create an initial Round only on actual Loop entry | Either no activation or exactly one initial entry |
| T02 | Inputs and control ready | Consume activation token, bind input versions, logical op, authorized binding pins and ready work or before gate | Reuse frozen bindings, preserve an open pause |
| T03 | Claim or resume before dispatch | Validate due time and token, resolve gate if present, acquire new epoch, allocate attempt once, reserve work and record lease | Honor live claims, classify expired ones |
| T04 | Transient failure or expired pure claim | Close prior attempt, retire its lease and store retry time or terminal exhaustion | Same op and inputs. No new Round |
| T05 | Result validated | Attempt outcome, all output versions, provenance, patch, rule verdicts, selected route and ready or held continuation | No partial port set. A committed result never reruns to rebuild a missing queue entry |
| T06 | Call a workflow Agent | Parent waiting work, unique child invocation, delegation, input projections, child start and root ledger references | One child per caller op. Release the worker |
| T07 | Child finishes | Effective local exit, local closure, sealed result and pending delivery. Resolve a prior after gate in this commit when applicable | Delivery can resume without invoking the child |
| T08 | Parent consumes return | Consumption marker, complete mapped parent version set, caller commit, chosen parent route, last verified update if eligible and next work | A sealed child can exist while the caller still waits. A duplicate cannot deliver twice |
| T09 | Repeat permitted | Accepted patch, feedback projections, close Rn, enter Rn+1, new slot versions and body activation | Rn is open before, or closed with its complete successor after |
| T10 | Root Loop exit or denied repeat | Post-patch result, actual exit reason, closure, immutable root manifest and pending End | Preserve the verified result and requested route. No phantom Round |
| T11 | Root End | Consume the root seal, persist result reference, independent execution and check verdicts, terminal receipt | Reuse the original seal and observation time |
| T12 | External write | First persist the request and reserved intent. In a separate transaction fence dispatch and mark possibly sent. After external I/O commit the verified receipt, local result and successor or a reconciliation task | Resolve by the same provider key, never infer a rollback from local failure |
| T13 | Wait and delivery | Persist wait with deadline before yield. Independently persist each authenticated inbox delivery. Resolve wait, bind receipt or timeout, select route and publish successor under the same ordering authority | Early events survive. Late events cannot reopen a terminal result |
| T14 | Fork or Join | Fork identity and all arm tokens. On each arrival persist arm reference once. When eligible, final arrival, ordered input map, single Join consumption and successor share a commit. Otherwise persist the pending Join as specified in T14c | Resume unfinished arms only |
| T15 | Cancellation or fatal stop | Fence generation, disable outstanding work, register reconciliation obligations. After draining, close all open scopes from leaves outward and seal terminal reason | Preserve already committed facts, last verified result and unresolved effect references |

**Which transition finishes the graph?** Determine ownership from the invocation. In a child with a Loop, T09 handles a permitted repeat. Otherwise T07 closes its last local Round, records the effective exit including denial by the local cap, applies the registered pure End projection once and seals a delivery. A child without a Loop reaches T07 directly with its End inputs and no Round closure. T08 alone consumes that child seal. If the parent transfer is itself a child exit, the next transfer is that parent’s T07. For a root Loop use T10 to seal its verified inputs to End and T11 to finalize. A flat root reaching End seals its inputs and completes T11 in one publication without a synthetic Round, exit reason or T10 closure. At a debugger hold, preserve the exact pending transition before it fires. Never execute the same End twice.

**Separate commits within the four protocols**

- T12a prepares intent and send work. T12b marks the intent in flight, consumes the one-use send claim and reserves reconciliation work. External I/O occurs outside the database. T12c confirms a matching receipt and local effect result, records a durable pending resolution or enters the blocked path.
- T13a opens the registration and timer. T13b admits verified inbox deliveries independently. A provider event may precede T13a. A human decision requires a registered open request. T13c arbitrates once and publishes the single outcome. An unmatched delivery never consumes a wait.
- T14a opens the group and publishes all arm tokens. T14b records one nonfinal arrival. T14c records the final arrival and performs the eligible Join in the same transition. If additional named data is pending or a before gate holds the Join, persist the final arrival and the unique waiting or held Join continuation. Consume it once when all bindings are ready and any gate has been released. A duplicate last arrival never bypasses that continuation.
- T15a records the stop decision, invalidates current generations and creates reconciliation work. T15b records each required reconciliation. T15c closes the remaining open scopes and seals the final status. An already-complete stop can combine a and c.

**Boundary priority.** Apply an accepted patch before resolving feedback. An explicit successful exit on the final allowed Round wins. Apply the loop limit exclusively to requested repeat. If denied, write both requested=repeat and effective=budget_exhausted and seal the last verified state. For a permitted repeat use only the declared slot sources. If a required source cannot be resolved, abort the proposed repeat and record a separate failure transition. A denied repeat never allocates speculative versions.

**Breakpoint at a transfer.** If a decision commits a repeat itself, T09 creates the next Round and holds its first work item atomically. To inspect before the Round exists, place the pause before the controller transition. The fixture pauses after Check and before its child exit. These are different positions.

### 4.4 Restart, faults and exceptional races

Read committed state at a consistent cut. Snapshot reads do not change the scheduler. A worker must obtain current authority before executing the recommended action. Startup execution order is deterministic for each owned scope.

1. Pin the owner run and plan revision. Verify the head sequence against durable facts and validate required manifest digests. Rebuild only disposable indexes from authoritative facts. A missing required snapshot, contradictory committed evidence or missing continuation is a consistency fault. Stop dispatch for that run and report the gap. Do not synthesize a successor from displayed text.
2. For a terminal run, return its recorded result. For stopping, drain and reconcile. For an active run, classify each work item. Keep held gates, registered waits, backoff times and unexpired leases. Resolve in-flight writes before considering any retry. Preserve root and local balances. A parent waiting for a child owns no execution lease.
3. Deliver available seals once, resume verified incoming events and dispatch due work via the standard claims path. For a missing eligible event, use the original deadline. Expose a blocked dependency if the remaining graph cannot progress. After each conflict reload the relevant head and work. Never auto-launch a new Run as part of recovery.

| Fault | Decision and next action | Forbidden consequence |
|---|---|---|
| Process dies before database commit | Roll back incomplete writes. Reopen the last head and inspect its work | A new input snapshot, skipped Round or partially published result |
| Process dies after commit before acknowledgement | Read the command receipt and return its result. Redeliver a pending continuation once | A second transition, charge or promotion |
| Lease expires during a read-only task | Close the attempt once. Retry from the same immutable input snapshot under a fresh epoch if allowed | Accepting the former worker's late result |
| Non-retryable schema or unit error | Fail with invalid_output or the specific domain code. Preserve diagnostics | Consuming transport retries for a deterministic contract fault |
| Child is sealed and parent is waiting | Verify manifest and rights, then run T08. If consumption exists, consult the stored mapping | Re-execution of a sealed child |
| Child returns partial | Publish the full safe port set and select the declared partial route. Propagate undeclared or invalid returns as faults | Treating partial as completed or filling private outputs |
| Stale input or wrong branch | Reject the proposed transition. Reconcile a provider write separately if it may already exist | Rebinding a stale result to the current Round |
| Unresolved external outcome | Reconcile against the stable effect key and digest. Block with effect_unknown if safety cannot be established | Unconditional resend, inferred success or hiding an ambiguous write behind cancellation |
| Stop and success race | Whichever transition advances the authoritative head first wins. A later cancel fences only still-active descendants. A late external receipt enters audit and reconciliation | Rolling back a completed external action, reopening a terminal run or publishing a stale successor |
| Authority revoked during pause or wait | Deny protected reads and dispatch. Reconcile already exposed effects with a suitably authorized adapter. Fail access_denied when no stronger blocked reason applies | Treating a pause token as permission |
| Join loses an arm | Retry only the eligible failed operation. On exhaustion fence the group, preserve committed siblings and suppress successful Join | Cross-arm data substitution, duplicate join or repeat through an open fork |

**Retry policy.** The retry fixture allows three total attempts for a transient pure call, with delays of 1 and 2 virtual seconds and a 60-second attempt deadline. The root deadline and role limits remain in force. Use absolute times persisted at each transition. Reject new work beyond the budget. Default exhaustion is failed / retry_exhausted. A specific post-merge verification failure maps to blocked / post_merge_verification_failed. Transport retries do not increase business experiment or Round numbers. Any unresolved charge stays reserved until reconciled.

**External effects.** Use distinct keys for root-cause PR creation, optimization PR creation and link updates. Derive a key from the owning run, invocation, op and effect slot under the provider account namespace. Exclude attempt number and worker epoch. Store the immutable request digest first. Mark the intent in flight before I/O. A lost send acknowledgement conveys no evidence about whether the provider acted. A returned dispatch receipt is never a second permission to send. A verified matching external receipt can finalize once. A proven negative result may allow reissue under the same key only if policy, provider guarantees and old-sender fencing permit it. Otherwise block. If the old process might still write, an empty lookup alone is inconclusive. Never promise end-to-end exactly-once delivery from a database transaction alone.

**Wait and timeout.** Authenticate and deduplicate provider deliveries by account and delivery ID. Correlate by stable resource and event kind. Bind an eligible delivery once to the active operation. In the [PR workflow](Performance.md), head and target branch are verified attributes after identity matching. Filtering by the expected head before matching would discard precisely the changes the workflow must check. Same delivery ID with different content is a conflict. Keep the first absolute deadline across revalidation of the same resource. Order inbox admission and timeout resolution under one authoritative serialization boundary. A valid event durably admitted by the deadline wins, including equality when admission committed first. Drain and verify eligible records before timing out or applying a replacement-head result. An unresolved eligible verification remains a pending obligation. A timeout committed first cannot be overturned by a later record carrying the same timestamp. A new event must not inherit an earlier unrelated admission time.

**Human approval Wait.** Register a distinct wait ID before presenting an action. Bind the owning project, run generation, invocation, operation, arm, Round, exact subject and version, content and evidence digests, policy, eligible reviewers, action scope and absolute deadline. Use T13 and [the decision endpoint](../Greenfield.md). A human response must name an open request. A repeated command ID returns its original authorized receipt before any closed-state check. A mismatched subject, obsolete generation, wrong actor or revoked grant cannot release work. The first eligible decision in authoritative inbox order wins once. Recheck current authority and subject before resolution. A disqualified decision cannot block the next valid one. A changed subject invalidates the request and requires a new review before any protected action. Restart preserves the original decision order and deadline.

Apply the inbox deadline rule above. An independent credential or approval grant must also be valid at use. A rejection closes this wait without authority. Expiration closes it without consulting future decisions. Bind an approval to one protected intent, recheck authorization at dispatch, and consume that grant once with the send claim. A lost reply reuses the same intent. A business repeat or a new run requires new authorization. A debugger resume grants no authority. An unspent grant may still cover its exact original intent after a pause if all checks pass. Reissuing an absent send requires fresh authorization where the original approval was consumed. Keep review evidence independent of the routing Boolean.

**Pause and cancellation.** Persist a scope, expected continuation, gate revision, generation, expiry and policy. The reference uses a 300-second virtual pause and cancels on expiry. At equality the gate has expired. A resume uses current identity, policy and budget and consumes the token exactly once. A retry of that same resume returns its receipt. A competing resume or a token from a different scope cannot advance. An after-commit pause cannot erase published output. Stop advances the run generation, fences claims and suppresses further normal publications. Retain unresolved effect keys and classify them before choosing a terminal reason. No historical cursor can resume a worker.

### 4.5 Worked recovery trace and acceptance criteria

The primary recovery fixture starts with the base trace at commit 45. A successful replay of the reference commands must match the original operation, attempt, Round, value, input and event records through commit 53. In this table, time is virtual. The right column states the first permitted recovery action if the process dies immediately after that commit.

| Commit | Durable state | Next legal action |
|---|---|---|
| 45 | Outer R6, child I6, L6 local R5, sample 76, base 80 | Bind the logical Check |
| 46 | Input snapshot and open before gate | Keep the pause. No Check attempt exists |
| 47 | First lease, expires at time 61 | Honor it until expiry. After expiry classify the pure attempt |
| 48 | First attempt timed out, retry due at 62 | Preserve backoff and the original op |
| 49 | Second lease, same inputs, fresh epoch | Accept only the current matching result before time 122 |
| 50 | Both ports committed, business check accepted, required assertion failed, held exit | Keep the pause. Parent public value remains 80 µs from R5 |
| 51 | Local R5 closed, child seal recorded | Deliver the seal to call:6. No new child invocation |
| 52 | Consumption and public 76 / 4 µs committed, parent R6 open | Evaluate the existing parent decision |
| 53 | R6 closed and R7 entered at 76 µs, one queued body | Claim the existing R7 item with a fresh fenced lease |

The reference also exercises a six-Round limit. With a target of 70 µs, commit 53 seals partial with 76 µs and no R7. With a target of 76 µs, the same last allowed Round seals success. Commit 54 consumes that seal once. The separate Check assertion stays pinned to 70 µs in both cases.

**Host release checks.** Run the base trace contract plus the recovery suite. Require evidence of real restart across every publication set, concurrent claims on separate connections, stale generation rejection, once-only cost and effect accounting, pending child recovery, timeout races, partial propagation, cancellation and revoked permissions. A trace-only store cannot resume running jobs. Introduce control tables for new launches, migrate an in-flight run only from a verified durable scheduler checkpoint with complete intent and authority records, and retain unsupported runs as inspectable history.


## 5. Data lineage and causality

Persist **three independent relationships**. Containment answers where a step ran. Version bindings answer what it read or published. Explicit event causes answer why it ran. A total commit order gives a consistent view. It does not imply that adjacent events in separate arms caused each other.

Each value has a typed payload or immutable artifact reference, unit, sensitivity, content digest, producer operation, port and publication commit. Initial inputs, slot bindings and projected returns can use engine-owned synthetic producers. Give each synthetic operation its own ID. It creates no extra model request or business attempt. Resolve a caller's public output through the return adapter. The fixture records both the caller and the return adapter on the consumption event.

| Data path at the R6 boundary | Version | Commit | Semantics |
|---|---|---:|---|
| Measure.sample | sample:R6.5 | 45 | Local observation of 76 µs |
| Check.verified | verified:R6.5 | 50 | Accepted 76 µs based on 80 µs and the sample |
| Child sealed | References the same verified and saved versions | 51 | Caller still waiting |
| Engineer.verified | public:R6 | 52 | Fresh public return version of 76 µs |
| R7.current.base | base:R7 | 53 | Fresh slot version of 76 µs mapped by carry |

InputEdge records actual reads. Derivation tracks which of those reads contributed to an individual output. A rejected sample influences the decision and is retained for audit. The fallback baseline is copied from its prior verified input. Keep those relations distinct. If field-level lineage is unavailable, report partial coverage and show the exact operation reads. Never fabricate a field-level dependency from matching values.

The writer validates visibility, port types, units, membership order, mapping revision and cut. A cross-invocation edge must be a permitted call or public return projection. A cross-Round edge requires a declared initializer, immutable enclosing constant, feedback or publication. Each target slot binds once. An unchanged slot gets an explicit self-carry. A direct read of a previous Round's latest value is invalid. Join fan-in uses declared order. For incompatible units, require a pinned conversion operation or fail validation.

A committed JSON null, false, 0, an empty string and an empty list are distinct. Represent absence, pending, skipped, expired and restricted separately in the authorized read projection. No output row can be fabricated for an incomplete operation. The visibility policy may suppress the existence of a protected record altogether.

## 6. Debug location and navigation

A runtime identity is exact. A reusable breakpoint is a selector over definitions and scope. A comparison uses a third key based on compatible stable paths. Never use one of these three keys as a substitute for another.

```json
{
  "viewRun": "A",
  "ownerRun": "A",
  "eventId": "e50.1",
  "asOfCommit": 50,
  "focusVersion": "verified:R6.5"
}
```

This is a decoded internal example. Expose an opaque, authorization-checked cursor in URLs. A plain Round selection can use (ownerRun, loopInstanceId, localNo, asOfCommit) before any operation exists. Check event ownership, version visibility, ancestry, the chosen branch's prefix cut and current read rights. Resolve the actual event to operation, attempt, invocation, nearest Round and every parent Round. For a pure transition with no operation, use the Round or run reference directly. An exact event determines the highlighted fact. All facts from its commit become visible together. Reject a cursor earlier than its anchor or past a permitted prefix. Never substitute a newer event.

| Position | Visible | Still unavailable |
|---|---|---|
| e46.1 · before | Check input versions, 80 and 76 µs, next attempt 1 | Check outputs |
| e48.0 · retryable error | Attempt 1 timed out | Attempt 2 outcome |
| e49.0 · retry started | Attempt 2, same op and frozen input snapshot | Check outputs |
| e50.1 · assertion | Attempt 2 committed, 76 µs, 5% accepted, required check failed | Parent output and R7 |
| e51.1 · child sealed | Child's public result ready | Consumed parent return |
| e52.1 · return consumed | Parent output now visible | R7 entry |
| e53.3 · next entry | R6 closed and R7 current slot bound | Future R7 measurement |

**Pause semantics.** A before breakpoint runs after durable binding and before dispatch. Its default hit key is (ruleRevision, opId, phase), extended with attemptNo only for explicit per-attempt rules. Store a pause token with the event, continuation, state revision, principal, timeout and cancellation policy. Resume uses compare-and-set, rechecks rights and budget, consumes the token once and bypasses only that exact hit. An after breakpoint pauses downstream dispatch after commit. Keep the next work item held until authorized release. Pre-existing independent arms may continue unless a run-wide barrier was requested. Record any such progress. A breakpoint cannot authorize effects.

**Assertions.** Evaluate typed checks against committed outputs, including scope, operator, expected value, unit, severity, actual version and rule revision. Use pass, fail, unknown and skipped. Missing required evidence is unknown. Skipped required work needs a recorded applicability exemption to pass. A warning alone cannot fail a release. An observational assertion can pause dispatch and affect the check verdict. Only an explicit workflow gate can change a business route. A pause after commit and an unchanged effective decision can coexist.

**Navigation.** Step into opens the exact child invocation. Step over reaches the caller's next boundary after return, subject to active breakpoints and waits. Step out reaches the parent consumption or a terminal failure. Previous and next Round use the same loop_id. Historical step back moves a read cursor only. On the same canvas, pin run, path and cursor across Data, Computation and Control views. Highlight the call and the exact retry separately. Restore the prior selection, scroll and zoom on return. New events cannot move a pinned view. Navigation and comparison recheck current access, including derived counts, timing and labels.

**Fork.** V13.0 supports fresh suffix execution from a safe, sealed outer boundary. Selecting an arbitrary inner event grants read access only within policy. Offer an earlier safe boundary explicitly when a join, waiting child, pending effect or unsealed state prevents restart. Preview pins, budget, cutoff, typed overrides and blockers. Confirm an idempotent launch into a new run. Follow each inherited event under its original owner with that ancestor's own cutoff. Model an imported boundary value as a fresh child-run value with an explicit origin reference to (ownerRun, versionId, cut, digest). Keep cross-run import references in the branch ledger. Never duplicate past effects or silently inherit future records.

## 7. Read API and implementation sequence

Build the scheduler in 07 and registry in 01. Implement the following logical reads through the shared API.

| Read | Indexed input | Required result |
|---|---|---|
| listChildren | run, parentRound, cut, page | Actual Loop instances, invocation and branch references |
| roundAt | run, loopInstance, localNo, cut | Entry and closure visible at the cut, named bindings and effective transfer |
| locate | owner, eventId, view cursor | Ordered ancestry, invocation path, arm, node, operation, attempt, phase and visible value references |
| inspect | operation or version ID, cut, direction, page | Actual ports, reads, derivations, readers, cause references and any gaps |
| compare | Two frozen selections | Align by definition, call-site path, local coordinates, arm and compatible port IDs. Surface ambiguity and first observed differences |

Index local Round lookup directly and walk ancestors in proportion to depth. Page events by commit and ordinal. Key all pages by a fixed authorized snapshot. A depth limit, cycle guard, page size and total work budget must bound traversal. No need to replay earlier rounds to reach Round 9,999.

1. Add the runtime IDs and transition facts. Preserve graph schemas 1–4 as defined in Shared. Replace the demo's single frame counter with a stack of Loop activations per invocation and per fork arm. Preserve the entire ancestry for selections.
2. Commit explicit slot, call, return, operation and version links. Publish a consistent read projection. Keep legacy runs readable with unknown ancestry where identity was lost. Do not infer missing Loop IDs from iteration numbers.
3. Replace the demo lookup by site plus outer round plus last matching node. Index selection by event or exact scope, then choose the operation and attempt. Preserve every occurrence. Bind the existing canvas, inspector and timeline to that one state.
4. Attach debugger rules and durable pauses. Exercise restart, duplicate delivery, concurrent arms, revocation, expired artifacts, typed gates and safe fork launch in the actual host.

## 8. Implementation and verification

Use the [reproduction guide](../reference/README.md), [release checks](../acceptance/Integration.md) and [verification report](../REPORT.md). Integrate the protocol with the host scheduler, policy layer and registry. Keep the deterministic sample driver isolated from production.

## Workflow Agent conversion

The single invoke contract routes through normal leaf execution or T01–T15 child scheduling. The wrapper never multiplies retry counts. An approval is a durable Wait distinct from a breakpoint. Preserve one continuation per consumed return. See [Conversion](Conversion.md) for the conversion command and its invariants.
