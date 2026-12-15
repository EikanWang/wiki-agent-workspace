# Kernel performance optimization · Schema 2

[Module guide](../START_HERE.md) · [Section map and version rules](Shared.md)

## 6. Kernel performance optimization workflow

### 6.1 State and role outputs

Pin the initial baseline and keep a separate current baseline. The baseline record includes repository and commit, device identity, relevant driver/runtime/build settings, workload IDs and parameters, metric and unit, and versioned measurement artifacts. Carry both baselines, attempted hypotheses, PR history, active PR identity, outstanding findings, measurements, candidate identity and validation history. The engine persists remaining budgets. Deduplicate rejected hypotheses using the baseline, workload, and hypothesis identity.

Each workload record supplies a unique ID, class (`target` or `guard`), metric, unit, direction (`lower` or `higher`), aggregation rule and threshold. Targets also specify an absolute goal. For homogeneous inputs the host can expand common metric defaults into each workload before pinning the configuration. Reject missing or inconsistent metric descriptors. For latency, improvement is `100 × (baseline − candidate) / baseline` and regression is `100 × (candidate − baseline) / baseline`. Compare unrounded results with inclusive thresholds. Treat invalid baseline denominators and failed configuration matches as measurement errors.

Each accepted experiment has two linked artifacts with separate responsibilities. An experiment starts with one durable plan reservation on a fixed baseline. Use its reservation ID across head revalidation. A runtime Round counts every actual Loop iteration, including revalidation repeats. A profile that finds the goal already met can therefore have a Round and zero experiments. Label the business ordinal “Experiment” and the Loop ordinal “Round” in the inspector.

| Artifact | Required contents |
|---|---|
| Root Cause PR | Baseline and workload identity, profiler or counter evidence, prioritized bottleneck, causal hypothesis, expected recoverable time or improvement, and the experiment that tests the hypothesis. Record the applicable efficiency projection when available. |
| Optimization PR | Exact candidate head and base, link to the Root Cause PR, diff, correctness results, repeatable candidate and baseline measurements, guard workload results, and one recorded gate decision for that candidate and configuration. |

### 6.2 Round and acceptance rules

1. Measure and profile the current baseline. After each accepted change, rerun profiling and rank candidates by estimated recoverable time and feasibility. Select one primary hypothesis for the round. Evidence from prior rounds remains available with its baseline identity.
2. Preserve matched measurement conditions for candidate and baseline. A deterministic gate uses configured sampling, minimum required improvement, maximum guard workload regression, and expected correctness results. A transient job failure can be retried. A complete but malformed or configuration-mismatched measurement fails with `invalid_measurement`. Post-merge measurement errors use the blocked route in rule 4. A correctness failure, insufficient improvement or guard regression above the limit rejects the candidate, preserves the baseline, and records the hypothesis outcome. Route to the next feasible hypothesis while budget remains.
3. Link the Root Cause PR and Optimization PR and await an authorized Optimization PR merge for the intended repository, target branch, and PR ID. Correlate validation to the candidate head. A changed PR head requires a fresh gate before its merge can advance the workflow. If the adapter confirms a merge of a head without an accepted gate, terminate with `unvalidated_merge` and preserve the last verified baseline. The merge adapter must resolve the actual merged commit. Deduplicate merge deliveries and advancement for the same run and merged commit.
4. Measure and validate the actual merged commit under the pinned configuration. Once that succeeds, promote it atomically to the current baseline. If post-merge verification is missing or fails, block the run for resolution and preserve the last verified baseline. A successful promotion carries the merged commit into the next profiling round. Record each promoted experiment's delta against both the preceding and initial baselines.
5. Exit with a machine-readable reason when the verified target is met, there are no credible candidates at or above the expected benefit threshold, the iteration or experiment budget is exhausted, or an operational blocker prevents safe continuation. Record remaining candidates and the evidence available at exit. A pre-existing verified baseline that already meets the target exits before starting an experiment.

### 6.2.1 Acceptance, promotion and stopping

Use finite positive measurements, the pinned aggregation rule and complete target and guard sets. Require at least one target. For each higher-is-better metric reverse both numerator signs in §6.1 and use ≥ for its goal. Evaluate a guard using its own direction, including when its target uses the other direction. Associate every sample set with a workload ID, measurement configuration, phase and actual measured commit. Reject substitutions across phases or commits even when values coincide. Apply a scalar threshold to every workload in its class. Record unrounded per-workload results. For decimal fixture inputs compare by exact cross multiplication to avoid rounding at a boundary.

| Decision | Inputs and pass condition | Action |
|---|---|---|
| Accept a candidate | Correctness passes, each target improves by at least the configured minimum relative to the current baseline, and each guard regresses by at most its limit | Proceed to PR creation or resume the existing pair |
| Promote a merge | Authorized merge of the validated tuple and a fresh execution of the same acceptance checks on the actual merge commit against the preceding baseline | Promote once and record deltas versus the preceding and initial baselines |
| Finish successfully | Every target on the verified baseline meets its absolute goal | Emit `target_met` before starting another experiment |

The absolute goal applies only to the last row. With a 3% minimum improvement, 100 → 76 µs passes acceptance with a 24% reduction. After promotion 76 µs still exceeds the 70 µs goal, so profile the newly verified baseline again. The reverse case also matters. A candidate moving 71 → 70 µs improves by about 1.41% and fails the configured 3% rule. Changing this policy requires an explicit configuration decision. The reference multi-target policy requires improvement on every target even if some are already at goal.

Use four experiment slots and a 3% minimum predicted improvement in the standard fixture. At `profile`, verify the pinned baseline and check for branch drift, then check the goal, then check remaining slots. With no slots emit `budget_empty`, which maps to `experiment_budget_exhausted`. Otherwise profile the current baseline. Do not reuse a ranking across promotions.

**Propose.** The analyst returns `done` with zero or more plans and a coverage statement. Each plan includes a stable ID, current profile evidence, feasibility and rationale, predicted improvement per target, estimated recoverable time, transformation, code locations and parameters. An empty list requires an explanation. The analyst cannot issue `no_candidate`, reserve a slot or change an existing disposition.

**Select.** Run the following rules in the registered `perf.select_plan` task. The generic engine applies the returned outcome and state changes atomically.

1. Maintain a plan inventory in `hypotheses` scoped to baseline commit, workload set and configuration digest. Identify each plan by that scope and canonical JSON of transformation, normalized code locations and parameters. Exclude labels and explanatory prose. Preserve the first stable ID, record aliases and reject an ID reused for a different plan in the same scope.
2. Merge new proposals into the retained inventory. Omission leaves an existing entry intact. A changed estimate or feasibility needs an explicit replacement referencing evidence from the current profile. Record the previous value, evidence reference and reason. A measured rejection is final for that plan in this scope, including under an alias. After a promotion, keep the old inventory for audit and require fresh proposals against the new profile.
3. Filter for untried, feasible plans meeting every predicted threshold. Rank by descending estimated recoverable time in a common unit and then ascending stable ID. Only this task may emit `no_candidate`, and only when this filtered inventory is empty. Include the disposition of every plan in the result. Report that no eligible plan was found within the recorded search coverage. A finite search cannot certify global optimality.
4. Otherwise emit `selected` with the winning plan and reserve one slot in the same transaction. Key the reservation by run and selection operation. Replaying a selection returns the existing reservation. Retries and head revalidation consume no extra slot. When both budgets bind on a repeat, the iteration limit takes precedence and the summary reports both balances.

**Implement.** The implementation agent returns `candidate` with the reservation ID, plan identity, exact base and a patch reference. Check these bindings before any build. A mismatch fails with `invalid_output`. The validation task records the measured disposition against the reserved plan. Rejection clears the active candidate and any active pair after archiving the attempt. Reprofiling the same baseline retains untried alternatives. Promotion clears active selection state and starts a new inventory scope.

### 6.2.2 PR lifecycle

**Match before checking branch policy.** In the authenticated provider account, match the immutable repository ID and Optimization PR ID to the active pair. Bind the pair to the owning run and operation. The repository display name, target branch, base commit and candidate head can change. Read these attributes from the provider after matching. Never discard an event solely because the PR now targets a different branch. For an open retargeted PR, emit `base_changed`. For an already merged PR on a different branch, emit `unvalidated`. Unrelated PRs leave the wait active.

Persist the Root Cause PR first and reconcile each write independently. The Optimization PR is the merge gate. Bind each acceptance to provider account, repository ID, target branch, base commit, candidate head, measurement configuration digest and workload set. Preserve the validated target separately from observed PR attributes. Link the pair to that decision. Update the linked validation record on successful revalidation. A provider event prompts verification of the current PR state. It cannot authorize promotion on its own.

| Confirmed state of the active PR | Required transition |
|---|---|
| Already merged | Check the exact merged tuple, authorization and ordering proof below. Emit `merged` only on success, otherwise `unvalidated`. |
| Closed and unmerged | Emit `closed`. |
| Open with a changed base or target branch | Emit `base_changed` even if the head changed too. |
| Open with a new head on the same base | Record the replacement head, clear active approval, retain the pair and deadline, emit `head_changed` and repeat at `validate`. |
| Open and unchanged | Keep waiting until a verified update or the original deadline. Unrelated deliveries cannot extend it. |

**Proof of ordering.** Require an immutable acceptance for the exact tuple that was effective before the merge. For example, the trusted adapter can supply an ordered record of a successful required check on that tuple followed by the merge. Fixture events use an increasing provider sequence with `checkPassedSeq < mergeSeq`. Queue arrival time, current head and an approval recorded after the merge are insufficient. If ordering cannot be verified, block as `unvalidated_merge`. Preserve the last verified baseline.

**Separate the pair from each Wait.** Store one absolute deadline and the durable inbox correlation for the active pair. Each entry into `wait_merge` has a distinct operation ID. A `head_changed` resolution consumes that Wait once, records the observed head and requests a business repeat at `validate`. It leaves the pair’s inbox active. Re-entering the Wait after `accepted_existing` or `reconcile` attaches a fresh operation to the original deadline. Keep consumed delivery IDs across entries. An event admitted during revalidation remains eligible for the new Wait. Replaying an old delivery or resolving a previous operation cannot close the new Wait.

**Restart check for PERF-01.** Admit the changed-head notification for `h1b` on `opt-1`. After the first Wait commits `head_changed`, restart before validation. Verify that Round 2 begins at `validate`, retains the original slot and PR pair and checks `h1b`. A passing result while the PR remains open produces `accepted_existing`. Deliver the merge of `h1b` with the required ordering proof. Replay both notifications. Expect one promotion, a verified 76 µs result and no new Wait deadline. In a separate run where the merge predates validation, require `unvalidated_merge`.

**During revalidation.** Keep the original deadline and inbox active. Reconcile the PR before committing a replacement decision. When it already merged, persist the observation and emit `reconcile` to `wait_merge`. Check the pre-merge proof there, even when the new benchmark succeeded. If the PR closed, its base changed or its head changed again, also return to `wait_merge` via `reconcile` with the observation persisted. The wait processes that observation before sleeping. If the deadline has elapsed, emit `reconcile` and let the wait apply the inbox ordering in §3.1 before considering other state changes. A provider-confirmed merge observed directly by an adapter must be recorded in the same durable inbox with its own commit time. While still open on the tested tuple and before the deadline, a passing result emits `accepted_existing`. A rejection archives the pair as ineligible, clears active state and returns to profiling. Before creating another candidate confirm the target base still matches the current baseline. A drifted base at profiling blocks with `base_changed`.

Archive the pair on promotion. On any terminal exit with an open pair, expose its disposition and mark it ineligible for further advancement of this run. Later events are audit-only.

### 7.2 Kernel performance optimization

The baseline profiler uses the current verified baseline. The analyst proposes plans, the selection task checks the retained inventory, and the implementation agent receives the chosen plan. The candidate gate consumes typed validation measurements. The PR handler stores both linked PR references. The wait handler resolves a confirmed PR state change or a timeout. The validation handler emits `accepted` for a passing new candidate, `accepted_existing` for a passing replacement head on an active pair and `reconcile` for a superseding observation or expired deadline during revalidation. The promotion step verifies the merged commit before updating the baseline.

**Canonical file** [kernel-performance-optimization.json](../fixtures/graphs/kernel-performance-optimization.json)

### 8.2 Performance fixture

Use a synthetic device and a fixed workload configuration with one target and one guard workload. Set the target to median latency at or below 70 µs, minimum accepted improvement to 3% versus the current target baseline, and maximum guard regression to 2%. Compare the median of three samples per workload per commit. Set the guard samples to `[200, 200, 200]` throughout the successful fixture and make all correctness checks pass. Use provider account `fake-acct`, stable repository ID `repo-1`, display name `fixture/kernel`, branch `main`, device `fake-gpu-0`, configuration `cfg-1`, target `T` and guard `G`. Keep separate measurement records for candidate and merge even when values coincide.

| Iteration | Current baseline | Fixture profiler signal | Optimization PR | Accepted candidate and verified merge samples | Expected transition |
|---|---|---|---|---|---|
| 1 | `b0`, samples `[99, 100, 101]` µs | Register spill | `opt-1`, merge `m1` | `[75, 76, 77]` µs | Promote `m1`, return to profiling |
| 2 | `m1`, median 76 µs | Synchronization wait | `opt-2`, merge `m2` | `[68, 69, 70]` µs | Promote `m2`, exit with `target_met` |

At `b0` supply feasible plans `spill` (24% predicted, 24 µs recoverable) and `sync` (5%, 5 µs). At `m1` remove `spill` and supply a fresh `sync` estimate (9%, 7 µs). Use root cause IDs `rc-1`, `rc-2`, candidate heads `h1`, `h2` and provider check/merge sequence pairs `(10,11)` and `(20,21)`. All fixture merges use the expected base and authorization unless a test explicitly overrides them. For the rejection variant submit an empty supplemental proposal list on the second pass unless a test explicitly overrides it. The selector must still choose `sync` on `b0`. Stop that assertion at the second reservation.

Assert exactly two linked PR pairs and exactly two baseline promotions. Pause after the first PR pair, restart the executor, and deliver the first merge event twice. Assert that iteration 2 starts once and profiles `m1`. End at 69 µs and report a 31% latency reduction against `b0`. In a separate variant, give the first candidate a median of 99 µs. A fixture override expressed as a single value v means samples [v, v, v]. Assert that the gate rejects it, creates no Optimization PR for it, preserves `b0`, and skips the rejected hypothesis when choosing the next experiment.

### Experiment identity in the restart check

For [PERF-01](../acceptance/Engine.md), use the 76 µs goal override. Correlate the first selection, initial validation and both PRs with one reservation. A confirmed change from `h1` to `h1b` requests a repeat at `validate`. Close Round 1 and open Round 2 atomically. Round 2 keeps that reservation, the open pair, the pinned baseline and the original deadline. It has new validation and Wait operations. Keep prior head-specific measurements in history. Only an acceptance for `h1b` effective before its authorized merge can support promotion. Verify the merged commit separately.

Inject a retry of one transient measurement read in Round 2. Expect one extra transport attempt for that operation, two runtime Rounds, one experiment, one PR pair and one promotion. A failed read supplies no measurement sample. Relaunching a provider job requires the original intent and recovery checks. Verify these counts again after a restart and a duplicate merge notification.
