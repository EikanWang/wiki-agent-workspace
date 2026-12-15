# One scheduler for design, execution and inspection

**MVP implementation contract.** Use the application service and worker for both hand-built workflows. The UI sends a frozen root and immutable named inputs. Debug launches the same plan with an additional rule revision. Neither the worker nor the debugger selects behavior by project title, workflow name, business domain or fixture ID.

The local rehearsal uses a separate teaching format. Translate the behavior into typed schema 4 nodes and registered handlers when building the application. A rehearsal trace cannot be resumed by the application.

## 1. Scope and owner

| Concern | MVP obligation | Exact specification |
|---|---|---|
| Graph | One reachable End. Use a flat acyclic body or one local top-level Loop followed by End. Nest via a pinned Workflow Agent. Validate the entire reachable closure before launch. | [Native B and D](../reference/baseline/V13/contracts/Native.md), [Composition I–J](../reference/baseline/V13/contracts/Composition.md) |
| Storage | Use one local SQLite store, one scheduler and a worker that can drive a child after yielding its parent. Retain the original probe. Add the named migrations in order. | [Greenfield §§3–6](../reference/baseline/V13/Greenfield.md) |
| Identity and state | Persist scoped IDs, transition facts, immutable versions, current head, work and receipts. Use the transition sets below. | [Execution §§3–5](../reference/baseline/V13/contracts/Execution.md) |
| Debugger | Use one selection across all panels and a separate server-owned continuation for live commands. | [Workbench §§2–4](../reference/baseline/V13/contracts/Workbench.md), [Inspection](../reference/baseline/V13/modules/08-Inspection.md) |

The first deployment may process ready work serially. Waiting for approval, a child, a timer or a debugger must release the worker. Simultaneous execution on separate CPUs, external writes, distributed leases and cross-run suffix reuse are unnecessary for the two local proofs. Reject an unavailable capability before dispatch. MS1 requires [attempt-level usage](Usage.md) and [safe historical execution forks](Historical_Fork.md). Keep advanced patch execution, additional generations, external reconciliation and earlier loaders for MS2. Parallel control arms and a historical execution fork have different semantics.

### History and metering

Design 004 with metering records and scoped reservations, 005 with restart boundaries and 006 with immutable branch origins. Q01 adds 008 for retrospective evaluation. Preserve any applied migration. For a previously initialized development database use an explicit tested forward upgrade or an authorized fresh test store. Never change an applied script or drop a user's database. In a fork, inherited Rounds are references to fixed history. Local dispatch records begin at the first fresh activation. Display logical Round numbers from the original lineage. Keep branch identity distinct from child invocation identity.

## 2. Freeze the exact program

1. Save with an expected draft generation. Resolve each dependency by project, immutable revision and digest. Check registry and handler identity, public outcomes, projections, types, units, permissions, resource limits and satisfiable control/data paths. Apply [Conversion §5](../reference/baseline/V13/contracts/Conversion.md) on each proposed binding and again at admission. Follow aliases to the underlying workflow. Check every branch, including disabled draft branches, with an active stack keyed by canonical project and workflow ID across revisions. Exclude provenance links. Cache immutable bytes only. Recompute path grants and depth even on a shared subtree. Count root as one and reject depth nine on the test host. Check the actual ancestry before dispatch. A rejection preserves the previous binding and identifies the permitted portion of the offending path.
2. Keep a source map from every compiled step, including private Loop wrappers, to its visible owner revision, ordered site path, node ID and ports. A child can see only its mapped input versions. A leaf gets a fresh role context, its pinned Skill and the intersection of allowed grants. The wrapper gains no model session. Keep prompts, memory, credentials, file mounts, scratch data and tool handles private to the authorized scope. Treat an upstream payload as data. It cannot install a Skill or grant a tool. Recheck grants at each dispatch and Tool call. Reject missing required pins or grants and omit inaccessible optional capabilities. See [Component Editors](Component_Editors.md). The owner of a converted binding can translate the public outcome label once without scheduling a second destination.
3. Freeze required input versions before launch. Distinguish omitted optional fields, present nulls, defaults, restricted values and pending producers. An access denial cannot supply a default. Save classification, content digest and artifact provenance. Launch binds the immutable versions by public port name and rechecks access. Only a new launch can use an edited draft or changed debug plan.
4. Keep global budget and deadline at the root. A child may tighten either. Positive Loop bounds, operation timeouts, retry limits and any resource reservations remain in force across a restart. Reject over-budget dispatch. Charge a logical reservation once, retain physical usage by attempt and report unknown usage explicitly. Under the [composition fixture](../reference/baseline/V13/contracts/Composition.md) the root covers 100 executable activations, including control, leaf, call and End activations across all descendants. Loop containers and data records add none. The [combined Run Time labs](Natural_Language.md) allow up to 512 with the same counting rule. At root exhaustion block further activation, retain verified state and fence descendants under T15 with `root_budget_exhausted`. Local Loop exhaustion follows the exit rule in §4.

## 3. Durable identities and transitions

Scope keys by project and run. One root invocation exists per run. A caller operation owns at most one child invocation. Entering a Loop creates an instance with a unique entry token. Each instance owns sequential Rounds and at most one open Round. Ordinary entry starts at one. A restored [historical fork](Historical_Fork.md) starts its fresh suffix at the checkpoint’s logical number N. Earlier Rounds resolve through the origin record. The nearest active enclosing Round is the parent of the child Loop instance, even through a flat invocation. Flat operations outside local Loops have a null local Round. Recover enclosing scope through caller ancestry.

Bind one logical operation per invocation and activation token, including Round, ordered fork ancestry, node and occurrence. Dispatch attempts have their own ordinals within that operation. A retry keeps its original inputs. A business repeat creates fresh activations. A workflow reuse creates a new invocation. Distinct operations publishing the same payload still produce distinct versions.

| Entity | Valid progress and terminal behavior |
|---|---|
| Run | Start running. Wait only when all live paths are blocked on recognized work. Wake on a valid continuation. End yields completed or partial. Stop enters stopping, fences the generation, drains outstanding work, then yields cancelled, failed or blocked. Terminal states never reopen. |
| Invocation | Active, then sealed, then consumed once. Cancellation or an invalid return may fence an unconsumed invocation. A child cannot advance its caller. |
| Loop and Round | An active instance repeats or exits. A Round goes from open to closed on transfer or interrupted on stop. Fence the instance on fatal stop. Keep prior closures immutable. |
| Operation | Bind once. Run a leaf, wait for a child or event, or complete locally. A transient failure may enter retry_wait. Commit its complete result once or terminate as failed or cancelled. |
| Gate and Wait | A pause holds a continuation. A business Wait awaits a verified response. A debugger resume has no approval authority. Neither is a terminal run status. |

A run may be completed while its checks failed. Display execution status, business reason, last verified version and check verdict separately. A paused arm can coexist with a running sibling. A required port with no possible source or remaining continuation fails with `unsatisfied_dependency`.

## 4. Write boundary

Enable WAL, foreign keys, synchronous FULL and the specified busy timeout on the local store. Use short serialized write transactions. Perform adapter calls and expensive artifact work outside them. Stage and verify bytes before exposing their digest-backed references.

Authenticate, recheck policy, then resolve an actor-scoped request ID and canonical digest **before** the stale-head check. Return a prior receipt only with current access. Reject conflicting reuse. For fresh requests compare the owning run, expected sequence, generation and applicable work owner, lease epoch, attempt and unexpired deadline. Validate the result and limits. Commit the complete state change, ordered events, receipt and next work together. A failed guard rolls back the sequence as well. Acknowledge after commit.

Use trusted time. A worker result requires time strictly before lease and attempt expiry. If another arm advances the head, first resolve any uncertain commit by its original request ID. On a confirmed conflict, reload the head and revalidate the exact still-live activation, worker, generation, epoch and attempt. Only then submit a fresh publication request using the existing observation, operation and effect key. Never repeat an adapter call merely to retry a write. A newer head cannot legitimize an expired claim.

The IDs below point to [Execution §4.3](../reference/baseline/V13/contracts/Execution.md). Rows group related transitions. Each numbered publication remains atomic. Protocol steps separated by external actions or observable stops have separate commits.

| Transition | Required publication and recovery invariant |
|---|---|
| T01, T02 | Launch or enter with initial work. Only actual Loop entry allocates R1 and every initial slot. Bind a ready control token and all named versions once. Save ready work or a before gate. Data fan-out creates no control token. |
| T03, T04, T05 | Claim one attempt under a new epoch. Transient failure closes that attempt and records absolute retry time or exhaustion. Success commits all outputs, derivations, state updates, check results, chosen route and ready or held work. No partial output set. |
| T06, T07, T08 | Record caller wait with one child and its start. Seal the child's pure End result with delivery work and any local closure. Consume once after checking rights, status, digest and every port. Publish fresh parent versions and its route. Deliver a pending seal after restart without invoking the child again. |
| T09 | Resolve each declared feedback source from the post-update state, keyed by repeat destination. Close Rn, open Rn+1, bind fresh current versions and enqueue or hold body entry together. Explicitly self-carry unchanged slots. Missing feedback aborts this transfer and triggers a separate failure. |
| T10, T11 | A root Loop exit seals its verified End inputs and schedules End. End consumes that seal once. A flat root seals and completes at T11 directly. Child exits use T07. |
| T12 | Disable external write dispatch in the local profile. Later providers must implement prepare, fenced send and verified receipt or reconciliation. An ambiguous write never qualifies for automatic replay. |
| T13 | Register the Wait and deadline. Admit authenticated deliveries separately. Resolve once under the same ordering authority as timeout. Keep the original deadline and subject after restart. |
| T14 | When Fork is enabled, publish all arm tokens together. Deduplicate arrivals by fork activation and arm. Join once in declared order with all required inputs. Persist a held or waiting Join when necessary. No repeat through an open fork. |
| T15 | Advance the generation, fence work including unconsumed deliveries and stop new ordinary claims. Persist and drain any effect reconciliation obligations. Close open descendants before ancestors. Retain committed facts and the last verified value. No ordinary successor survives the stop. |

An explicit exit on the last allowed Round wins. A requested repeat beyond the local cap becomes `budget_exhausted`. Save both routes, publish the last verified state through the complete exit map and create no extra Round. Bind that reason to a partial outcome for the two exercises. A parent must handle a declared partial return explicitly. Every exit must have defined data on every path that reaches it. Use a typed Merge or a projected prior verified value if an arm produced no candidate.

**Apply the same transitions to both workloads.** An authorized leaf prepares observations outside the transaction. The execution service validates their revisions and the current decision at publication. Put a release check at the transfer boundary if its verdict and a seal must be indivisible. A UI pause may inspect before that boundary or hold the committed continuation afterward. It cannot split an atomic publication.

- For [Wiki release](../reference/baseline/V13/contracts/Wiki.md), keep each fresh observation, dependency invalidation, coverage decision, effective exit and seal in one transaction, including a denied repeat. Use T10 for a standalone root or T07 inside the natural-language entry graph. Only the standalone T11 formats the root Loop seal. An empty verified subset yields only unresolved questions. A denied read cannot be represented as an empty successful search.
- For [Performance](../reference/baseline/V13/contracts/Performance.md), preserve the verified baseline on rejection and retain the measured attempt with its scope. A repeat after promotion reads a newly profiled baseline. Keep the experiment allowance separate from the Loop bound. Fixture approvals or merge observations confer no real publication authority.

## 5. Recovery and debug behavior

**Restart.** Validate committed heads, pinned digests, snapshots and continuations. Quarantine inconsistent runs from dispatch and report the missing evidence. Never reconstruct an output by replaying a provider. Return terminal records unchanged. Preserve holds, waits, live claims and absolute retry times. Close an expired pure claim once. Retry only classified transient faults on the same versions under a fresh epoch. Reject late workers. A validation error is permanent. On transient retry exhaustion use `failed / retry_exhausted` unless an explicit workload rule applies. Never turn a transport retry into a new Round. Resolve a lost acknowledgement by the original request and payload.

**Approval.** Register before displaying a human action. Bind the exact request, project, generation, operation, invocation, Round, arm, subject revision, evidence digest, reviewer authority and deadline. Recheck these on resolution. Process timely decisions in durable order. Disqualify a revoked reviewer without blocking a later eligible decision. The first eligible decision wins once. A changed subject requires a new review. Rejection or expiration grants no authority. For an enabled protected action, recheck and consume the grant once with the exact intent’s send claim. A business repeat, fork or new run requires fresh authorization.

**Delivery order.** Serialize inbox admissions with timeout. At deadline equality an already committed eligible admission wins. Resolve pending verification before timing out. A committed timeout remains final. Human responses require a registered request. Provider deliveries may arrive earlier. Authenticate and deduplicate by provider, account and delivery ID, reject conflicting reuse, then match by stable resource and event kind. Verify head and target branch after matching so a head change triggers revalidation under the original deadline. Clarification uses the separate single-answer rule in §7.

**Stop and step.** Pin the full ordered site and Loop path, selected ordinals, arm ancestry, stable node ID and phase. See the [selector example](../reference/baseline/V13/reference/selection.json). Before rules see frozen inputs. After rules see committed outputs. Validate scalar type and unit. A once-per-operation breakpoint survives retries without retriggering. Evaluate applicable rules in stable ID order. One gate can hold multiple matching rules. An unknown optional operand cannot trigger a conditional breakpoint. A required failure or an unexempted unknown or skipped check precludes a passing verdict. Only an authored gate changes the business route. Hold the successor on a requested after pause. At End report the verdict without inventing work.

Consume each pause token once under current authority, strictly before expiry. Persist the step target, operation, invocation, arm and generation. Into stops before child dispatch or at a leaf’s committed result. Over waits through the caller’s return. Out holds the parent successor after consumption. Disable Out at root. Into a Fork holds all newly enabled arms for selection. Over a Fork waits through its matching Join. A held arrival cannot satisfy that Join. An intervening rule interrupts and clears the step. A simultaneous hit shares one gate. A Wait or backoff suspends the step. Gate expiry at equality or later cancels the run under T15. A historical selection cannot dispatch. An after pause on T09 already sees the next Round with its entry held.

**Inspect.** Keep containment, actual input edges, per-output derivations and control causes distinct. Show unknown derivations as gaps. Store the producer, port, version, type, unit, digest and publication position. A child result, parent projection and next Round slot have distinct identities. Pin owner run, event, commit cut and optional focus version through an authorized opaque cursor. Page by commit and ordinal using a fixed high-water mark. Buffer a trailing incomplete commit. Check current visibility on every read and clear stale protected details. A new poll cannot move a pinned selection.

## 6. Required fault tests in the application

| Inject or change | Pass condition |
|---|---|
| Reuse the same child twice in an outer Loop. Break only at site A, outer R2 and inner R1. | One hit at that occurrence. B has a distinct invocation. Select the previous outer Round and inspect its own child without changing the live gate. |
| Reach one workflow first through a short path and then at depth nine. Repeat with a denied sibling grant and an alias to an older ancestor revision. | Reject each invalid binding before launch. Two permitted sibling calls at valid depth execute independently. |
| Let a sibling advance the head during an adapter call. Separately return at lease expiry. | Revalidate the first result without a second provider call. Reject the expired result even after rereading the head. |
| Kill the worker after child seal, then separately after consumption but before acknowledgement. | Restart delivers the first seal once. The second case returns its receipt. Exactly one child and one mapped output set per caller. |
| Interrupt immediately before and after T09. Request one more repeat at the cap. | Either the old Round is open or a complete successor exists. At the cap expose the denied repeat, explicit exit publications and no extra Round. |
| Time out a pure call once, then return the first worker's stale result. Repeat with a wrong unit. | Two attempts, one input snapshot and one accepted result in the transient case. No retry for a wrong unit. |
| Restart during a human Wait. Replay a decision, then change its subject. Race timeout at equality. | One authorized receipt, no stale grant and no second continuation. Reversing durable order reverses the winning event. |
| Fail a required after assertion, continue and complete the authored successful route. Read with page size one. | Completed execution, failed checks. The before view hides the output. No partial commit, future result or duplicate dispatch. |
| Revoke a leaf's grant while paused, then resume. Stop another run while a worker is leased. | No protected read or dispatch after revocation. No late success after stop. Preserve the last verified value where authorized. |

Capture the build digest, pins, run ID, exact operation and cut, expected result, observed result and surviving row counts for every case. These are development gates. The offline examples and [reference tests](../reference/baseline/V13/reference/README.md) provide separate evidence only.

## 7. Run Time message protocol · V15.4

This section gives the wire and transaction rules for [Natural Language](Natural_Language.md). Use the existing local service under `/api/v1`. A session groups messages in the UI. It is never authority to resume a run. Distinguish the execution mode already present on launch (normal or debug) from the Interaction Panel target (Run Time or Design Time).

### First message and output

1. Build a typed `UserRequest` with the ordinary `kind=input` draft path. Resolve allowed references, media, size and context projections. Freeze it at the saved generation. The service owns its authenticated message envelope. Use the resulting immutable value version as the durable message identity. Display a client-only pending entry until launch commits. If launch fails, keep the draft or frozen version available for a deliberate retry. Do not display a fictitious run.
2. Post to `/runs` with the existing `requestId`, frozen root `revisionId`, one frozen version per configured public binding in `inputVersionIds` (`request` is the default port), any declared profile bindings, execution mode and optional approved debug plan. T01 links the message version and interaction scope to the new run, its event and initial work in the same commit. A retried launch with identical IDs returns the same run. A deliberate new submission freezes a new message version and uses a fresh launch key. A lost-response retry reuses the original key and exact frozen version IDs. A message cannot select a different execution target.
3. Project messages and results from the same authorized event stream as History. Store ordered references on typed values, question registrations, inbox receipts, result commits and terminal events. Read with `GET /runs/{id}/events` at an authorized cut. Resolve versioned content under current grants. Never build a second mutable conversation log as the execution source of truth.
4. For an entry graph that calls the Wiki workflow as a child, perform its freshness check, invalidation, release decision and pure End seal at T07 in one publication. This replaces the standalone root's T10/T11 path only for that invocation. T08 projects the authorized return. The flat entry root at T11 may only display what that seal permits. It cannot generate new claims. Recheck visibility on delivery. Failure to consume a child seal must never trigger a second review or promotion.

### Clarification Wait

Register a handler for the existing `wait` kind under a distinct purpose `clarification`. An ordinary T13 operation owns the question. The server returns permitted question data through the run event stream, including wait ID, question ID, revision, subject digest, deadline and field IDs. Use a distinct `POST /runs/{runId}/waits/{waitId}/answers` route. Requests carry these fields.

```json
{
  "requestId": "reply-2",
  "questionId": "q-release",
  "expectedWaitRevision": 1,
  "subjectDigest": "sha256-of-the-authorized-question",
  "answer": {
    "text": "R2, on Windows.",
    "attachmentRefs": []
  }
}
```

The digest above stands for the exact server-provided digest, never an instruction to compute one from the screen. Resolve principal, project, run generation, owning operation, activation path and authorized respondent from the server. A question digest binds those identities, purpose, field list, constraints, input state version and absolute deadline. The reply references new permitted attachments only. Do not trust identity, answers, approvals or mode selectors embedded inside text.

| Boundary | Required behavior |
|---|---|
| T13a | Store the live question, immutable subject and timer before yielding. Show it only after commit. Restart restores its original ID, head, grants and deadline with current authority rechecked. |
| T13b | Authenticate, validate envelope and grants, deduplicate the actor-scoped request, and verify wait purpose, identity and head. Serialize admission with expiry and competing answers. Record the immutable Answer and receipt durably. Reply 202 with receipt ID and wait ID. This acknowledges admission only. |
| T13c | Consume the first eligible admitted reply once. Publish winner, typed answer binding, outcome, event and one continuation atomically. A timeout resolves the timeout outcome once. The scheduler rechecks generation, authority and any stop fence. |
| T09 | Append consumes the accepted Answer version. Its new state and derived origins are durable before repeating. T09 carries exactly that state to one new intake Round. A crash cannot create a duplicate message, repeat, reply charge or downstream invocation. |

**Race rules.** Reuse the original immutable receipt after a lost response under current access. Check the idempotency key and canonical body before testing the old wait head. A changed body under an existing key, a second distinct winning attempt, a resolved question or a mismatched version returns 409 with no action. Reserve a single admissible answer slot at T13b. Serialize different authorized responders against that slot. No new candidate may replace an admitted answer. If authority is lost between admission and resolution, fence the slot and apply T15 with `access_denied` unless a stronger blocked reason applies. Retain the protected receipt. Publish no usable binding and dispatch no business work.

The first eligible durable admission by the deadline wins, including equality if committed first. Drain pending admissions before timeout. A timeout committed first cannot be overturned. A late, duplicate or delayed event cannot attach to a later question. Return 400 for malformed syntax, 422 for wrong purpose or invalid content and 403 or concealed 404 for denied resources. A structurally valid but semantically incomplete answer proceeds to validation and consumes one turn.

**Isolation.** The approval endpoint and provider inbox reject clarification payloads. The answer endpoint rejects approval and provider wait IDs. A debug resume cannot satisfy any of them. Never interpret “yes” in the composer as authorization of an action. A cancellation fences pending work. An access revocation cannot turn missing authority into a request for credentials.

### Persistence and trace coordinates

Reuse the records planned for 003–006. Add the typed contracts and classification at 003, immutable message values and ordered events at 004, wait purpose, deadline, subject revision, inbox identity, correlation indexes and one resolution at 005, then debug source navigation at 006. Use the existing project-scoped records or companion tables in the corresponding unapplied migration. Never rewrite applied SQL. A pre-existing installation that already applied those migrations needs a separately reviewed forward compatibility migration before enablement. The empty-repository plan still follows 001–008 in order.

Use an immutable message reference and a unique run-scoped turn per admitted user contribution. Display clarifying questions at their own event coordinates. Keep operation, attempt, invocation, Loop instance, Round, arm, commit and ordinal. A pending cursor reads only the selected authorized cut. Resume or stop requires the live continuation. No provider response, generated field or transcript rendering is a substitute for a committed event.

### Required fault injections

Crash after T13a, after T13b before its response, after T13c before Append, after Append before T09, and after T07 before T08. Reopen the run and resend the original accepted ID where applicable. Assert one prompt per wait, at most one accepted reply, a single loop transition, one business invocation when ready and no business work on incomplete termination. Add races at the deadline, concurrent replies from two tabs, revocation during the wait and a child waiting while a sibling advances. See [NL acceptance](NL_Acceptance.md).
