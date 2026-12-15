# Build an iterative performance Agent

The user starts with an empty canvas. Build a graph that finds the most promising remaining change, checks the measured result, waits for independent review and verifies the merged code. Each cycle must profile the latest verified baseline. All measurements here are synthetic. No exercise creates or merges an external pull request.

## S4P · Product acceptance from New

This section defines the target for the implementing Agent. The offline rehearsal later in this file exercises a smaller subset today. A passed rehearsal cannot close S4P.

### Set up the authoring surface

1. Start the application against a clean local store. Load authorized registry components and a deterministic test provider. Verify that the new project store contains no examples, saved graph layouts or earlier traces. Preserve earlier trials in their original stores. Choose **New**, schema 4. Record the empty project and exact registry digest. Use the ordinary catalog and inspector. Do not import the completed graph.
2. Enter the initial input `initial` of type `PerfState` in its field editor. Select account `fake-acct`, repository ID `repo-1`, display name `fixture/kernel`, branch `main`, device `fake-gpu-0`, config `cfg-1` and build `test-build-1`, driver `test-driver-1` and runtime `test-runtime-1` from the [performance observations](../fixtures/performance-observations.json). Set the original and current verified baseline to `b0`. Choose target T and guard G, both lower-is-better median latency in integer microseconds with three observations per phase and commit. Set T goal 70, minimum predicted improvement 3%, minimum measured improvement 3%, maximum G regression 2%, four experiment slots and empty history. Use the evidence in the table below through the provider. Start every independent scenario with an isolated synthetic repository at b0. Preserve the original project and earlier proofs. Mint fresh scoped observation, operation and delivery IDs even when the fixture aliases repeat. A restart or duplicate delivery within a run uses the same provider store. Keep sample sets out of scheduler code.
3. Insert **Loop** with entry **Start**, iteration data node `round` and maximum 6. Add a slot `state` initialized from `initial` and bind its current data node as `current`. Insert one **End** after the Loop. Open the body in place. The total experiment budget counts new reservations. It is independent of the Loop bound.
4. Drop the following components. Assign the proposal Agent role `perf.propose` and Skill `perf.propose@1`. Assign the implementation Agent role `perf.implement` and Skill `perf.implement@1`. Give each a separate context, test model profile and declared input projection. Neither can validate a result, record an approval or promote a baseline. Require a different authorized reviewer for approval. Use one named Data node per emitted port and one binding per input.

### Typed components to install in the native registry

These are logical names for native catalog entries. Implement them through the shared typed handler API. Keep schema 2 bindings immutable. The native adapter reports one control completion `done` for a handled business outcome and emits typed routing fields alongside the payload. Preserve the original business outcome in history. Infrastructure exceptions follow the engine failure rules. Each name below denotes a distinct call site. Access to full state is reserved for authorized tasks and waits.

| Component | Named inputs | Named outputs and responsibility |
|---|---|---|
| Start · Task | state = current, round = Loop iteration | mode = PerfMode, either profile or validate. A confirmed replacement head awaiting a new gate selects validate. |
| Profile · Task | state = current | state = PerfState, ready = Boolean, evidence = ProfileRef. Check branch drift, verified target and slots in that order, then collect fresh evidence. |
| Propose · Agent | evidence = Profile.evidence | proposals = PlanBatch with coverage, feasible plans, transforms, stable IDs, per-target predictions, time estimates and rationale |
| Select · Task | state = Profile.state, proposals = Propose.proposals | state = PerfState, selected = Boolean, reservation = ReservationRef. Merge retained inventory, filter and atomically reserve the top eligible plan. |
| Implement · Agent | reservation = Select.reservation | candidate = CandidateRef binding the reservation, base, patch and head |
| Attach · Task | state = Select.state, candidate = Implement.candidate | state = PerfState. Check identity, store the pending candidate and set disposition to validate. |
| Check · Task | state = Prepared.state | ready = Boolean. A candidate is attached or a valid active pair requires a replacement gate. |
| Validate · Task | state = Prepared.state | state = PerfState, proceed = Boolean, create = Boolean. Verify candidate, store gate proof and record the outcome. Only a first acceptance requires creation. |
| Link · Task | state = Validate.state | state = PerfState. Persist root-cause PR first, then its optimization PR. Reconcile independent writes. Use the local provider only. |
| Inspect pair · Task | state = Paired.state | review = Boolean. Require approval for a newly accepted head. Reconcile goes straight to the provider check. |
| Review · Wait | state = Paired.state | state = PerfState, proceed = Boolean. A durable local approval permits observation of an external merge. Rejection or timeout closes this exercise without promotion. |
| Observe · Wait | state = Reviewed.state | state = PerfState, merged = Boolean. Require an independently confirmed, authorized merge of the exact previously accepted tuple. |
| Verify · Task | state = Observe.state | state = PerfState. Remeasure the actual merged commit and promote only on success. |
| Resolve · Task | state = RoundResult.state | state = PerfState, route = PerfRoute. Emit one repeat or exact terminal reason. No mutation of the verified baseline. |
| Finish · End | state = Loop.state, reason = Loop.reason | report = PerfReport, status = RunStatus. Include both baselines, per-phase evidence, deltas, exhausted budgets, rejected plans and pair dispositions. |

`PerfState` is an immutable versioned record. It carries verified and initial baseline references, workload and policy pins, inventory keyed by baseline and workload configuration, reservation and active candidate, validation history, active pair and deadline, PR history, approval proof reference, measurements, findings, mode and disposition. Read budget balances from the engine ledger. Agents only receive the narrow references in the table. Resolve the record schemas, attempt identity, sample provenance, plan deduplication and sequencing exactly as specified in [the performance contract](../reference/baseline/V13/contracts/Performance.md). A reference includes its immutable revision and authorized payload projection. Reviewer-private fields must remain private in the trace. Every handled outcome emits all of its declared outputs. ProfileRef and ReservationRef are tagged unions. A non-ready profile or empty selection supplies a typed unavailable reference carrying the exit reason. Only the available variant is legal at the corresponding Agent. Bind each consumer to the matching true case and reject an unavailable reference at dispatch. Incomplete records cannot release work. The editor creates the initial record through a typed form. Engine-owned counters and proof fields are read-only.

### Draw the routes and conditional data connections

Each named switch below is an ordinary **Branch** on the indicated output. Give each a matching **Merge** with the same case keys. The following wiring lists both the next execution destination and the data to select at reconvergence. A direct case to a Merge carries the specified existing value. Inputs from inactive arms never become unconditional requirements. Add a Boolean constant `yes` with value true.

| Branch selector | First route | Second route | Matching Merge and selected fields |
|---|---|---|---|
| Start.mode | profile runs Profile and its switch | validate skips directly to Prepared | Prepared.state selects Profiled.state or current. Both continue to Check. |
| Profile.ready | true runs Propose, Select and its switch | false skips directly to Profiled | Profiled.state selects Chosen.state or Profile.state. Continue to Prepared. |
| Select.selected | true runs Implement then Attach | false skips directly to Chosen | Chosen.state selects Attach.state or Select.state. Continue to Profiled. |
| Check.ready | true runs Validate and its switch | false skips directly to RoundResult | RoundResult.state selects Gated.state or Prepared.state. Continue to Resolve. |
| Validate.proceed | true opens the Validate.create switch | false skips directly to Gated | Gated.state selects Observed.state or Validate.state. Continue to RoundResult. |
| Validate.create | true runs Link | false skips directly to Paired | Paired.state selects Link.state or Validate.state. Continue to Inspect pair. |
| Inspect pair.review | true runs Review | false skips directly to Reviewed | Reviewed.state selects Review.state or Paired.state. Reviewed.proceed selects Review.proceed or yes. |
| Reviewed.proceed | true runs Observe and its switch | false skips directly to Observed | Observed.state selects Verified.state or Reviewed.state. Continue to Gated. |
| Observe.merged | true runs Verify | false skips directly to Verified | Verified.state selects Verify.state or Observe.state. Continue to Observed. |

The pure Task **Check** has input `state = Prepared.state` and output `ready: Boolean`. Return true for a pending attached candidate or a replacement head pinned to an active reservation and pair. Return false for the ordinary stops `target_met` and `experiment_budget_exhausted` from Profile, or `no_candidate` from Select. Preserve the exact disposition through Prepared and RoundResult for Resolve. Reject any other inconsistent state. Never validate an unavailable candidate. A passed Check carries no proof of performance. At each Merge connect its `done` route to the stated continuation. Every Branch publishes its selected case. Start.mode chooses validate only after a replacement head has been confirmed for an active pair. A revalidation Round reaches Validate without profiling or reserving again.

Wire Validate.proceed true for accepted, accepted_existing and reconcile. Set Validate.create true only for accepted. A rejected candidate sets both to false. After a first or replacement acceptance require fresh approval. On reconcile an existing authorization can be consulted, but never inferred. A superseding provider observation while waiting for Review is a distinct reconciliation outcome. It supplies Review.proceed true only to request provider inspection. It conveys no approval. Explicit reviewer denial or timeout requests T15 at the detecting Wait. No normal false output, Merge or Branch follows this stop. Keep the false arm of the Boolean switch typed for any ordinary non-proceeding return. Observe.merged may be true only with both prior approval and successful verification of the ordered provider proof. A changed head emits false with validate mode, preserving the same reservation. A blocked merge records its precise reason via T15 without ordinary outputs. Verify chooses whether to profile again, return target_met, or block for post-merge failure.

After Resolve insert a final **Branch** on Resolve.route. This switch never reconverges inside the body. Its cases are as follows.

- `repeat` requests a repeat at Start. Map the state slot feedback at Start to **Resolve.state**. A measured rejection preserves the baseline, archives the rejection and selects profile mode. A promotion that has not yet met the latency goal selects profile mode. A confirmed changed head selects validate mode with its existing reservation, pair and deadline. Never reuse a stale profile after promotion.
- The ordinary terminal cases are `target_met`, `no_candidate` and `experiment_budget_exhausted`. Wire each to its matching Loop exit. If the runtime denies a repeat at the Loop limit it supplies `budget_exhausted`. Publish **Resolve.state** on all four exits, including the automatic one. Pass state and the host reason to the same Finish End. Declare root returns `completed` for target_met and `partial` for the other three exits. Close active pairs for further advancement on termination.
- **Blocked and failed transfers.** A confirmed `base_changed`, `pr_closed`, `merge_timeout`, `unvalidated_merge`, `post_merge_verification_failed`, `review_rejected` or `review_timeout` is a policy stop. The last two are native local review reasons. Persist the reason, gate evidence and last verified baseline. The detecting gate must prevent further ordinary work and invoke the shared T15 stop protocol. If an adapter supplies a typed disposition for Resolve to classify, Resolve requests T15 before emitting any normal output. Blocked results have no ordinary Branch case, T10 publication, Finish execution or successful child return. Reconcile uncertain writes, fence late deliveries and retain a diagnostic report. Invalid candidate measurements fail with `invalid_measurement`. Missing or invalid post-merge verification blocks promotion. The inspector shows the exact terminal cause.

### Author the gates and observe recovery

Configure Review as a local Wait for `review.decided` scoped to the run, pair, exact accepted head, authorization principal and request ID. Record a decision once. A self-approval, stale head or replay cannot authorize work. Set its deadline to the active pair's deadline. Configure Observe with event `pull_request.state_changed`, correlation keys `providerAccount`, `repositoryId`, `optimizationPrId` and timeout 86,400 seconds from pair creation. Start its durable inbox when the pair is created. Review does not synthesize a merge. Enter the provider's fake merge delivery separately. A changed tuple invalidates approval. Reconcile superseding observations as specified in the performance contract. Confirm the active tuple before applying a late review, route a superseding event to reconciliation and never extend the deadline. An open PR retargeted to a different branch or base blocks with `base_changed`. A merge against an unauthorized tuple blocks with `unvalidated_merge`. A replacement candidate on the unchanged base triggers revalidation. A merge before required approval or before the trusted successful check yields `unvalidated_merge`.

| Round | Baseline T and ranked options | Candidate and merged T, each measured separately | Evidence and exit |
|---|---|---|---|
| 1 | b0 with [99, 100, 101]. Spill predicts 24 µs and 24%. Sync predicts 5 µs and 5%. | h1 then m1, each [75, 76, 77] | rc-1 and opt-1. Check sequence 10, merge 11. Promote 76 and repeat. |
| 2 | m1 with median 76. Fresh sync estimate 7 µs and 9%. | h2 then m2, each [68, 69, 70] | rc-2 and opt-2. Check sequence 20, merge 21. Promote 69 and exit target_met. |

At each profile retain the inventory for the same verified commit, workload set and configuration. Deduplicate by canonical transformation, locations and parameters. A rejected plan remains rejected even under another name. Filter by feasibility, untried status and every predicted threshold. Sort eligible plans by descending recoverable time in a common unit, then ascending stable ID. Atomically reserve one experiment per winning selection operation. No eligible plan in the recorded scope yields `no_candidate`. Reprofile m1 with a new baseline-phase observation and fresh proposals after promotion. The 9% estimate is a prediction independent of the measured ratio.

Use workload G samples [200, 200, 200] and correct results throughout this path. Keep the simulated approval receipt and trusted check sequence bound to the candidate before the merge. The validated medians decrease by 24% and then 7/76 of the previous value. The overall latency reduction is 31%. Compare unrounded values. Apply both thresholds inclusively to correct results at each measurement phase. For positive T and G baseline medians `bT` and `bG`, require `100 × (bT − T) ≥ 3 × bT` and `100 × (G − bG) ≤ 2 × bG`. Use exact arithmetic and compare both candidate and merged measurements with the same pre-promotion baseline. A failing candidate cannot create a pair. With b0 and an otherwise valid first candidate, T = 97 passes exactly at the lower gain bound. T = 98 fails. G = 204 passes exactly and G = 205 fails. A pre-promotion check can stop after validation and cancel remaining work. A failed replacement archives the existing pair as ineligible after reconciliation. A failed merged measurement never advances the verified baseline. A scalar fixture override v means three samples [v, v, v].

1. Freeze and run. At the first Review, restart the worker. Resolve the same pending request once, inject the verified fake merge twice and require one promotion. At Round 2, break before Propose, trace m1 to its separate merged-commit measurement, then continue through a second independent review. Require two linked pairs and two promotions.
2. Start again with candidate median 99 in Round 1. Require no pair for the rejection and no promotion. Even with empty supplementary proposals, the retained sync hypothesis on b0 must be the next reservation. End this isolated check at reservation two and cancel remaining work. A provider row for sync on m1 cannot validate a plan on b0. In another run, change only the goal to 76. Stop after one verified promotion.
3. Run the changed-head variant below. In a separate run supply a failing measurement for m1 after a passing h1, for example G = 205. Require `post_merge_verification_failed` and the verified baseline b0.
4. Set the experiment budget to one in a copy. After promotion to 76 the next profile check reports `experiment_budget_exhausted` without another experiment. Separately set the Loop limit to one. Preserve 76 on `budget_exhausted`. Check that review denial, timeout, or a closed PR cannot cause promotion. Save, reopen and compare the earlier successful run after each edit.

#### Changed-head restart · PERF-01

Use a fresh fixture at b0 with goal **76 µs**. Override the first provider sequence in this isolated trial. A candidate row for h1b is absent from the original data. Supply the following new records through the harness, preserving the environment and workload pins.

1. Accept h1 and create its pair. Complete its Review. While Observe waits, leave opt-1 open on b0, replace h1 with h1b and admit a distinct head-change notification. Withhold the original merge. Invalidate the h1 authorization for the replacement. Commit the repeat and restart before the new validation.
2. In Round 2 require Start → Prepared → Check → Validate through the validate case. Keep the original reservation, pair, deadline and inbox. Retry one transient measurement read once. The failed attempt contributes no samples. For h1b return T = [75, 76, 77], G = [200, 200, 200] and correct output under a fresh candidate measurement ID. Confirm the open tuple. Require `accepted_existing` and a new independent approval.
3. Supply an ordered successful check at sequence 12 for h1b and an authorized merge at 13 into m1 before the original deadline. Bind this trial's m1 to h1b. Verify m1 with fresh merge-phase observations of the same values. Replay both notifications. Require two Rounds, one extra transport attempt, one experiment, one linked pair, one promotion and `target_met` at 76. In a separate run deliver the merge before replacement validation. Reconcile the actual provider state and require `unvalidated_merge` even if a later benchmark passes.

The [legacy graph](../reference/baseline/V13/fixtures/graphs/kernel-performance-optimization.json) retains its own four-Round definition. S4P uses six Rounds, four experiment reservations, explicit conditional data connections and an extra local review. Keep the legacy loader and the new native graph distinct.

### Run Time · turn a performance request into a validated experiment

At S5 run N05 after the typed S4P trials in [Performance](Performance.md). Repeat it independently for human acceptance. Starting from the blank project, construct the optimizer and publish it as a Workflow Agent. In a new empty entry graph in the same project, add a **User Input Node** exposing `request` of type `UserRequest`. Call the **Prepare task** workflow you build using the [bounded clarification path](Natural_Language.md). Inside its own Loop wire a **Task Understanding Agent** to propose a `TaskProposal` with field-level message references, then add deterministic **Validate**, Ask and Append. Keep the original messages and authorized `attachmentRefs` and `contextRefs` intact. The explicit Agent binding is optional outside this trial.

Route both Prepare task returns to a Branch on `ready`. Check that the return and `result: IntakeResult` agree. Only the true arm maps the immutable `TaskSpec` and trusted profile to a frozen `PerfState` and binds the optimizer's `initial` port. Format both `completed` and `partial` optimizer returns using report, status and reason. On false, format only the intake gaps and reason. Merge the selected `UserResponse` and project it at one root End. T15 stops have no ordinary return. Show the selected device, measurement unit, effective thresholds and provenance in the Interaction Panel. The role authorized to answer a clarification gains no approval or merge authority. Keep the proposal validator separate from the optimizer's **Validate** task, which checks candidate measurements.

#### Controlled run on the synthetic device

1. Select the authorized synthetic profile explicitly labeled **Local test · fake-gpu-0**. In **Run Time** send “Optimize the kernel in the local test profile.” The profile supplies the pinned repository, configuration, verified baseline, workload descriptors, guard policy and budgets. Require a user-supplied latency goal for this exercise. The earlier typed example's 70 must never silently fill that field.
2. Ask for the target metric, direction, value and unit. Before reply, require zero profiling calls, reservations and PR pairs. Reply “Target median latency at most 70 microseconds.” Associate T's median latency, inclusive upper bound and 70 µs with this message. Match the metric and unit against the workload descriptor. Only an authorized adapter may supply baseline observations and identity.
3. Run the existing optimizer once. Resolve each separate Review and Observe Wait with the independent synthetic provider and authorized reviewer defined by the S4P gates in [Performance](Performance.md). **User Output** must label the data synthetic, show 100 → 76 → 69 µs, two verified promotions, 31% latency reduction and `target_met`. Select the result to trace the two measurement phases, the goal binding and its originating reply.
4. In a new run change only the goal to 80 µs. Stop at 76 after one verified promotion. Replaying the first run shows 69, incurs no new measurement and emits no approval. A message saying “approve the merge” cannot resolve a Review or Observe Wait.

#### Multi-turn request without a matching measurement profile

Send “Optimize RMSNorm on BMG.” Declare the selected profile optional on the public message boundary. With no selected profile, ask for missing workload details before final profile resolution. Reply “FP16, shape [4096, 8192].” Ask for the target and receive “Target median latency at most 70 microseconds.” Retain RMSNorm, BMG, dtype, ordered dimensions and target with their respective source turns. The lab has no authorized BMG profile. Exit with `partial / profile_unavailable`, explain the missing capability and keep the optimizer undispatched. An explicitly forbidden pin fails access checks instead. Never substitute the synthetic device or report a BMG result. A separate synthetic run requires an explicit choice and accurate labeling. Exercise the [interaction acceptance checks](NL_Acceptance.md) independently of the optimization budget.

## Local rehearsal · build a smaller working graph today

Open [the offline workbench](../reference/index.html) and select **New**. This exercise uses only editable local expressions and synthetic observations. It checks selection, reranking, rejection, feedback and stopping. The **Memory** and **Compute** labels are exercise data. One observation stands in for the whole experiment. This rehearsal has no merge, linked PRs, durable review, real counters or hardware execution. Use the native recipe above for those gates.

### Build by hand

1. Select **Input**, rename its original field to `state` and enter the first object below. Add a field `policy` with the second object. Commit each field by leaving it. Re-select Input and insert **Loop**. Name it **Optimize**. Open the body. Its input names must be `state` and `policy`. The caller supplies their values at runtime.

**state**

```json
{"base":"B0","us":100,"guard":200,"tried":[],"trials":0}
```

**policy**

```json
{"goal":70,"minGain":3,"maxGuard":2,"budget":4}
```

2. Add a **Data** node to the body and name it **Fixture**. Rename its first field to `scores` and add `observations`. Paste each object into its matching field. A Data node supplies values without a control arrow. Scores are estimated recoverable microseconds. Observations are measured fixture outcomes keyed by baseline and plan. A head name identifies a new synthetic baseline.

**scores**

```json
{"B0":{"memory":25,"compute":12},"B1":{"memory":3,"compute":11},"BC":{"memory":18,"compute":4}}
```

**observations**

```json
{"B0":{"memory":{"base":"B0","plan":"memory","head":"B1","us":76,"guard":200,"correct":true},"compute":{"base":"B0","plan":"compute","head":"BC","us":88,"guard":200,"correct":true}},"B1":{"memory":{"base":"B1","plan":"memory","head":"BM","us":74,"guard":200,"correct":true},"compute":{"base":"B1","plan":"compute","head":"B2","us":69,"guard":200,"correct":true}},"BC":{"memory":{"base":"BC","plan":"memory","head":"B3","us":68,"guard":200,"correct":true},"compute":{"base":"BC","plan":"compute","head":"B4","us":90,"guard":200,"correct":true}}}
```

3. Select the body Input and add a **Single Agent** for Profile. Add Rank after Profile, then add a **Branch** named Experiment? after Rank. Bind only `plan` to Rank.plan and set the Branch condition to `plan === "memory" || plan === "compute"`. Use **Insert on yes** to add Measure, then append Validate and Advance as Single Agents. Keep the default Result on that path. Name it **Trial result**.
4. For each Single Agent, enter the comma-separated input names in the Skill panel. Edit **Input bindings** to match the table. Rename the default output, remove any extra outputs and add any missing ones. Copy the expressions below. Each output reads only that row's inputs. In the table, Input refers to the current body Input.

| Name | Skill inputs | Sources in matching order | Outputs |
|---|---|---|---|
| Profile | `state, scores` | Input.state, Fixture.scores | covered, memory, compute |
| Rank | `state, policy, covered, memory, compute` | Input.state, Input.policy, Profile.covered, Profile.memory, Profile.compute | plan |
| Measure | `state, plan, observations` | Input.state, Rank.plan, Fixture.observations | sample |
| Validate | `state, policy, plan, sample` | Input.state, Input.policy, Rank.plan, Measure.sample | verdict |
| Advance | `state, policy, plan, sample, verdict` | Input.state, Input.policy, Rank.plan, Measure.sample, Validate.verdict | state, reason |

**Profile.covered**

```text
contains(scores, state.base)
```

**Profile.memory**

```text
!contains(scores, state.base) || contains(state.tried, "memory") ? 0 : scores[state.base].memory
```

**Profile.compute**

```text
!contains(scores, state.base) || contains(state.tried, "compute") ? 0 : scores[state.base].compute
```

**Rank.plan**

```text
state.us <= 0 || state.guard <= 0 || policy.goal <= 0 || policy.minGain <= 0 || policy.maxGuard < 0 || policy.budget < 0 || policy.budget % 1 !== 0 || state.trials < 0 || state.trials % 1 !== 0 ? "invalid_inputs" : state.us <= policy.goal ? "target_met" : state.trials >= policy.budget ? "experiment_budget_exhausted" : !covered ? "coverage_missing" : 100 * max(memory, compute) < policy.minGain * state.us ? "no_candidate" : memory > compute ? "memory" : "compute"
```

**Measure.sample**

```text
observations[state.base][plan]
```

**Validate.verdict**

```text
sample.base !== state.base || sample.plan !== plan || sample.head === state.base || sample.head === "" || concat("", sample.head) !== sample.head || sample.us <= 0 || sample.guard <= 0 || (sample.correct !== true && sample.correct !== false) ? "invalid_measurement" : !sample.correct ? "incorrect" : 100 * (state.us - sample.us) < policy.minGain * state.us ? "insufficient_gain" : 100 * (sample.guard - state.guard) > policy.maxGuard * state.guard ? "guard_regression" : "accepted"
```

**Advance.state**

```text
verdict === "accepted" ? {base: sample.head, us: sample.us, guard: sample.guard, tried: [], trials: state.trials + 1} : {base: state.base, us: state.us, guard: state.guard, tried: concat(state.tried, [plan]), trials: state.trials + 1}
```

**Advance.reason**

```text
verdict === "invalid_measurement" ? "invalid_measurement" : verdict === "accepted" && sample.us <= policy.goal ? "target_met" : state.trials + 1 >= policy.budget ? "experiment_budget_exhausted" : "repeat"
```

5. Set Trial result's **Return bindings** to exactly `state = Advance.state` and `reason = Advance.reason`. Rename the policy port to reason, or remove unused ports and use **Add port**. Add another **Result** named **No experiment**. Set its two ports to `state = Input.state` and `reason = Rank.plan`. Set the Branch's **no** route to No experiment. Review its **yes** route to Measure. Use **Arrange**.
6. Return to Main. Bind Optimize.state and Optimize.policy to the matching root Input fields. Set the exit expression to `reason !== "repeat"`, the maximum Rounds to 6, **Next state** to `state` and **Next policy** to **Keep initial input**. Remove any automatically added policy carry. Edit the root Result so it exposes only `state = Optimize.state` and `reason = Optimize.reason`. Validate the whole graph and run. Save your draft with **Export**.
7. For comparison, import [the complete rehearsal](../examples/performance.json) in a separate project. The export and hand-built graph can have different IDs. Compare behavior, actual input versions and route choices.

### Inspect, change and rerun

| Edit from the original project | Expected observations |
|---|---|
| None | B0 ranks Memory 25 above Compute 12. Accept 76. B1 ranks Compute 11 above Memory 3. Accept 69. Result B2, guard 200, two trials, target_met. |
| Set a before breakpoint on Rank for local Round 2 | Pause with 76 and scores 3 and 11. Trace the carried state to the preceding result. Set an after assertion `plan === "memory"` for Round 2 in a separate run. Continue after the intentional failure. Expect 69 and failed quality. |
| Set scores.B0.compute to 31 | Compute now wins. Follow 100 to 88 to 68. A changed observation order alone cannot change ranking. |
| Bind Rank.memory to Profile.compute | Both inputs tie at each step. Compute wins, then fails on BC. No remaining visible score meets the threshold. Exit no_candidate at 88. Restore the wire. |
| Set observations.B0.memory.correct to false | Keep B0, mask Memory and take Compute. The next baseline BC permits Memory again. Reach 68 in three trials. A guard of 205 independently causes the first rejection. |
| Set policy.goal to 100, or policy.budget to 0 | Skip Measure. Exit target_met or experiment_budget_exhausted respectively with zero trials. |
| Set policy.budget to 1 | Return 76 with experiment_budget_exhausted. Separately, reducing only the Loop bound to one fails this local runner. Its trace retains 76. The native service publishes the verified partial result. |
| Set policy.goal to 66 | B2 has no supplied profile. Return coverage_missing at 69. This does not prove global optimality. |

**Replace one implementation.** Select Measure, remove `observations` from its input list, retain `state, plan` and change Execution to **Agent handoff**. Enter “Return a sample for this base and plan.” Keep the output named sample. At the first request, choose **Supply output** and enter the object below. Expect target_met after one trial at 67. A mismatched base or plan yields invalid_measurement. Missing required fields can fail expression evaluation. No live model is necessary.

```json
{"sample":{"base":"B0","plan":"memory","head":"Handoff1","us":67,"guard":200,"correct":true}}
```

### Reproduce local checks

Run from the package root. The first command executes the [test suite](../tests/performance.test.cjs). The second prints a trace. The model reconstruction test starts with an empty project, uses ordinary insertion operations, sets bindings and compares the result under new IDs. It does not establish browser usability or native service acceptance.

```sh
node --test tests/performance.test.cjs
node reference/runner.cjs examples/performance.json
```
