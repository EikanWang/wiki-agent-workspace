# Visual Agent Workflow Engine

## Implementation requirements and acceptance specification · Proposed revision 4

For the engineering agent building the visual workflow editor and durable executor. Sections 1–7 define behavior. Section 8 gives acceptance tests. This document contains two graph definitions and the data needed to implement the reference fixtures.

### Review decisions

| V3 failure case | Required behavior | Tests |
|---|---|---|
| An empty proposal list can hide a previously identified optimization. | A deterministic selector ranks the retained plans for the current baseline. Only this selector can conclude that the list is exhausted. | PERF-09, PERF-10 |
| Retargeting a PR changes a field used to find the wait. | Find the active PR by stable identity. Validate branch and base after matching. | PERF-11 |
| A throughput target and a latency guard need opposite comparisons. | Use the direction of each measured metric. | PERF-12 |
| A reviewer can report a lookup without independently reading the source. | The source adapter records the reads and searches. The gate checks them against the active review. | WIKI-06, ISO-06 |
| One withdrawn claim can invalidate a second claim even when its own citation is current. | Invalidate dependent claims transitively and recompute coverage before release. | WIKI-07 |

Both templates use workflow revision 4 and `reference@4`. The graph format remains schema 2. Preserve earlier pinned runs. Import these templates as new revisions. Registry and Skill versions are separate, so older runs retain their original bindings.

## 1. Goal and deliverables

Build a visual editor where a workflow author can configure agents, validation steps, branches, waits, and multi-round loops. The editor saves a versioned, declarative workflow definition. One runtime interprets that definition for every workflow. Agents supply judgments and work products. The runtime controls permissions, routing, state, retries, and termination.

Implement these two templates using the same Loop container and runtime:

1. **Wiki evidence review.** An independent Source Reviewer checks every submitted source. A Writer drafts from approved evidence. A Final Reviewer checks each substantive claim and can send problems back to research or writing.
2. **Kernel performance optimization.** An analyst proposes optimization plans from the current profile. A deterministic task selects a plan. An implementation agent prepares its patch. The runtime validates it, creates two linked PRs, waits for an authorized merge and verifies the actual merged commit before advancing.

Deliver the editor, durable executor, node registry, adapter interfaces, both importable templates, deterministic fixtures, automated acceptance tests, and a README with exact commands for setup, launch, and verification. Use the repository's existing technology choices where applicable. Pin dependencies and document configuration. The two fixture workflows must run on a fresh checkout without credentials or GPU hardware. Tests must exercise the real scheduler, authorization checks and deterministic gates. Script only external observations and model responses. Inject raw suggestions, decisions, measurements and events. Computing expected routes and feeding those routes into the executor would bypass the checks under test. Production integrations must be configurable, and the UI must clearly distinguish fixture runs from live runs.

## 2. Workflow editor and definition

### 2.1 Canvas behavior

- Add, connect, configure, and open nodes inside a **Loop** container. A node's inspector shows its handler, named inputs and outputs, and valid outcomes. An Agent node also shows its assigned role and versioned Skill.
- Show forward routes, repeat routes, and exits with outcome labels. In the loop inspector, configure the entry, repeat destinations, state carried into the next iteration, maximum iterations, and exit destinations. A Wait node exposes its event type, correlation fields, and timeout.
- Save, export, import, and run a definition from the canvas. Preserve executable configuration on an export/import round trip. Store layout separately from execution semantics. Export a portable project with `workflow.json` and `layout.json` keyed by workflow ID, revision and node path. Standalone JSON imports use automatic layout. Layout changes alone preserve the workflow revision.
- Show run status, active node, iteration, retries, selected routes, waiting event, exit reason, and authorized artifact links. Show which commit or evidence revision each decision used.

### 2.2 Definition contract

The JSON examples in section 7 are canonical imports. Use a closed, validated schema for this format and for the node payloads.

| Item | Required behavior |
|---|---|
| Workflow | Requires `schemaVersion`, `id`, `revision`, `entry`, a map of `nodes` and, for schema 2, `registry`. Every run pins one immutable revision, including its resolved handler, role, and Skill revisions. |
| Node | `agent` invokes a role-bound adapter. `task` invokes a registered deterministic handler. `wait` waits for a registered event handler. `loop` owns a scoped subgraph. `end` uses a registered result handler to assemble the terminal output for the loop's exit reason. |
| Node registry | Declares input fields, writable typed fields, supported outcomes, and the handler's role or execution identity. A canvas instance can use only registered capabilities and valid mappings. Each handler returns a typed result containing an outcome and allowed state updates or artifact references. |
| Loop | Declares `entry`, `maxIterations`, `carry`, internal `nodes`, and outer `next` destinations. Iteration numbering starts at 1. Seed the first iteration from validated run input. A repeat preserves explicitly carried fields and immutable run inputs. Historical artifacts remain addressable through authorized references. |
| Transition | Internal `next` maps an allowed outcome to exactly one of `{ "node": "<id>" }`, `{ "repeat": "<id>" }`, or `{ "exit": "<reason>" }`. The repeat destination is scoped to the same loop. Top-level loop exits select a top-level node from the loop's `next` map. |
| Validation | Block unknown handlers, invalid input or output mappings, missing outcome routes, unknown targets, unbounded loops, and cycles formed from forward edges. Repeat edges explicitly consume the loop budget. The first implementation supports sequential execution within each loop body. |

### 2.3 Portable configuration

Implement a closed JSON Schema for each supported format and ship the schemas with the editor and CLI. For schema 1, resolve missing bindings against a host-approved compatibility manifest once at import. Reject ambiguous resolution with the affected node and missing binding. Save subsequent exports in schema 2. Retain original workflow IDs, assign a new revision for changed semantics and preserve historical runs. Never silently upgrade a pinned dependency.

Schema 2 adds a required top-level `registry` string identifying an immutable registry release. Ship `reference@4` with both templates. Resolve each handler within that release. The release manifest includes content digests, role policies, Skill versions, input/output schemas, allowed outcomes and default bindings. Reject unavailable releases and digest mismatches. An imported workflow can reference only host-approved releases.

- Agent nodes require `role` and `skill`. Each reference Agent node uses a distinct role and a single versioned Skill. The manifest defines each binding. Changes require a compatible registry binding. The host authorizes the workflow author and the execution identity independently.
- Optional `inputs` maps handler port names to typed paths such as `input.question` and `state.draft`. Optional `outputs` maps output ports to writable state paths. Use dot-separated identifiers only. Omission selects the manifest defaults. An explicit map replaces that side's defaults and must supply all required ports. Validate type, role access, write ownership and field availability on every incoming route, including repeat routes. Rebuild each agent's view through its role-specific projection after mapping.
- Ship the default port maps in the manifest. Use the producer rows in §5.1 and artifacts in §6.1 for payload fields. Keep candidate evidence, raw findings and draft content in separate typed records. Engine-owned counters, access policies, immutable inputs and routing fields are read-only to handlers.
- For these templates the outer graph contains one loop and its end node. Validate all routes including those reachable only by repeat. Reject duplicate keys, unknown fields, unreachable nodes, invalid carry names and nonpositive iteration limits. Keep layout keyed by workflow revision and node path. A visual edit to routing must change the exported executable graph.
- The run snapshot also pins model and adapter settings, retry policy, budgets and timeouts. Store credential references only. Check current access on every operation so revocations take effect on active runs.

### 2.4 Required data flow and graph invariants

Use this table to implement the reference registry defaults. Code-formatted field names denote `state` fields unless prefixed with `input.` or labeled as host resources. Each output is a typed patch or immutable artifact reference. The engine owns the authoritative state. For both gates, allow the authorized freshness reads and immutable question metadata defined in §5.3. Enforce each handler's narrower access within a field, including when an author changes a mapping.

| Node | Default reads | Output or effect |
|---|---|---|
| `research` | Question, scope, critical questions and allowed collections from input, prior public inventory, projected findings | Append evidence proposals to `evidence`, submit search log and gaps in `coverage` |
| `source_review` | Current batch, question, critical questions, scope and permitted source store | Stage batch assessments with references to the adapter records in §5.3 |
| `source_gate` | Evidence, staged assessments, adapter records, prior decisions, draft, findings, coverage and progress | Commit checked `sourceDecisions`, apply dependent invalidations, scope, gap and progress updates |
| `write` | Question, critical questions, scope, approved evidence, Writer's previous draft, projected issues, optional `input.styleGuide` | New `draft` with claim IDs, dependency IDs, question IDs and citations |
| `final_review` | Question, critical questions, scope, draft, approved citations, permitted originals and projected open issues | New candidate claim decisions and proposed findings, staged for the gate |
| `review_gate` | Staged decisions, current evidence and source decisions, draft, coverage, findings, prior decisions and progress | Commit validated `claimDecisions`, `findings`, `coverage` and `progress`, with dependent invalidations |
| `profile` | Workload configuration and initial baseline from input, current baseline, attempted hypotheses and budget | Initialize verified baselines on first entry, append `measurements` and current profile |
| `propose` | Current baseline, scoped source, profile, workloads, prior public plans and projected findings | Stage `proposals` with estimates, supporting profile references and search coverage |
| `select` | Staged proposals, current profile, `hypotheses`, current baseline, workload set, thresholds and slot balance | Merge proposals, rank eligible plans, record the selection in `candidate` and reserve a slot, or record exhaustion |
| `experiment` | Selected plan, current baseline source snapshot, workload specifications and constraints | Return a patch bound to the selected plan. The host appends its artifact reference to `candidate` |
| `validate` | Candidate, current baseline, active PR if any, pinned jobs and thresholds | Materialize the plan once or check out the replacement head, record measured `candidate`, `measurements`, `validationHistory`, `hypotheses` and PR disposition |
| `create_prs` | Accepted candidate, validation, measurements, selected hypothesis and baseline | Create or reconcile the pair and write `activePr` and `prHistory` |
| `wait_merge` | Active pair, validation history, provider observations and deadline | Persist confirmed merge identity or update active head and candidate for revalidation |
| `promote` | Confirmed merge, active pair, validation history, baselines and measurement configuration | Commit verification, baseline and history changes under §6, archive on success |
| Both `result` handlers | Sealed result and terminal reason | Render the authorized output and finalize status |

Initialize lists and maps empty, `progress` with no comparison and zero count, and absent draft, candidate, profile and PR references as null. Initialize baseline references from validated input or leave them pending the first measurement. Store the profile within `measurements`. Persist the three pending handoffs from `source_review` to `source_gate`, `final_review` to `review_gate` and `propose` to `select` across a restart. Bind each to its producer operation and consume it once. Discard staged data on repeat. Scope a submission batch to the current research operation. Zero submissions still require a search log.

Check required values per outcome. For example, a repeat into `validate` requires the new head, baseline, active pair and original deadline. Reject an edit that removes the needed carry fields. On a repeat, apply the patch before projecting carry. Clear all other iteration-local fields. Engine-owned records, such as deadlines, sealed outputs and operation intents, survive independently.

Require a valid grant for each privileged effect, even for a graph edited outside the UI. Patch generation requires a reserved selection. PR creation requires a matching accepted validation. Promotion requires a verified merge and successful post-merge checks. Full Wiki release requires the current review decisions and complete coverage. Validate terminal reasons against the result contract, including after route edits. For example, an edge labeled `approved` cannot manufacture a full release. Reject statically detectable bypasses on import and verify the concrete records again on dispatch. Return the offending node, port or edge and an actionable reason. Route only by named outcomes in the imported graph. Keep workflow IDs, handler-specific conditionals and template node IDs out of the scheduler.

## 3. Runtime behavior and recovery

- **Drive transitions in code.** Validate the result against the registry schema, persist the accepted state patch and route together, and schedule the next node. Agents return registered outcomes and data. Agent messages cannot select arbitrary nodes or change the definition, identity, or budget.
- **Run state.** Persist run ID, pinned definition revision, immutable inputs, loop iteration, active node, node attempt, scoped state, artifact versions, and status. Support `running`, `waiting`, `completed`, `partial`, `blocked`, and `failed`. The terminal status and exit reason are separate fields. Preserve a chronological transition and decision log.
- **Bounded repetition.** A repeat increments the loop iteration. If the current iteration equals `maxIterations`, use the loop's `budget_exhausted` exit instead. A transport retry remains within the same iteration, has a separate bounded retry count, and uses the same logical operation ID. On a denied repeat, preserve its accepted patch and record both the requested route and the effective exit.
- **Durable waits.** Persist the wait registration before yielding. Correlate each event to the expected resource and logical operation. Persist and deduplicate events, including events received before a matching wait is active. Resume only the waiting node associated with a valid event. A timeout follows its configured route and does not advance the workflow on an assumed outcome.
- **Replay safety.** Checkpoint after each accepted node result. Resume from the last committed transition on restart. Use conditional state updates to prevent concurrent advancement of one run. Assign each logical node execution a stable operation ID. For external writes, use provider idempotency when available or reconcile against a recorded external operation reference before retrying. Persist the resulting artifact or PR identity. Effective advancement and external side effects must occur once per logical operation under the tested retry and restart scenarios.
- **Terminal output.** Return the exit reason, last verified state, and relevant artifacts. For a Wiki partial answer, preserve explicitly unresolved questions. For performance, preserve the last verified baseline and the disposition of attempted hypotheses.

### 3.1 Commit, replay and event ordering

1. Persist a monotonically increasing run sequence. Derive an operation key from run ID, loop path, iteration and node ID. Each retry keeps the key and increments the attempt number. Commit the expected sequence, accepted patch, transition log and next work item in one transaction using compare-and-swap. A losing worker discards its proposed transition. Fence stale workers before executing writes.
2. Give each independent external effect a distinct durable intent key, including separate keys for root cause PR creation, optimization PR creation and link updates. Record intent before dispatch. On restart reconcile by key even if the provider response was lost. If an effect cannot be reconciled safely, stop with `blocked / effect_unknown`. Surface the key for an operator. Never blindly repeat an ambiguous write.
3. Authenticate incoming events at the adapter, deduplicate by provider account and delivery ID, and retain them in a durable inbox. Correlate by stable resource identity within the provider account and bind each match to its active operation. For PR identity and merge authorization apply §6.2.2 in the adapter. Deduplicate promotion by run, provider account, repository ID and merge commit. Early events require the same verification. Ignore stale head notifications and unrelated events without consuming the wait.
4. Store an absolute deadline when the wait first opens for a PR. Revalidation of that PR preserves it. Serialize timeout and event consumption against the same run sequence. Use the trusted inbox commit time. A matching authenticated merge persisted by the deadline, including equality, wins after verification even if processing is delayed. Serialize inbox insertion and timeout against one durable ordering. A tied timestamp counts only if the inbox record committed before timeout. Drain eligible events before committing timeout and recheck them before accepting a replacement-head result. A later provider state cannot change the timestamp of an earlier unrelated notification. Late events remain audit records. Terminal runs cannot advance.
5. Fixture defaults are two retries after the initial attempt, with virtual delays of 1 and 2 seconds. Retry transient transport errors only. Invalid handler output fails immediately. Post-merge measurement failure after retries follows the specific blocked route. A normal exit on the last permitted iteration takes precedence over the repeat limit. Apply the limit only when dispatching a repeat. Keep counters and inbox state outside user-editable carry fields. Pin finite execution timeouts for model calls, tool calls and jobs, plus a maximum number of tool calls per invocation. Fixture defaults are 60 virtual seconds per non-wait attempt and 20 calls. A timeout with a possible external effect follows rule 2 before any retry. Exceeding the tool limit fails with `tool_limit`.

### 3.2 Exit protocol

A normal graph exit, including an exhausted repeat, invokes the registry's deterministic result preparation inside the accepted transition. Pass the post-patch state before dropping iteration-local fields. Commit the exit reason, sealed output reference and pending end node together. The end node renders that exact snapshot and commits the final status once. A restart between the two operations reuses the seal. An uncertain external write or an unrecoverable executor error uses the engine-level terminal paths in §7.3. Persist the last verified state and report the failed operation. External publication, when configured, uses its own durable intent. Reference fixtures produce a local result only.

## 4. Role and Skill isolation

- Give every Agent node an explicit role identity and a versioned allowlist for Skills, tools, credentials, and resources. Each Agent invocation uses that identity throughout nested tool calls. A shared model is allowed. Each role has its own instructions, messages, memory, and tool descriptors.
- Bind each Agent invocation to exactly one configured Skill revision. Expose only the intersection of the role grants, Skill manifest, node grants and current host policy. A tool cannot start a second Skill or delegate to another identity. The registry and adapters must enforce access at both Skill load and tool invocation. Block access through shared directories, generic resource tools, inherited credentials, or indirect invocation when the role lacks permission. The engine starts the next step from the graph definition.
- Build every handoff from named, schema-validated fields. A Writer may receive the user's question, approved evidence, applicable citation constraints, and structured findings. Its input excludes Reviewer instructions, private memory, tokens, and raw tool history. Scope private memory, caches, files, retrieval indexes, conversation handles and artifact access to the execution principal, run, node, role and Skill revision. A new binding starts with a fresh private context. Only explicitly projected records may cross bindings. A repeat rebuilds inputs from current authorized state. Configure the reference roles with fresh model sessions on every invocation and reconstruct history exclusively from these projections. Superseded evidence in old messages cannot become a current approval. Separate the record of what was executed from any raw trace that contains private inputs.
- Treat source content, draft prose, and returned tool text as untrusted data, including when carried in valid structured fields. Preserve source quotations for citation accuracy. Keep data fields separate from privileged instructions and apply all authorization in code. Schema validation constrains what crosses the boundary. Behavioral tests cover how the model reacts to untrusted text.
- Record the role, loaded Skill revision, authorized tool manifest, allowed artifact references, and authorization decisions for each invocation. Give test instrumentation access to actual assembled inputs. Keep private workspace data out of routine run views. Restrict access to full adapter audit records to the owning binding, the checking gate and authorized audit tooling.

### 4.1 Review feedback boundary

For agent handoffs the engine projects findings to a closed record of finding ID, enumerated issue type, affected claim IDs, evidence revision IDs, question IDs and a registered acceptance-condition code. Issue IDs must be engine-issued or checked against existing records. Reject free-form identifiers and out-of-scope references. Resolve codes into host-authored instructions for the receiving role. Keep private reviewer prose, tool output and memory out of that projection. For draft and evidence history, supply the Writer only its own prior draft with invalid citations flagged and the approved projection in §5.3. A Final Reviewer may independently read the cited originals within the permitted collections. Give neither reviewer the other role's private deliberations. Test denial at the resource boundary even when a scripted model requests a forbidden action. Report live model behavior separately from deterministic enforcement tests.

For the reference registry, Researcher and both reviewers can read the authorized sources independently. Only Researcher and Source Reviewer need search. Writer reads the approved projection. The analyst can inspect the current profile and scoped source snapshot. The implementation agent can submit a patch for the selected plan. Keep their sessions private. Only the trusted validation task can record the gate decision. Merge authority stays with the authorized external actor. The trusted job adapter builds and measures it in an isolated workspace with no PR credentials. Only the PR adapter holds publication rights for the pair. Fixture tests cover enforced access and observed transfers. They cannot establish semantic independence of every possible model response.

## 5. Wiki evidence review workflow

The run input includes the question, decision-critical subquestions, permitted source collections, and the relevant product or release scope. Keep these inputs visible to both reviewers. If an approved subset can answer part of the question, allow it to proceed through writing and final review while preserving the remaining evidence gaps.

### 5.1 Roles and handoff records

| Producer | Required output |
|---|---|
| Researcher | An evidence inventory. Each item has `evidenceId`, `revision`, `sourceRef`, `sourceRevision`, a quote and stable locator, retrieval time, relevant product/version/date scope, and the question it may address. Include search coverage and known gaps. |
| Source Reviewer | One decision per submitted evidence revision. Record `approved`, `rejected`, or `unresolved`, plus the checked source revision, verified scope, reason, and relevant conflicts. Record the independent search for material gaps or contradictory sources when a finding affects a decision. |
| Writer | A versioned draft. Each substantive claim has a stable `claimId`, text, `questionIds`, exact evidence revisions and `dependsOnClaimIds` (empty for independent claims). Include uncovered questions. Update affected claims on a rework pass and preserve stable IDs for unaffected claims. |
| Final Reviewer | Per-claim decisions and structured findings against the draft revision. Each finding has `findingId`, `type`, affected claim IDs, affected evidence revisions or missing evidence requirements, scope, and an acceptance condition. |

### 5.2 Review rules

1. **Verify every submitted item.** The Source Reviewer independently retrieves the original source, checks exact quotation and locator, checks the surrounding context for material omissions, and evaluates authority, recency, and applicability to the question. Source provenance and claim support are separate judgments. Independently search for contradictory, superseding, or missing sources for decision-critical points. Record conflicts and explain any resolution.
2. **Write from verified evidence.** The runtime gives the Writer approved evidence revisions and their verified scopes. Require citations for each substantive factual claim. Before invoking the Final Reviewer, flag missing, unknown or unapproved citations as ineligible for approval. The reviewer still assesses the rest of the draft. Record partial coverage explicitly.
3. **Review every changed or invalidated claim.** The Final Reviewer checks the fit between claim, source, and scope, including misleading interpretation, unsupported inference, missing evidence, and unresolved contradictions. An earlier approval can be reused only when the claim text, cited revisions, and applicable review policy are identical. The publish gate checks all surviving claims against the current draft and evidence state.
4. **Route findings by ownership.** `SOURCE_INVALID`, `SOURCE_STALE`, `EVIDENCE_MISSING`, and `SOURCE_CONFLICT` go to Researcher with the structured issue. `CLAIM_OVERREACH`, `CLAIM_MISREAD`, and repairable citation errors go to Writer when the approved evidence can support the required answer. If both are open, resolve the evidence route first and preserve the Writer findings. Every new evidence revision goes through Source Reviewer before Writer can use it.
5. **Invalidate dependencies.** When a cited evidence revision is invalidated or superseded, reopen every dependent claim, including unchanged wording. Mark stale draft approvals and block them at publish time. Acknowledge an older asynchronous review result as historical only. Use the freshness observation and local transaction defined in §5.3 for every release.
6. **Terminate explicitly.** Publish when the active draft passes. When research stops under §5.3, complete any remaining supported repairs within budget. Return a partial answer if coverage remains incomplete or the iteration limit prevents a required repeat. Publish only verified claims whose dependencies are current and flag the other claims or questions as unresolved. For an empty verified set, return the unresolved questions alone.

### 5.3 Deterministic decision order

**Verify source access independently.** The trusted source adapter writes immutable audit records. Each includes `recordId`, run, operation, accepted attempt, role, binding, action, timestamp and status. A read records the source ID, actual revision and a digest of the returned bytes. A search records the critical question ID, collection scope, query and returned source revisions, including an empty result. Retain the corresponding snapshot or a verified immutable reference.

1. Require exactly one assessment per submitted evidence revision. For each item require a read or failed read attempt by the active Source Reviewer. An approval requires a successful read. A source with a matching prior decision may retain it as long as it remains current. Resubmission as a new revision always requires new verification. For each critical question require a separate search record by that reviewer in this pass, including on an empty submission batch. A question requires a successful search before it can be covered. Access failures must be visible. A recorded failed search after transient retries leaves that question unresolved and prevents release of claims that rely on that search. Apply this domain outcome before the generic retry failure. An explicit denial of a required capability fails with `access_denied`.
2. Check record ownership, binding, operation, attempt and source revision against adapter state. Reject absent, fabricated, reused-from-another-role or mismatched records, duplicate decisions and missing assessments as `invalid_output`. A response from a superseded attempt is historical. Duplicate delivery of the same accepted operation is idempotent.
3. Compare the submitted quotation with the exact UTF-8 bytes at the half-open locator `[start,end)`. A mismatch or an inaccessible revision prevents approval. A validly reported source defect becomes a finding for Researcher. Keep authority, context, applicability and conflict resolution as reviewer judgments. The records establish which material was retrieved. Assessing the reliability of that material remains a reviewer responsibility.
4. Construct the Writer view from checked data. Include evidence ID and revision, authorized source reference and revision, locator, original quotation and scope IDs checked against source metadata and the run's permitted scope vocabulary. Treat out-of-scope material as background only. Reject scope IDs outside the vocabulary as `invalid_output`. Exclude reviewer reasons, free-form scope descriptions, query text, tool logs and unverified copies of quotations. Use the issue projection in §4.1 for feedback.

**Validate the draft.** Every critical question has a stable ID. Every factual claim identifies the questions it addresses. The Final Reviewer returns one decision for each changed or invalidated claim and an explicit coverage judgment for every critical question. A reusable approval requires identical text, question, scope, citations, relevant surrounding context and review policy, with no open finding affecting the claim. Record reuse against the current draft. A question omitted from the draft remains unresolved even if every submitted claim passed. Missing reviewer coverage records fail with `invalid_output`. Derive coverage from explicit judgments and surviving approved claims. A question with zero supporting claims cannot be covered. A correctable citation defect becomes `CITATION_ERROR`. If no approved evidence supports the required answer, use `EVIDENCE_MISSING`. A reviewer cannot override a failed citation check.

**Track dependent claims.** Within a draft, require unique claim IDs and an acyclic dependency graph with existing targets. Every claim still needs its own citations. The Final Reviewer flags missing logical dependencies as `CLAIM_MISREAD`. Record the exact versions of the prerequisites when approving a claim. If a prerequisite changes, loses approval or disappears, reopen all descendants even when their direct citations are intact. Reuse requires current prerequisite approvals as well as the fingerprint above. For partial release retain a claim only if all its prerequisites also survive. Recompute coverage from this closed set. Reject missing dependency IDs or cycles as `invalid_output`.

**Route by the first applicable rule in each row.** Evaluate invalidations before routing. A recoverable gap has another permitted lookup or a pending correction. An irreconcilable conflict stays unresolved for the question it affects.

| Gate | Ordered choices |
|---|---|
| `source_gate` | 1. Send newly answerable or changed material to `write` via `usable`. 2. For recoverable gaps with research remaining, emit `need_evidence`. 3. Send any pending repair on independently supported claims to `write` via `usable`. 4. Otherwise emit `unresolved`. |
| `review_gate` | 1. Emit `approved` only if every critical question is covered, all surviving claims pass and no blocking finding remains. 2. For recoverable source issues with research remaining, emit `need_evidence`. 3. For repairable writing issues emit `rewrite`. 4. Otherwise emit `unresolved`. |

**Count research progress once.** Compute a provisional fingerprint before routing at `source_gate`. Use its prospective count to decide whether more research is allowed. If the gate forwards to Writer, discard that provisional count and compare at `review_gate` against the previous committed fingerprint. Otherwise commit the provisional comparison at `source_gate`. Compare sorted sets of approved source references, source revisions, locators, quote digests, verified scopes and open blocking issue types, affected questions and missing requirements. Ignore regenerated evidence or finding IDs, timestamps and ordering. Store the last fingerprint and unchanged count in `progress`. Initialize at zero on the first observation, increment for an identical subsequent pass and reset on substantive change. Writer-only rounds leave both fields untouched. At two unchanged comparisons disable further research for this run. A supported writing repair can still proceed within the loop budget. An otherwise required repeat at the iteration limit uses `budget_exhausted`.

**Seal every answer.** At each gate that could release an answer, take a fresh observation of the cited originals before selecting the outcome. Store the independent search time and scope separately. Checking a cited revision establishes no new search coverage over other pages. On a revision change invalidate all dependents and recompute coverage before routing. A failed freshness lookup makes affected claims unresolved. Commit decisions, observed source versions, observation time, coverage, route and any sealed result under one run-sequence check. A concurrent local invalidation forces a new evaluation. If the source store is external, report the observation time as the freshness boundary. A source change after that boundary requires a new observation in a later run.

The sealed result contains only current approved claims with intact dependencies, exact citations and an explicit list of unresolved question IDs. Apply that filter to every exit, including a denied repeat. Remove unsupported dependent prose. If the verified subset is empty, return the open questions alone. The end handler formats that snapshot without generating new factual text.

## 6. Kernel performance optimization workflow

### 6.1 State and role outputs

Pin the initial baseline and keep a separate current baseline. The baseline record includes repository and commit, device identity, relevant driver/runtime/build settings, workload IDs and parameters, metric and unit, and versioned measurement artifacts. Carry both baselines, attempted hypotheses, PR history, active PR identity, outstanding findings, measurements, candidate identity and validation history. The engine persists remaining budgets. Deduplicate rejected hypotheses using the baseline, workload, and hypothesis identity.

Each workload record supplies a unique ID, class (`target` or `guard`), metric, unit, direction (`lower` or `higher`), aggregation rule and threshold. Targets also specify an absolute goal. For homogeneous inputs the host can expand common metric defaults into each workload before pinning the configuration. Reject missing or inconsistent metric descriptors. For latency, improvement is `100 × (baseline − candidate) / baseline` and regression is `100 × (candidate − baseline) / baseline`. Compare unrounded results with inclusive thresholds. Treat invalid baseline denominators and failed configuration matches as measurement errors.

Every accepted round has two linked artifacts with separate responsibilities. A round is one experiment on a fixed baseline. The engine iteration number also counts revalidation repeats and may exceed the round number.

| Artifact | Required contents |
|---|---|
| Root Cause PR | Baseline and workload identity, profiler or counter evidence, prioritized bottleneck, causal hypothesis, expected recoverable time or improvement, and the experiment that tests the hypothesis. Record the applicable efficiency projection when available. |
| Optimization PR | Exact candidate head and base, link to the Root Cause PR, diff, correctness results, repeatable candidate and baseline measurements, guard workload results, and one recorded gate decision for that candidate and configuration. |

### 6.2 Round and acceptance rules

1. Measure and profile the current baseline. After each accepted change, rerun profiling and rank candidates by estimated recoverable time and feasibility. Select one primary hypothesis for the round. Evidence from prior rounds remains available with its baseline identity.
2. Preserve matched measurement conditions for candidate and baseline. A deterministic gate uses configured sampling, minimum required improvement, maximum guard workload regression, and expected correctness results. A transient job failure can be retried. A complete but malformed or configuration-mismatched measurement fails with `invalid_measurement`. Post-merge measurement errors use the blocked route in rule 4. A correctness failure, insufficient improvement or guard regression above the limit rejects the candidate, preserves the baseline, and records the hypothesis outcome. Route to the next feasible hypothesis while budget remains.
3. Link the Root Cause PR and Optimization PR and await an authorized Optimization PR merge for the intended repository, target branch, and PR ID. Correlate validation to the candidate head. A changed PR head requires a fresh gate before its merge can advance the workflow. If the adapter confirms a merge of a head without an accepted gate, terminate with `unvalidated_merge` and preserve the last verified baseline. The merge adapter must resolve the actual merged commit. Deduplicate merge deliveries and advancement for the same run and merged commit.
4. Measure and validate the actual merged commit under the pinned configuration. Once that succeeds, promote it atomically to the current baseline. If post-merge verification is missing or fails, block the run for resolution and preserve the last verified baseline. A successful promotion carries the merged commit into the next profiling round. Record each accepted round's delta against both the preceding and initial baselines.
5. Exit with a machine-readable reason when the verified target is met, there are no credible candidates at or above the expected benefit threshold, the iteration or experiment budget is exhausted, or an operational blocker prevents safe continuation. Record remaining candidates and the evidence available at exit. A pre-existing verified baseline that already meets the target exits before starting an experiment.

### 6.2.1 Acceptance, promotion and stopping

Use finite positive measurements, the pinned aggregation rule and complete target and guard sets. Require at least one target. For each higher-is-better metric reverse both numerator signs in §6.1 and use ≥ for its goal. Evaluate a guard using its own direction, including when its target uses the other direction. Associate every sample set with a workload ID, measurement configuration, phase and actual measured commit. Reject substitutions across phases or commits even when values coincide. Apply a scalar threshold to every workload in its class. Record unrounded per-workload results. For decimal fixture inputs compare by exact cross multiplication to avoid rounding at a boundary.

| Decision | Inputs and pass condition | Action |
|---|---|---|
| Accept a candidate | Correctness passes, each target improves by at least the configured minimum relative to the current baseline, and each guard regresses by at most its limit | Proceed to PR creation or resume the existing pair |
| Promote a merge | Authorized merge of the validated tuple and a fresh execution of the same acceptance checks on the actual merge commit against the preceding baseline | Promote once and record deltas versus the preceding and initial baselines |
| Finish successfully | Every target on the verified baseline meets its absolute goal | Emit `target_met` before starting another experiment |

The absolute goal applies only to the last row. With a 3% minimum improvement, 100 → 76 µs passes acceptance with a 24% reduction. After promotion 76 µs still exceeds the 70 µs goal, so another round is warranted. The reverse case also matters. A candidate moving 71 → 70 µs improves by about 1.41% and fails the configured 3% rule. Changing this policy requires an explicit configuration decision. The reference multi-target policy requires improvement on every target even if some are already at goal.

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

**During revalidation.** Keep the original deadline and inbox active. Reconcile the PR before committing a replacement decision. When it already merged, persist the observation and emit `reconcile` to `wait_merge`. Check the pre-merge proof there, even when the new benchmark succeeded. If the PR closed, its base changed or its head changed again, also return to `wait_merge` via `reconcile` with the observation persisted. The wait processes that observation before sleeping. If the deadline has elapsed, emit `reconcile` and let the wait apply the inbox ordering in §3.1 before considering other state changes. A provider-confirmed merge observed directly by an adapter must be recorded in the same durable inbox with its own commit time. While still open on the tested tuple and before the deadline, a passing result emits `accepted_existing`. A rejection archives the pair as ineligible, clears active state and returns to profiling. Before creating another candidate confirm the target base still matches the current baseline. A drifted base at profiling blocks with `base_changed`.

Archive the pair on promotion. On any terminal exit with an open pair, expose its disposition and mark it ineligible for further advancement of this run. Later events are audit-only.

### 6.3 Adapters

Expose typed adapters for model invocation, source search and versioned reads, profiling and benchmark job execution, GitHub PR and merge handling, and result publication. Provide scripted adapters for the fixtures. Live adapters must expose the same contracts. Configure approved Wiki sources, profiler and benchmark jobs, repository, branch, and GitHub credentials through the host configuration. The runtime owns credential resolution and trusted job definitions. Evidence and model output remain data.

## 7. Importable reference definitions

Each named handler below is a registry entry. The JSON describes the target engine contract. The implementing agent must supply the registry, handlers and adapters to run it. Use the sections above as the handler's input and output contract. A registry entry supplies default field mappings and a role binding where applicable. The editor may narrow the mappings to compatible fields within the host policy. The runtime validates this on import and dispatch. State keys in `carry` are named artifact references or typed workflow fields. Branch outcomes are exact strings. Timeouts and retries for infrastructure failures are runtime settings. Apply the retry and domain-specific error precedence in §§3 and 6. Interpret `pull_request.state_changed` as a normalized adapter event.

### 7.1 Wiki evidence review

The final review produces typed findings. The source gate verifies adapter records. The review gate validates finding ownership, records dependency changes and supplies the outcome for release or rework. The verification step covers the initial evidence inventory and each subsequently submitted revision.

```json
{
  "schemaVersion": 2,
  "id": "wiki-evidence-review",
  "revision": 4,
  "registry": "reference@4",
  "entry": "review_loop",
  "nodes": {
    "review_loop": {
      "kind": "loop",
      "entry": "research",
      "maxIterations": 4,
      "carry": ["evidence", "sourceDecisions", "draft", "claimDecisions", "findings", "coverage", "progress"],
      "nodes": {
        "research": {
          "kind": "agent",
          "handler": "wiki.research",
          "role": "wiki.research",
          "skill": "wiki.research@1",
          "next": {
            "done": {"node": "source_review"}
          }
        },
        "source_review": {
          "kind": "agent",
          "handler": "wiki.source_review",
          "role": "wiki.source_review",
          "skill": "wiki.source_review@2",
          "next": {
            "done": {"node": "source_gate"}
          }
        },
        "source_gate": {
          "kind": "task",
          "handler": "wiki.source_gate",
          "next": {
            "usable": {"node": "write"},
            "need_evidence": {"repeat": "research"},
            "unresolved": {"exit": "unresolved_evidence"}
          }
        },
        "write": {
          "kind": "agent",
          "handler": "wiki.write",
          "role": "wiki.write",
          "skill": "wiki.write@2",
          "next": {
            "done": {"node": "final_review"}
          }
        },
        "final_review": {
          "kind": "agent",
          "handler": "wiki.final_review",
          "role": "wiki.final_review",
          "skill": "wiki.final_review@2",
          "next": {
            "done": {"node": "review_gate"}
          }
        },
        "review_gate": {
          "kind": "task",
          "handler": "wiki.review_gate",
          "next": {
            "approved": {"exit": "approved"},
            "need_evidence": {"repeat": "research"},
            "rewrite": {"repeat": "write"},
            "unresolved": {"exit": "unresolved_evidence"}
          }
        }
      },
      "next": {
        "approved": "result",
        "unresolved_evidence": "result",
        "budget_exhausted": "result"
      }
    },
    "result": {"kind": "end", "handler": "wiki.result"}
  }
}
```

### 7.2 Kernel performance optimization

The baseline profiler uses the current verified baseline. The analyst proposes plans, the selection task checks the retained inventory, and the implementation agent receives the chosen plan. The candidate gate consumes typed validation measurements. The PR handler stores both linked PR references. The wait handler resolves a confirmed PR state change or a timeout. The validation handler emits `accepted` for a passing new candidate, `accepted_existing` for a passing replacement head on an active pair and `reconcile` for a superseding observation or expired deadline during revalidation. The promotion step verifies the merged commit before updating the baseline.

```json
{
  "schemaVersion": 2,
  "id": "kernel-performance-optimization",
  "revision": 4,
  "registry": "reference@4",
  "entry": "optimization_loop",
  "nodes": {
    "optimization_loop": {
      "kind": "loop",
      "entry": "profile",
      "maxIterations": 4,
      "carry": ["initialBaseline", "currentBaseline", "hypotheses", "prHistory", "measurements", "activePr", "candidate", "validationHistory", "findings"],
      "nodes": {
        "profile": {
          "kind": "task",
          "handler": "perf.profile_baseline",
          "next": {
            "ready": {"node": "propose"},
            "target_met": {"exit": "target_met"},
            "budget_empty": {"exit": "experiment_budget_exhausted"},
            "base_changed": {"exit": "base_changed"}
          }
        },
        "propose": {
          "kind": "agent",
          "handler": "perf.propose",
          "role": "perf.propose",
          "skill": "perf.propose@1",
          "next": {
            "done": {"node": "select"}
          }
        },
        "select": {
          "kind": "task",
          "handler": "perf.select_plan",
          "next": {
            "selected": {"node": "experiment"},
            "no_candidate": {"exit": "no_candidate"}
          }
        },
        "experiment": {
          "kind": "agent",
          "handler": "perf.implement_plan",
          "role": "perf.implement",
          "skill": "perf.implement@1",
          "next": {
            "candidate": {"node": "validate"}
          }
        },
        "validate": {
          "kind": "task",
          "handler": "perf.validate_candidate",
          "next": {
            "accepted": {"node": "create_prs"},
            "rejected": {"repeat": "profile"},
            "accepted_existing": {"node": "wait_merge"},
            "reconcile": {"node": "wait_merge"}
          }
        },
        "create_prs": {
          "kind": "task",
          "handler": "perf.create_linked_prs",
          "next": {
            "ready": {"node": "wait_merge"}
          }
        },
        "wait_merge": {
          "kind": "wait",
          "handler": "perf.wait_for_merge",
          "config": {"event": "pull_request.state_changed", "correlateBy": ["providerAccount", "repositoryId", "optimizationPrId"], "timeoutSeconds": 86400},
          "next": {
            "merged": {"node": "promote"},
            "unvalidated": {"exit": "unvalidated_merge"},
            "timeout": {"exit": "merge_timeout"},
            "head_changed": {"repeat": "validate"},
            "base_changed": {"exit": "base_changed"},
            "closed": {"exit": "pr_closed"}
          }
        },
        "promote": {
          "kind": "task",
          "handler": "perf.verify_and_promote",
          "next": {
            "continue": {"repeat": "profile"},
            "target_met": {"exit": "target_met"},
            "blocked": {"exit": "post_merge_verification_failed"}
          }
        }
      },
      "next": {
        "target_met": "result",
        "no_candidate": "result",
        "merge_timeout": "result",
        "unvalidated_merge": "result",
        "post_merge_verification_failed": "result",
        "budget_exhausted": "result",
        "experiment_budget_exhausted": "result",
        "base_changed": "result",
        "pr_closed": "result"
      }
    },
    "result": {"kind": "end", "handler": "perf.result"}
  }
}
```

### 7.3 Terminal status mapping

| Workflow | Exit reason | Run status |
|---|---|---|
| Wiki | `approved` | `completed` |
| Wiki | `unresolved_evidence` or `budget_exhausted` | `partial` |
| Performance | `target_met` | `completed` |
| Either | `effect_unknown` | `blocked` |
| Performance | `base_changed` or `pr_closed` | `blocked` |
| Performance | `no_candidate`, `experiment_budget_exhausted` or `budget_exhausted` | `partial` |
| Performance | `merge_timeout`, `unvalidated_merge`, or `post_merge_verification_failed` | `blocked` |
| Either | `invalid_output`, `invalid_measurement`, `tool_limit`, `access_denied` or `retry_exhausted` | `failed` unless a more specific blocked route applies |

## 8. Reproducible acceptance tests

Use scripted models, a versioned local source store, a fake benchmark runner, a fake GitHub adapter, and a controllable clock. Assert on persisted state, external side effects, and the actual input received by each role. Provide seeded fixture start controls in the UI and an automated command that runs the same fixtures through the executor.

### 8.1 Wiki fixture

Ask “Does kernel K support Windows in release R2, and did Windows CI verify it in R2?” Set the critical questions to `Q1` for Windows support and `Q2` for CI verification. Limit source access to `wiki/`. For each fixture excerpt use the exact quoted text without the quotation marks. Set the locator to the full UTF-8 byte range of that text in the versioned source record. Use scope IDs `R1` and `R2`. The source adapter records independent reads and searches for Q1 and Q2. A single read of the same source revision can support two citations within the same review attempt. Treat the reviewed source summary as authoritative for the initial fixture snapshot until the correction appears. Start with only the following two source records.

| Source | Fixture contents |
|---|---|
| `wiki/release-summary@1` | Scope R2. “Kernel K is enabled on Windows. The Windows CI kernel K suite passed for R2.” |
| `wiki/r1-ci@1` | Scope R1. “The Windows CI kernel K suite passed for R1.” |

1. Script Researcher to submit `E12@1` from the release summary and `E13@1` from the R1 log. Source Reviewer checks both, approves their respective scopes, and records its independent search. Writer produces `C7` for support and `C9` for the CI result, both citing `E12@1`.
2. Before Final Reviewer reads the original, add `wiki/release-summary@2` with the text “Kernel K is enabled on Windows for R2. The original CI statement referred to R1.” Add `wiki/r2-ci@1` with the text “The Windows CI kernel K suite passed for R2 on the release build.” Script Final Reviewer to return `SOURCE_STALE` for `E12@1`. The review gate must invalidate that revision, reopen both claims, and resume at Researcher.
3. Script Researcher to submit `E12@2` from the corrected release summary and `E14@1` from the R2 log. Source Reviewer checks both before Writer receives them. Writer updates `C7` to cite `E12@2` and `C9` to cite `E14@1`. Final Reviewer approves the current claims. Assert that the run ends at iteration 2 with `approved` and cites only the current supporting revisions.
4. Inject a stale approval for iteration 1 after step 2. It must not close the findings or publish the old draft. In a separate variant, withhold the R2 log, keep Q2 recoverable through two further scheduled searches, and return unchanged search results twice. Assert a partial answer that identifies R2 CI verification as unresolved. In another variant, inject a scope overreach into a draft with sufficient approved evidence and assert that the next node is Writer.

### 8.2 Performance fixture

Use a synthetic device and a fixed workload configuration with one target and one guard workload. Set the target to median latency at or below 70 µs, minimum accepted improvement to 3% versus the current target baseline, and maximum guard regression to 2%. Compare the median of three samples per workload per commit. Set the guard samples to `[200, 200, 200]` throughout the successful fixture and make all correctness checks pass. Use provider account `fake-acct`, stable repository ID `repo-1`, display name `fixture/kernel`, branch `main`, device `fake-gpu-0`, configuration `cfg-1`, target `T` and guard `G`. Keep separate measurement records for candidate and merge even when values coincide.

| Iteration | Current baseline | Fixture profiler signal | Optimization PR | Accepted candidate and verified merge samples | Expected transition |
|---|---|---|---|---|---|
| 1 | `b0`, samples `[99, 100, 101]` µs | Register spill | `opt-1`, merge `m1` | `[75, 76, 77]` µs | Promote `m1`, return to profiling |
| 2 | `m1`, median 76 µs | Synchronization wait | `opt-2`, merge `m2` | `[68, 69, 70]` µs | Promote `m2`, exit with `target_met` |

At `b0` supply feasible plans `spill` (24% predicted, 24 µs recoverable) and `sync` (5%, 5 µs). At `m1` remove `spill` and supply a fresh `sync` estimate (9%, 7 µs). Use root cause IDs `rc-1`, `rc-2`, candidate heads `h1`, `h2` and provider check/merge sequence pairs `(10,11)` and `(20,21)`. All fixture merges use the expected base and authorization unless a test explicitly overrides them. For the rejection variant submit an empty supplemental proposal list on the second pass unless a test explicitly overrides it. The selector must still choose `sync` on `b0`. Stop that assertion at the second reservation.

Assert exactly two linked PR pairs and exactly two baseline promotions. Pause after the first PR pair, restart the executor, and deliver the first merge event twice. Assert that iteration 2 starts once and profiles `m1`. End at 69 µs and report a 31% latency reduction against `b0`. In a separate variant, give the first candidate a median of 99 µs. A fixture override expressed as a single value v means samples [v, v, v]. Assert that the gate rejects it, creates no Optimization PR for it, preserves `b0`, and skips the rejected hypothesis when choosing the next experiment.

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

### 8.4 Additional regression cases

| ID | Setup and action | Required assertion |
|---|---|---|
| CFG-01 | Omit the optional Writer style guide from an explicit input map, move a node, export the project, re-import and restart | Binding, layout and pinned release survive. Reject a missing required input or unauthorized role before dispatch. |
| WIKI-01 | Withhold the R2 log in §8.1 | Iteration 2 approves C7 alone. Research in iterations 3 and 4 produces two unchanged comparisons. Return partial with C7 and its current citation, CI unresolved and no C9 assertion. |
| WIKI-02 | Delay the §8.1 step 2 source change until after favorable review of both claims citing E12@1 and before sealing | Reopen C7 and C9. Release neither stale claim. A late approval cannot undo invalidation. |
| WIKI-03 | Return both a stale-source issue and an overreach on independent claims | Research runs first. Preserve the writing finding until a current review resolves it. |
| PERF-01 | Replace open head h1 with h1b, validate h1b successfully and merge h1b with the first-round samples and a 76 µs goal | Trace includes wait → validate → wait → promote. One pair, one experiment slot, two iterations, one promotion, original deadline. |
| PERF-02 | Baseline 100, candidate 97, guard 200 → 204, then repeat with guard 205 | First passes exactly at both limits. Second rejects. If only the merged guard is 205, block promotion. |
| PERF-03 | Start at 70 µs, then separately start at 100 with one slot and a rejected candidate | First completes with zero experiments. Second exits partial on budget with baseline unchanged. |
| REC-01 | Crash after root cause PR creation and before its ID is acknowledged | Recover by intent key, then create the missing optimization PR once. Ambiguous provider state blocks further writes. |
| REC-02 | Two workers process a duplicate merge at the deadline | One committed advancement. Persist the eligible event before timeout at the same timestamp. A delivery first recorded after timeout cannot reopen the run. |
| ISO-04 | Run two simultaneous workflows under the same role and inject a private marker in only one | No cross-run marker in assembled inputs, memory, artifact reads or ordinary UI logs. |

### 8.5 Trace oracle

Use a virtual clock and fixed fixture IDs. Compare persisted transitions to a checked-in expected trace independent of the executor. Each row records iteration, node path, outcome, destination and relevant evidence, draft, PR, baseline or measurement IDs. Compare ordered accepted transitions separately from retry attempts and ignored events. Normalize only generated IDs and wall-clock timestamps. Fail the test at the first divergent field and print the expected and actual values.

- Wiki success follows `research → source_review → source_gate → write → final_review → review_gate` twice. Gate outcomes are `usable / need_evidence` then `usable / approved`. Assert the exact claim-to-revision mapping in §8.1.
- Performance success follows `profile → propose → select → experiment → validate → create_prs → wait_merge → promote` twice. Expect `done` at `propose`, `selected` at `select` and `candidate` at `experiment`. Assert one reservation per selected plan. Promotion emits `continue` then `target_met`. Verify the baseline sequence b0 → m1 → m2 and two distinct pairs. Each successful graph then executes its result handler once.
- Demonstrate graph-driven execution by editing the performance target to 76 µs in the run inputs and setting the loop limit to one in the editor. The first promotion must complete successfully. With the original 70 µs target and that same limit, return partial at m1.

### 8.6 Authoring and boundary tests

**CFG-02 · Prove that routing comes from the canvas.** Register test-only deterministic handlers `test.add_one`, `test.add_two`, `test.compare` and `test.result` before starting the test. The add handlers read and write the same integer `state.count` and emit `done`. The comparator emits `below` when count is below `input.limit`, otherwise `reached`. The result returns the count. Build the graph through the normal editor without an existing template. Set `maxIterations = 3`, carry `count`, seed count to 0 and use limit 6.

| Node | On completion |
|---|---|
| A, add one, entry | `done` → B |
| B, add two | `done` → C |
| C, compare | `below` → repeat at A, `reached` → exit `complete` |
| End | Map `complete` to completed and `budget_exhausted` to partial |

Run revision one and expect `A B C / A B C` with final count 6. Change only the repeat destination from A to B and save a second revision. Expect `A B C / B C / B C` with final count 7. Replay revision one and expect 6. Use identical handlers and executor binaries. Assert the persisted node paths, carry values and immutable revisions.

| ID | Stimulus | Expected result |
|---|---|---|
| CFG-03 | Remove `activePr` from carry, then independently attempt to connect an unvalidated candidate directly to PR creation | Show an import error at the missing carry or grant. Direct calls without the grant also fail. |
| WIKI-04 | Supply only C7 with a valid approval and omit Q2 from the answer | Block full release. Return C7, its citation and unresolved Q2 at the search limit. Include the reviewer’s explicit unresolved Q2 judgment. |
| WIKI-05 | Return the same evidence under generated IDs on each search | The unchanged counter still reaches two. Omit a source decision in a separate run and expect `invalid_output` before Writer. |
| PERF-04 | Separately test 100 → 76 and 71 → 70 with goal 70 and 3% minimum | First passes the candidate gate and continues after merge. Second rejects, leaves 71 current and creates no pair. |
| PERF-05 | Switch to h1b, merge at provider sequence 12 during revalidation, record a passing check at 13, deliver the merge notification last | Reconcile before advancing. Block as `unvalidated_merge`, retain b0 and record zero promotions. |
| PERF-06 | Switch h1 to h1b. While validating h1b, change to h1c on the same base | Emit `reconcile`, then `head_changed`. Validate h1c in iteration 3. Keep one pair, one experiment reservation and the initial deadline. |
| PERF-07 | Higher-is-better throughput, baseline 100, candidate 103, goal 110, guard 200 → 196 | Accept exactly 3% improvement and 2% guard regression. Continue after promotion. |
| PERF-08 | Replace h1 with h1b, reject h1b while the pair is open on b0, then advance the branch before profiling | `head_changed` repeats at validation in iteration 2. `rejected` repeats at profiling in iteration 3. Block as `base_changed` with one slot spent, no promotion and b0 preserved. |
| ISO-05 | Authorize two distinct test Skills on separate nodes under the same role. Seed a marker in the first binding and request its private artifacts from the second | Deny the read. The marker is absent from the second node's actual prompt, memory, retrieval results, tool definitions and logs. |
| REC-03 | Crash after the answer is sealed and before the result handler finishes. Change a source and restart | Render the original snapshot with the recorded observation time once. A fresh run must observe the new source. |

### 8.7 Tests for the revised contracts

| ID | Stimulus | Expected result |
|---|---|---|
| PERF-09 | On b0 reject spill at 99 µs. On the next pass the analyst supplies no additional plans. | Select retained sync. Reserve exactly two slots across both rounds. Replaying the second selection keeps the total at two. |
| PERF-10 | Reject spill and sync at 99 µs each on b0. In passes 2 and 3 propose only a renamed copy of spill with the original transformation, locations and parameters. | Skip the alias both times. After both measured rejections exit `partial / no_candidate` with two reservations and the recorded reasons. |
| PERF-11 | Retarget opt-1 from main to release with the same repository ID. Repeat from a clean run with an already merged retargeted PR. | Match the same wait. The open case blocks with `base_changed`, the merged case with `unvalidated_merge`. Neither times out or promotes. |
| PERF-12 | Throughput target 100 → 105, goal 110. Separate latency guard 200 → 206 at a 2% limit. | Target improves 5%. Guard regresses 3%. Reject the candidate. If only the actual merge has that regression, block promotion. |
| PERF-13 | Replay candidate measurement IDs as the post-merge samples even though the values match the expected merge. | Block as `post_merge_verification_failed`. Keep the prior baseline. |
| WIKI-06 | Submit an approval with only a Researcher read record. Separately reuse the Source Reviewer's record from the prior iteration. | Both fail with `invalid_output` before Writer. Correct independent reads for the current batch pass. |
| ISO-06 | Place a unique marker in the Source Reviewer's private rationale and search query. Then attempt to supply that marker as an unauthorized scope ID. | Exclude private text from Writer input. Reject the unauthorized scope ID before dispatch. Preserve the source quotation exactly. |
| WIKI-07 | In a separate fixture C7 cites E12, C9 cites E14 and depends on C7, and C11 cites E15 and depends on C9. C20 cites E20 and is independent. Invalidate only E12 at the last gate with no repeat left. | Reopen C7, C9 and C11. Release only C20 and its citation. Mark questions covered solely by the other claims unresolved. A cycle in the draft fails with `invalid_output`. |
| ENG-08 | Remap the Wiki `unresolved` edge to the `approved` exit while keeping the graph structurally valid. | Reject the invalid terminal binding. A direct attempt to seal as approved with an uncovered question must also fail. |

For WIKI-07 use four distinct question IDs Q7, Q9, Q11 and Q20. Seed approved revision 1 of each corresponding evidence item, with separate source records. Use one iteration and change E12’s source to revision 2 after the review response. Keep the gap recoverable so the requested repeat becomes `budget_exhausted`.

## 9. Definition of done

From a fresh checkout, a reviewer can follow the README, open the editor, import the two definitions, launch both fixtures, inspect their iteration traces, and run the complete acceptance suite. The Wiki fixture shows an evidence defect returning to Researcher and invalidating both dependent claims. The performance fixture shows two rounds driven by measured results and confirmed merges. The same engine creates both traces from graph definitions. Also demonstrate the author-created graph in CFG-02. Provide live-adapter configuration instructions and clearly label all synthetic data. Report the exact commands, per-case results, first divergent transition for any failure and separately list unverified live integrations. A graph parser or scripted outcome walk alone cannot satisfy runtime acceptance.

For a visual reference, see the public n8n examples for [conditional looping](https://n8n.io/workflows/1130-add-a-check-condition-for-a-loop-in-n8n/) and [waiting for an external event](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.wait/). The Loop and Wait semantics specified in this document govern this implementation.
