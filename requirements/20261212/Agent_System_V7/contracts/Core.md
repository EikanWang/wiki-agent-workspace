# Execution, bindings and isolation · Common engine

[Module guide](../START_HERE.md) · [Section map and version rules](Shared.md)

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

The [Wiki definition in §7.1](Wiki.md) and [performance definition in §7.2](Performance.md) are canonical schema 2 imports. Use a closed, validated schema for this format and for the node payloads.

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

### 6.3 Adapters

Expose typed adapters for model invocation, source search and versioned reads, profiling and benchmark job execution, GitHub PR and merge handling, and result publication. Provide scripted adapters for the fixtures. Live adapters must expose the same contracts. Configure approved Wiki sources, profiler and benchmark jobs, repository, branch, and GitHub credentials through the host configuration. The runtime owns credential resolution and trusted job definitions. Evidence and model output remain data.

## 7. Importable reference definitions

Each handler in the two linked reference definitions is a registry entry. The JSON describes the target engine contract. The implementing agent must supply the registry, handlers and adapters to run it. Use the registry tables in §2 and the domain contracts in [§5](Wiki.md) and [§6](Performance.md) for handler inputs and outputs. A registry entry supplies default field mappings and a role binding where applicable. The editor may narrow the mappings to compatible fields within the host policy. The runtime validates this on import and dispatch. State keys in `carry` are named artifact references or typed workflow fields. Branch outcomes are exact strings. Timeouts and retries for infrastructure failures are runtime settings. Apply the retry and domain-specific error precedence in §§3 and 6. Interpret `pull_request.state_changed` as a normalized adapter event.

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
