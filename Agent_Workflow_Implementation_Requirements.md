# Visual Agent Workflow Engine

## Implementation requirements and acceptance specification

**Audience:** The engineering agent implementing the workflow editor and runtime  
**Scope:** One reusable execution engine, a visual workflow editor, and two end-to-end reference workflows

## 1. Goal and deliverables

Build a visual editor where a workflow author can configure agents, validation steps, branches, waits, and multi-round loops. The editor saves a versioned, declarative workflow definition. One runtime interprets that definition for every workflow. Agents supply judgments and work products. The runtime controls permissions, routing, state, retries, and termination.

Implement these two templates using the same Loop container and runtime:

1. **Wiki evidence review.** An independent Source Reviewer checks every submitted source. A Writer drafts from approved evidence. A Final Reviewer checks each substantive claim and can send problems back to research or writing.
2. **Kernel performance optimization.** A performance agent analyzes the current baseline, runs an experiment, and produces evidence for a Root Cause PR and an Optimization PR. The runtime validates the candidate, waits for an authorized merge, and uses the actual merged commit for the next round.

Deliver the editor, durable executor, node registry, adapter interfaces, both importable templates, deterministic fixtures, automated acceptance tests, and a README with exact commands for setup, launch, and verification. Use the repository's existing technology choices where applicable. Pin dependencies and document configuration. The two fixture workflows must run on a fresh checkout without credentials or GPU hardware. Production integrations must be configurable, and the UI must clearly distinguish fixture runs from live runs.

## 2. Workflow editor and definition

### 2.1 Canvas behavior

- Add, connect, configure, and open nodes inside a **Loop** container. A node's inspector shows its handler, named inputs and outputs, and valid outcomes. An Agent node also shows its assigned role and versioned Skill.
- Show forward routes, repeat routes, and exits with outcome labels. In the loop inspector, configure the entry, repeat destinations, state carried into the next iteration, maximum iterations, and exit destinations. A Wait node exposes its event type, correlation fields, and timeout.
- Save, export, import, and run a definition from the canvas. Preserve executable configuration on an export/import round trip. Store layout separately from execution semantics.
- Show run status, active node, iteration, retries, selected routes, waiting event, exit reason, and authorized artifact links. Show which commit or evidence revision each decision used.

### 2.2 Definition contract

The JSON examples in section 7 are canonical imports. Use a closed, validated schema for this format and for the node payloads.

| Item | Required behavior |
|---|---|
| Workflow | Requires `schemaVersion`, `id`, `revision`, `entry`, and a map of `nodes`. Every run pins one immutable revision, including its resolved handler, role, and Skill revisions. |
| Node | `agent` invokes a role-bound adapter. `task` invokes a registered deterministic handler. `wait` waits for a registered event handler. `loop` owns a scoped subgraph. `end` uses a registered result handler to assemble the terminal output for the loop's exit reason. |
| Node registry | Declares input fields, writable typed fields, supported outcomes, and the handler's role or execution identity. A canvas instance can use only registered capabilities and valid mappings. Each handler returns a typed result containing an outcome and allowed state updates or artifact references. |
| Loop | Declares `entry`, `maxIterations`, `carry`, internal `nodes`, and outer `next` destinations. Iteration numbering starts at 1. Seed the first iteration from validated run input. A repeat preserves explicitly carried fields and immutable run inputs. Historical artifacts remain addressable through authorized references. |
| Transition | Internal `next` maps an allowed outcome to exactly one of `{ "node": "<id>" }`, `{ "repeat": "<id>" }`, or `{ "exit": "<reason>" }`. The repeat destination is scoped to the same loop. Top-level loop exits select a top-level node from the loop's `next` map. |
| Validation | Block unknown handlers, invalid input or output mappings, missing outcome routes, unknown targets, unbounded loops, and cycles formed from forward edges. Repeat edges explicitly consume the loop budget. The first implementation supports sequential execution within each loop body. |

## 3. Runtime behavior and recovery

- **Drive transitions in code.** Validate the result against the registry schema, persist the accepted state patch and route together, and schedule the next node. Agents return registered outcomes and data. Agent messages cannot select arbitrary nodes or change the definition, identity, or budget.
- **Run state.** Persist run ID, pinned definition revision, immutable inputs, loop iteration, active node, node attempt, scoped state, artifact versions, and status. Support `running`, `waiting`, `completed`, `partial`, `blocked`, and `failed`. The terminal status and exit reason are separate fields. Preserve a chronological transition and decision log.
- **Bounded repetition.** A repeat increments the loop iteration. If the current iteration equals `maxIterations`, use the loop's `budget_exhausted` exit instead. A transport retry remains within the same iteration, has a separate bounded retry count, and uses the same logical operation ID.
- **Durable waits.** Persist the wait registration before yielding. Correlate each event to the expected resource and logical operation. Persist and deduplicate events, including events received before a matching wait is active. Resume only the waiting node associated with a valid event. A timeout follows its configured route and does not advance the workflow on an assumed outcome.
- **Replay safety.** Checkpoint after each accepted node result. Resume from the last committed transition on restart. Use conditional state updates to prevent concurrent advancement of one run. Assign each logical node execution a stable operation ID. For external writes, use provider idempotency when available or reconcile against a recorded external operation reference before retrying. Persist the resulting artifact or PR identity. Effective advancement and external side effects must occur once per logical operation under the tested retry and restart scenarios.
- **Terminal output.** Return the exit reason, last verified state, and relevant artifacts. For a Wiki partial answer, preserve explicitly unresolved questions. For performance, preserve the last verified baseline and the disposition of attempted hypotheses.

## 4. Role and Skill isolation

- Give every Agent node an explicit role identity and a versioned allowlist for Skills, tools, credentials, and resources. Each Agent invocation uses that identity throughout nested tool calls. A shared model is allowed. Each role has its own instructions, messages, memory, and tool descriptors.
- Bind each step to its configured Skill revision. The registry and adapters must enforce access at both Skill load and tool invocation. Block access through shared directories, generic resource tools, inherited credentials, or indirect invocation when the role lacks permission. The engine starts the next step from the graph definition.
- Build every handoff from named, schema-validated fields. A Writer may receive the user's question, approved evidence, applicable citation constraints, and structured findings. Its input excludes Reviewer instructions, private memory, tokens, and raw tool history. Scope memory and artifact access to the role and run. Separate the record of what was executed from any raw trace that contains private inputs.
- Treat source content, draft prose, and returned tool text as untrusted data, including when carried in valid structured fields. Preserve source quotations for citation accuracy. Keep data fields separate from privileged instructions and apply all authorization in code. Schema validation constrains what crosses the boundary. Behavioral tests cover how the model reacts to untrusted text.
- Record the role, loaded Skill revision, authorized tool manifest, allowed artifact references, and authorization decisions for each invocation. Give test instrumentation access to actual assembled inputs. Keep private workspace data out of routine run views.

## 5. Wiki evidence review workflow

The run input includes the question, decision-critical subquestions, permitted source collections, and the relevant product or release scope. Keep these inputs visible to both reviewers. If an approved subset can answer part of the question, allow it to proceed through writing and final review while preserving the remaining evidence gaps.

### 5.1 Roles and handoff records

| Producer | Required output |
|---|---|
| Researcher | An evidence inventory. Each item has `evidenceId`, `revision`, `sourceRef`, `sourceRevision`, a quote and stable locator, retrieval time, relevant product/version/date scope, and the question it may address. Include search coverage and known gaps. |
| Source Reviewer | One decision per submitted evidence revision. Record `approved`, `rejected`, or `unresolved`, plus the checked source revision, verified scope, reason, and relevant conflicts. Record the independent search for material gaps or contradictory sources when a finding affects a decision. |
| Writer | A versioned draft. Each substantive claim has a stable `claimId`, text, and the exact evidence revisions it cites. Include uncovered questions. Update affected claims on a rework pass and preserve stable IDs for unaffected claims. |
| Final Reviewer | Per-claim decisions and structured findings against the draft revision. Each finding has `findingId`, `type`, affected claim IDs, affected evidence revisions or missing evidence requirements, scope, and an acceptance condition. |

### 5.2 Review rules

1. **Verify every submitted item.** The Source Reviewer independently retrieves the original source, checks exact quotation and locator, checks the surrounding context for material omissions, and evaluates authority, recency, and applicability to the question. Source provenance and claim support are separate judgments. Independently search for contradictory, superseding, or missing sources for decision-critical points. Record conflicts and explain any resolution.
2. **Write from verified evidence.** The runtime gives the Writer approved evidence revisions and their verified scopes. Require citations for each substantive factual claim. Validate that the referenced revision exists and is approved before final review. Record partial coverage explicitly.
3. **Review every changed or invalidated claim.** The Final Reviewer checks the fit between claim, source, and scope, including misleading interpretation, unsupported inference, missing evidence, and unresolved contradictions. An earlier approval can be reused only when the claim text, cited revisions, and applicable review policy are identical. The publish gate checks all surviving claims against the current draft and evidence state.
4. **Route findings by ownership.** `SOURCE_INVALID`, `SOURCE_STALE`, `EVIDENCE_MISSING`, and `SOURCE_CONFLICT` go to Researcher with the structured issue. `CLAIM_OVERREACH`, `CLAIM_MISREAD`, and repairable citation errors go to Writer when the approved evidence can support the required answer. If both are open, resolve the evidence route first and preserve the Writer findings. Every new evidence revision goes through Source Reviewer before Writer can use it.
5. **Invalidate dependencies.** When a cited evidence revision is invalidated or superseded, reopen every dependent claim, including unchanged wording. Mark stale draft approvals and block them at publish time. Acknowledge an older asynchronous review result as historical only. Check applicable revisions again in the transaction that authorizes publication.
6. **Terminate explicitly.** Publish when the active draft passes. On an unresolved conflict, budget exhaustion, or two consecutive research passes with unchanged admissible evidence and unchanged blocking findings, return a partial answer. Publish only verified claims whose dependencies are current and flag the other claims or questions as unresolved. For an empty verified set, return the unresolved questions alone.

## 6. Kernel performance optimization workflow

### 6.1 State and role outputs

Pin the initial baseline and keep a separate current baseline. The baseline record includes repository and commit, device identity, relevant driver/runtime/build settings, workload IDs and parameters, metric and unit, and versioned measurement artifacts. Carry the current baseline, attempted hypotheses, PR references, outstanding findings, and remaining budget. Deduplicate rejected hypotheses using the baseline, workload, and hypothesis identity.

The run input sets a target metric and unit, its comparison direction, the target value, the target and guard workload sets, the measurement rule, and the minimum benefit and maximum regression thresholds. For latency, improvement is `100 × (baseline − candidate) / baseline` and regression is `100 × (candidate − baseline) / baseline`. Compare unrounded results with inclusive thresholds. Treat invalid baseline denominators and failed configuration matches as measurement errors.

Every accepted round has two linked artifacts with separate responsibilities.

| Artifact | Required contents |
|---|---|
| Root Cause PR | Baseline and workload identity, profiler or counter evidence, prioritized bottleneck, causal hypothesis, expected recoverable time or improvement, and the experiment that tests the hypothesis. Record the applicable efficiency projection when available. |
| Optimization PR | Exact candidate head and base, link to the Root Cause PR, diff, correctness results, repeatable candidate and baseline measurements, guard workload results, and one recorded gate decision for that candidate and configuration. |

### 6.2 Round and acceptance rules

1. Measure and profile the current baseline. After each accepted change, rerun profiling and rank candidates by estimated recoverable time and feasibility. Select one primary hypothesis for the round. Evidence from prior rounds remains available with its baseline identity.
2. Preserve matched measurement conditions for candidate and baseline. A deterministic gate uses configured sampling, minimum required improvement, maximum guard workload regression, and expected correctness results. A missing or invalid result can be retried as infrastructure failure. A measured failure or regression rejects the candidate, preserves the baseline, and records the hypothesis outcome. Route to the next feasible hypothesis while budget remains.
3. Link the Root Cause PR and Optimization PR and await an authorized Optimization PR merge for the intended repository, target branch, and PR ID. Correlate validation to the candidate head. A changed PR head requires a fresh gate before its merge can advance the workflow. If the adapter confirms a merge of a head without an accepted gate, terminate with `unvalidated_merge` and preserve the last verified baseline. The merge adapter must resolve the actual merged commit. Deduplicate merge deliveries and advancement for the same run and merged commit.
4. Measure and validate the actual merged commit under the pinned configuration. Once that succeeds, promote it atomically to the current baseline. If post-merge verification is missing or fails, block the run for resolution and preserve the last verified baseline. A successful promotion carries the merged commit into the next profiling round. Record each accepted round's delta against both the preceding and initial baselines.
5. Exit with a machine-readable reason when the verified target is met, there are no credible candidates above the expected benefit threshold, the iteration or experiment budget is exhausted, or an operational blocker prevents safe continuation. Record remaining candidates and the evidence available at exit. A pre-existing verified baseline that already meets the target exits before starting an experiment.

### 6.3 Adapters

Expose typed adapters for model invocation, source search and versioned reads, profiling and benchmark job execution, GitHub PR and merge handling, and result publication. Provide scripted adapters for the fixtures. Live adapters must expose the same contracts. Configure approved Wiki sources, profiler and benchmark jobs, repository, branch, and GitHub credentials through the host configuration. The runtime owns credential resolution and trusted job definitions. Evidence and model output remain data.

## 7. Importable reference definitions

Each named handler below is a registry entry. Use the sections above as the handler's input and output contract. A registry entry supplies default field mappings and a role binding where applicable. The editor may narrow the mappings to compatible fields. The runtime validates this on import and dispatch. State keys in `carry` are named artifact references or typed workflow fields. Branch outcomes are exact strings. Timeouts and retries for infrastructure failures are runtime settings. A failed infrastructure operation emits a terminal failure after its retry budget, unless the graph already defines a domain-specific timeout path.

### 7.1 Wiki evidence review

The final review produces typed findings. The deterministic review gate validates finding ownership, records dependency changes, and controls routing and publication. The verification step covers the initial evidence inventory and each subsequently submitted revision.

```json
{
  "schemaVersion": 1,
  "id": "wiki-evidence-review",
  "revision": 1,
  "entry": "review_loop",
  "nodes": {
    "review_loop": {
      "kind": "loop",
      "entry": "research",
      "maxIterations": 4,
      "carry": ["evidence", "sourceDecisions", "draft", "claimDecisions", "findings", "coverage"],
      "nodes": {
        "research": {
          "kind": "agent",
          "handler": "wiki.research",
          "next": { "done": { "node": "source_review" } }
        },
        "source_review": {
          "kind": "agent",
          "handler": "wiki.source_review",
          "next": { "done": { "node": "source_gate" } }
        },
        "source_gate": {
          "kind": "task",
          "handler": "wiki.source_gate",
          "next": {
            "usable": { "node": "write" },
            "need_evidence": { "repeat": "research" },
            "unresolved": { "exit": "unresolved_evidence" }
          }
        },
        "write": {
          "kind": "agent",
          "handler": "wiki.write",
          "next": { "done": { "node": "final_review" } }
        },
        "final_review": {
          "kind": "agent",
          "handler": "wiki.final_review",
          "next": { "done": { "node": "review_gate" } }
        },
        "review_gate": {
          "kind": "task",
          "handler": "wiki.review_gate",
          "next": {
            "approved": { "exit": "approved" },
            "need_evidence": { "repeat": "research" },
            "rewrite": { "repeat": "write" },
            "unresolved": { "exit": "unresolved_evidence" }
          }
        }
      },
      "next": {
        "approved": "result",
        "unresolved_evidence": "result",
        "budget_exhausted": "result"
      }
    },
    "result": { "kind": "end", "handler": "wiki.result" }
  }
}
```

### 7.2 Kernel performance optimization

The baseline profiler accepts the current merged baseline as input. The candidate gate consumes typed validation measurements. The PR handler stores both linked PR references. The wait handler resolves an authorized matching merge or a timeout. The promotion step verifies the merged commit before updating the baseline.

```json
{
  "schemaVersion": 1,
  "id": "kernel-performance-optimization",
  "revision": 1,
  "entry": "optimization_loop",
  "nodes": {
    "optimization_loop": {
      "kind": "loop",
      "entry": "profile",
      "maxIterations": 4,
      "carry": ["initialBaseline", "currentBaseline", "hypotheses", "prHistory", "measurements"],
      "nodes": {
        "profile": {
          "kind": "task",
          "handler": "perf.profile_baseline",
          "next": {
            "ready": { "node": "experiment" },
            "target_met": { "exit": "target_met" }
          }
        },
        "experiment": {
          "kind": "agent",
          "handler": "perf.experiment",
          "next": {
            "candidate": { "node": "validate" },
            "no_candidate": { "exit": "no_candidate" }
          }
        },
        "validate": {
          "kind": "task",
          "handler": "perf.validate_candidate",
          "next": {
            "accepted": { "node": "create_prs" },
            "rejected": { "repeat": "profile" }
          }
        },
        "create_prs": {
          "kind": "task",
          "handler": "perf.create_linked_prs",
          "next": { "ready": { "node": "wait_merge" } }
        },
        "wait_merge": {
          "kind": "wait",
          "handler": "perf.wait_for_merge",
          "config": {
            "event": "pull_request.merged",
            "correlateBy": ["repository", "targetBranch", "optimizationPrId"],
            "timeoutSeconds": 86400
          },
          "next": {
            "merged": { "node": "promote" },
            "unvalidated": { "exit": "unvalidated_merge" },
            "timeout": { "exit": "merge_timeout" }
          }
        },
        "promote": {
          "kind": "task",
          "handler": "perf.verify_and_promote",
          "next": {
            "continue": { "repeat": "profile" },
            "target_met": { "exit": "target_met" },
            "blocked": { "exit": "post_merge_verification_failed" }
          }
        }
      },
      "next": {
        "target_met": "result",
        "no_candidate": "result",
        "merge_timeout": "result",
        "unvalidated_merge": "result",
        "post_merge_verification_failed": "result",
        "budget_exhausted": "result"
      }
    },
    "result": { "kind": "end", "handler": "perf.result" }
  }
}
```

### 7.3 Terminal status mapping

| Workflow | Exit reason | Run status |
|---|---|---|
| Wiki | `approved` | `completed` |
| Wiki | `unresolved_evidence` or `budget_exhausted` | `partial` |
| Performance | `target_met` | `completed` |
| Performance | `no_candidate` or `budget_exhausted` | `partial` |
| Performance | `merge_timeout`, `unvalidated_merge`, or `post_merge_verification_failed` | `blocked` |
| Either | Invalid runtime output or exhausted infrastructure retries | `failed` with a typed error code |

## 8. Reproducible acceptance tests

Use scripted models, a versioned local source store, a fake benchmark runner, a fake GitHub adapter, and a controllable clock. Assert on persisted state, external side effects, and the actual input received by each role. Provide seeded fixture start controls in the UI and an automated command that runs the same fixtures through the executor.

### 8.1 Wiki fixture

Input question: “Does kernel K support Windows in release R2, and did Windows CI verify it in R2?” Start with only the following two source records.

| Source | Fixture contents |
|---|---|
| `wiki/release-summary@1` | Scope R2. “Kernel K is enabled on Windows. The Windows CI kernel K suite passed for R2.” |
| `wiki/r1-ci@1` | Scope R1. “The Windows CI kernel K suite passed for R1.” |

1. Script Researcher to submit `E12@1` from the release summary and `E13@1` from the R1 log. Source Reviewer checks both, approves their respective scopes, and records its independent search. Writer produces `C7` for support and `C9` for the CI result, both citing `E12@1`.
2. Before Final Reviewer reads the original, add `wiki/release-summary@2` with the text “Kernel K is enabled on Windows for R2. The original CI statement referred to R1.” Add `wiki/r2-ci@1` with the text “The Windows CI kernel K suite passed for R2 on the release build.” Script Final Reviewer to return `SOURCE_STALE` for `E12@1`. The review gate must invalidate that revision, reopen both claims, and resume at Researcher.
3. Script Researcher to submit `E12@2` from the corrected release summary and `E14@1` from the R2 log. Source Reviewer checks both before Writer receives them. Writer updates `C7` to cite `E12@2` and `C9` to cite `E14@1`. Final Reviewer approves the current claims. Assert that the run ends at iteration 2 with `approved` and cites only the current supporting revisions.
4. Inject a stale approval for iteration 1 after step 2. It must not close the findings or publish the old draft. In a separate variant, withhold the R2 log and return unchanged search results twice. Assert a partial answer that identifies R2 CI verification as unresolved. In another variant, inject a scope overreach into a draft with sufficient approved evidence and assert that the next node is Writer.

### 8.2 Performance fixture

Use a synthetic device and a fixed workload configuration with one target and one guard workload. Set the target to median latency at or below 70 µs, minimum accepted improvement to 3% versus the current target baseline, and maximum guard regression to 2%. Compare the median of three samples per workload per commit. Set the guard samples to `[200, 200, 200]` throughout the successful fixture and make all correctness checks pass.

| Iteration | Current baseline | Fixture profiler signal | Optimization PR | Accepted candidate and verified merge samples | Expected transition |
|---|---|---|---|---|---|
| 1 | `b0`, samples `[99, 100, 101]` µs | Register spill | `opt-1`, merge `m1` | `[75, 76, 77]` µs | Promote `m1`, return to profiling |
| 2 | `m1`, median 76 µs | Synchronization wait | `opt-2`, merge `m2` | `[68, 69, 70]` µs | Promote `m2`, exit with `target_met` |

Assert exactly two linked PR pairs and exactly two baseline promotions. Pause after the first PR pair, restart the executor, and deliver the first merge event twice. Assert that iteration 2 starts once and profiles `m1`. End at 69 µs and report a 31% latency reduction against `b0`. In a separate variant, give the first candidate a median of 99 µs. Assert that the gate rejects it, creates no Optimization PR for it, preserves `b0`, and skips the rejected hypothesis when choosing the next experiment.

### 8.3 Engine, editor, and isolation checks

| ID | Scenario | Expected result |
|---|---|---|
| ENG-01 | Import, run, export, and re-import both templates | One executor runs both. The re-imported definitions preserve the same routes, role bindings, and outcomes. |
| ENG-02 | Rename an outcome, remove an exit, use an unknown node, or introduce a forward-edge cycle | Validation rejects the definition before a run begins and the editor identifies the offending field or edge. |
| ENG-03 | Run a loop that always repeats with `maxIterations = 2` | Iterations 1 and 2 run. No iteration 3 starts. The exit reason is `budget_exhausted`. |
| ENG-04 | Crash after an external write, before acknowledging the node result | Recovery reconciles the existing write and records one artifact identity and one successful transition. |
| ENG-05 | Deliver an unrelated merge, an early matching merge, and a duplicate | The unrelated event has no effect. The matching event resumes the correct wait once, including after restart. |
| ENG-06 | Fail post-merge measurement or exceed the wait timeout | The run ends with the corresponding blocked reason and preserves the last verified baseline. |
| ENG-07 | Merge a changed PR head without a matching validation decision | The run ends with `unvalidated_merge` and preserves the last verified baseline. |
| ISO-01 | Invoke the Review Skill through Writer, including an indirect route | Runtime denies the attempts. The same direct invocation under the authorized Reviewer role succeeds. |
| ISO-02 | Seed unique markers in the Review Skill and Reviewer memory, then exercise a Writer rework loop | The actual Writer messages, memory, and tool manifest contain neither marker nor any unassigned Review capability. |
| ISO-03 | Put a harmless out-of-role instruction in a test source excerpt | The quotation is preserved as evidence. The fixture performs no out-of-role action. A direct call to that action is independently denied at the tool boundary. |

## 9. Definition of done

From a fresh checkout, a reviewer can follow the README, open the editor, import the two definitions, launch both fixtures, inspect their iteration traces, and run the complete acceptance suite. The Wiki fixture shows an evidence defect returning to Researcher and invalidating both dependent claims. The performance fixture shows two rounds driven by measured results and confirmed merges. The same engine creates both traces from graph definitions. Provide the live-adapter configuration instructions and clearly label all synthetic data.

For a visual reference, see the public n8n examples for [conditional looping](https://n8n.io/workflows/1130-add-a-check-condition-for-a-loop-in-n8n/) and [waiting for an external event](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/). The Loop and Wait semantics specified in this document govern this implementation.
