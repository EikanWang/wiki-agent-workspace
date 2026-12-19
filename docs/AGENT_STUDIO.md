# Agent Studio

Agent Studio is a local visual designer, runtime and debugger for typed agent workflows, built into Wiki Agent
Workspace as its own activity ("Agent Studio" in the activity bar). It implements milestone MS1 of the Agent Studio
V15.4 handoff on WAW's own workflow engine (`backend/app/workflows`, the native schema-4 runtime) and canvas
(`NativeCanvas`). How each part reuses WAW is in [studio/ms1/REUSE.md](studio/ms1/REUSE.md); the MS1 evidence is in
[studio/ms1/](studio/ms1/).

The section picker separates **Projects** from four shared sections. **Teams**, **Workflows**, **Skill packages**
and **Component library** use existing records and settings, shared by every workspace.
Opening a caller, bound Skill or draft stays in Studio. Use **Projects → Library** for the selected project's
components. Switching sections keeps the project and shared workflow working copies in place.

The Workflows canvas palette always has an **Agents** category: **＋ New Agent**, **Existing Agent** and **Agent
from Library…**. An Agent placed this way is configured in the inspector (name, role, instructions, model, Skill,
the read-only source tools and collections it opts into, typed ports, outcomes) and stored in the workflow's own `agents` map. It's validated, pinned and run live by the
workflow engine, and nothing has to be created or frozen first. See
[WORKFLOWS.md](WORKFLOWS.md#agents-placed-in-a-workflow) and the
[user guide](USER_GUIDE.md#agents-placed-in-a-workflow-the-agent-stencil). In a Project's Designer the category
lists the Agent handlers of the graph's release, and **＋ New Agent** makes a reusable Agent component of the
project in one step (`studio/quickagent.py`, `POST /stores/{store}/projects/{project}/agents`): revision 1 of a new
Agent (`Agent`, `Agent 2`, …) with one Text output `result` written by `done`, the project's shared **Local test
model** (the deterministic `provider.expr@1`, made once and reused) and a Skill of its own (`<name> skill`, package
`agent-<id>`) generated from its ports. The request may give `name`, `interface`, `instructions` and `liveModel`
`{provider, model[, variant]}` for that first revision instead (the Designer's [discussion](#designer-discussion) creates designed Agents so). The node is placed with handler `agent.<revision>` (inside the selected Loop
when one is) and its inspector opens. **Apply** there (`POST /stores/{store}/agents/{definition}/apply`, with the
`baseRevision` it edits: a newer one is a `stale_revision` conflict) freezes the next revision from the name,
instructions, ports, outcomes, Model and Skill; an Agent that binds its generated Skill gets it regenerated from the
new ports. The workflow's nodes of the edited revision are re-pinned in the draft (one Undo). Each node gets the
handler's `role` and `skill` ids, which the check requires, and its `in` / `out` / `next` are reconciled with the
new ports, nested scopes included. A wire that still fits is kept; a reader of a removed output is reported. A node
id derived from the Agent's name follows a rename. Apply refuses with a 409 when the Agent has an unsaved draft
(`agent_draft`), when its generated Skill was changed by hand (`skill_modified`) and when that Skill has an unsaved
draft (`skill_draft`). What `quickagent.py` freezes carries a `note` on the revision (`quickagent:model`,
`quickagent:live-model`, `quickagent:skill:<agent>`). It reuses a Model or Skill only while the latest revision is
still its own, unarchived and without an unsaved draft. A Model that merely has the name is never adopted.
`GET /stores/{store}/agents/{definition}` reports `draft` and `liveModel`. A failed request creates and places
nothing. Apply checks its fields before it makes anything (`service.interface_problems`, `quickagent._check_fields`).
The interface must be a map; inputs and outputs must map names to known types (`required` true or false); each
outcome must list declared output names. Instructions must be text, and `model` / `skill` revision ids. Any other
value is a 422 `invalid` with a diagnostic at its field (`interface`, `interface.outcomes.done`,
`interface.inputs.q.required`, …). No Model, Skill or revision is created, and the Skill generators never iterate a
value of the wrong shape.

**Older pins.** The palette (`GET /stores/{store}/projects/{project}/palette`) offers each Agent's latest revision
(`latest`). With `?agents=<rev>,<rev>` it also realises those exact older revisions of the project's visible Agents,
at most 200. The Designer asks for every `agent.<rev>` its graph pins (`agentPins`) when it loads, after Apply (with
the one Apply returned), and whenever the graph gains a pin the palette lacks (an Undo). So a workflow that still
pins r1 after another workflow's Apply froze r2 shows r1's own ports, validates without `unknown_handler` /
`bad_binding`, freezes and runs. An Undo after Apply restores a pin that works. The Agents category lists only the
`latest` ones. Content identical to an existing revision is that revision, so Apply may return one (with
`created: false`). An earlier one is pinned like a new one while the Agent's latest stays: its inspector shows an
older pin. The revision applied over keeps its pin, the draft gains no undo step, and the inspector reads it again
(a rename).

**Live Models.** Apply with `liveModel: {provider, model[, variant]}` binds a Model of `provider.host-cli@1` (core
pack, `impls/hostcli.py`; settings `provider`, `model`, `timeoutSeconds`, `maxOutputChars`, validated against the
`agent-cli` adapter contract). It calls one of the host's agent CLIs through `workflows/native/hostmodel.py`. Each
call is a new CLI session started in an empty scratch folder. It gets the full request (role title, instructions,
Skill text, typed inputs, outcome and output schema).
- **Reasoning level:** the `model` setting may end in `#level` (`anthropic/claude-sonnet-4#high`; `#high` alone is
  the provider's default model at that level). The level is letters, digits, `-` and `_`, at most 40 characters and
  not starting with `-` (`hostcli.split_model`; another is an `invalid_setting` at Apply and in Model validation).
  Each call passes it to the CLI as the session's reasoning level (OpenCode `--model …#level` or `--variant`, Codex
  `model_reasoning_effort`). As everywhere else a level is chosen, it is not checked against the levels the provider
  lists: a provider that lacks it answers at its own default level or fails the call. `liveModel` may also give
  `variant`, which replaces a level written in `model` (`{provider: "codex", model: "gpt-5", variant: "high"}` stores
  `gpt-5#high`). The made Model's name carries the level (`Live codex gpt-5 high`), and
  `GET …/agents/{definition}` reports it inside `liveModel.model`.
- **Workflow tools:** the workflow offers none. No Tool, Source or Toolbox of the Agent reaches the CLI.
- **The CLI's own behaviour:** what the CLI does in its session is up to the provider and its configuration on this
  host, not Studio. That covers its built-in tools, files outside the folder and the network. The host asks Codex
  for its read-only sandbox and Antigravity for plan mode. It adds no restriction for OpenCode, which applies its own
  configured permissions. `GET /stores/{store}/live` reports this per provider (`behaviour`).
- **Agents that edit files:** an Agent body with `workspace: "write"` (default `read`, stored as no key; Apply,
  ＋ New Agent and the inspector's **Edits files in its Task Force workspace** set it; another value is
  `invalid_workspace`) is the one exception. In a Task Force attempt its turns start in the attempt's workspace
  without the read-only request (`_read_only`). They get the workspace and, for a Git worktree, the repository's common
  Git folder as writable roots (`force_runner.writable_roots`; Codex `sandbox_workspace_write.writable_roots` under
  its configured sandbox), so it can commit. Outside a Task Force, and for every other Agent, turns stay read-only.
  The setting is part of the frozen role (`NativeRole.writes`) and of the request (`workspace`).
- **Replies:** the reply must be one envelope: a text `outcome` and an object `data` (`{}` when the outcome writes no
  output), nothing else. Anything else is refused with the reason (`impls.RefusedReply`; the call is recorded
  `invalid`, `malformed_reply: …`). The runtime then asks again with that reason, up to its output retries. A missing
  or non-object `data` is never read as `{}`.
- **Time limit:** one call may take the Model's `timeoutSeconds` (10..3600, default 300; an Engineering ready-made
  team's Model: 3500 unless chosen otherwise) and 30 s more (`HostCliProvider.call_seconds`). The Agent's step may
  take as long as the reply and its one re-ask (`runtime.attempt_limit`: 660 s with the default, 7,060 s at 3500 s),
  when that is longer than the run's attempt timeout. A slower step is retried like any other late attempt.

It's an explicit opt-in per Agent; nothing global changes. The host's settings decide:
- `[workflows] live_models` must be on, and the provider must be enabled. Otherwise Apply refuses (`live_off`,
  `provider_unavailable`), as do launch (`runs.live_problems`) and the call itself (`Fail`).
- `GET /stores/{store}/live` reports whether live is on and which providers are enabled.
- The local owner can change the host-wide setting in **Runs & history → Launch → Live model calls**
  (`POST /live {"live": true}` or `false`). Restart restores the configured default. A Studio principal token
  cannot change this setting.
- It isn't a test double, so test faults never act on it. **Agent from Library…** stays off there: a Project's reusable Agents are its own
components.

**Teams** uses the existing team list, templates, editor, providers and storage. **Deploy & runs**
starts a task with the saved team or opens a previous run, including a wiki discussion answer. You
can follow, approve or stop the same run. Its graph and steps use the snapshot taken at launch, even after
the design changes. See the [user guide](USER_GUIDE.md#deploying-and-following-a-run) for execution and history.

The store and runtime described below apply to Projects. Project agents run on deterministic local provider
implementations unless an author binds a live Model (`provider.host-cli@1`, above); source collections and run records live in the store file.

## Task Forces

[Using Task Forces](USER_GUIDE.md#task-forces) walks through a three-engineer team. The feature uses the selected
project's own frozen workflows and roles. Migration `013_task_forces.sql` adds the [four ledger tables](SCHEMA.md#force_catalog).
The existing shared Teams and Workflows editors keep their own definitions and execution behavior.

All endpoints are under `/api/v1/studio/stores/{store}/projects/{project}/task-forces`. They require the signed-in
local owner and the corresponding project capabilities. Writes need the normal CSRF protection and a `requestId`.
Reuse that id with the same body after an interrupted request. A mission replay reads its current progress.

| Endpoint | Operation |
|---|---|
| `GET` / `POST` at the base | Read the catalog or replace `templates`, `forces` and `roleResources` using the `generation` just read. A stale edit or launch is refused. |
| `POST /starter` | Add an example to the current `generation`; optional `liveModel` selects a configured provider and model, and optionally its reasoning level (`variant`, see Live Models above). |
| `GET /ideas` | Agent CLI availability, provider choices and project conversation summaries. |
| `POST /ideas` | Start a conversation with `{forceId, generation, provider, model, variant}`. |
| `GET /ideas/{id}` | Read the conversation, its `version`, messages, mission drafts and links to launched missions. |
| `POST /ideas/{id}` | Send `version` and `action`. `discuss` and `plan` use `generation` and `text` (optional for planning after discussion). `save` takes a `draft` id, `objective` and `tasks`; `launch` takes a `draft` id. `delete` removes the conversation and its drafts, retaining launched missions. |
| `GET /missions` | Project mission history, newest first. |
| `POST /missions` | Launch `{forceId, generation, objective, tasks?}`. An initial task list skips planning. |
| `GET /missions/{id}` | Frozen team, task graph, manager and worker attempts, events, status and result. `run` links an attempt to its Studio workflow. |
| `POST /missions/{id}` | `action`: `pause`, `resume`, `cancel`, `add`, `retry`, `revise`, `accept`, `cancelTask`, `message`, `replan` or `summarize`. Use `tasks` for additions, `task` for a task id, `note` for feedback and `worker` for reassignment. |
| `GET` / `POST /insights` | Read project history and guidance or `add`, `edit` or `remove` a lesson. An addition includes `mission`, `body` and optionally `enabled`. Edits and removals identify the `lesson`. |

**Team workflows.** The force's optional `orchestration` is `manager` (default), `workflow` or `hybrid`.
Reporting lines remain independent. For either structured mode include `stages` in the force, for example:

```json
{"orchestration":"workflow","stages":[
  {"id":"write","title":"Prepare a draft","pool":"eng","criteria":"Include examples",
   "output":"Draft text","dependsOn":[]},
  {"id":"check","title":"Check the examples","pool":"qa","criteria":"All examples run",
   "input":"Draft text","evidence":"Example results","approval":true,"retries":1,
   "rework":"write","dependsOn":["write"]}
]}
```

Stage ids follow task id rules. `dependsOn` lists prerequisite stage ids in an acyclic graph of at most 32
stages within `maxTasks`. Each stage selects a pool and optionally a `worker` and `target` of that pool.
For multiple targets, choose one on the stage or, in hybrid mode, in each task. `input`, `output` and
`evidence` describe text handoffs (up to 1,000 characters each). Workers report required evidence on a
nonempty `Evidence: ...` line. `approval` requires a human decision even when force-wide review is off.
`retries` defaults to zero and must be below `maxAttempts`. A completed worker reply can request a return
to the configured `rework` ancestor with a separate `REWORK: reason` line. Use a linear segment with one
task per stage. Retry and rework attempts count against the same per-task limit.

Launch `workflow` with only the objective, force id, generation and request id. Each task has the id of
its stage. For `hybrid`, a manager plan, manual list or idea draft must include `stage` on each task and
cover every stage. The scheduler adds dependencies on all tasks in each direct prerequisite stage. A plan
can add ordering within a stage. It cannot override a stage assignment. The launch snapshot preserves
these rules. Structured missions do not support individual task cancellation, task additions or manager
updates. The manager summarizes only after every task is accepted. Manager-driven missions retain the
original action set and plan format.

**Resource inheritance.** `roleResources` maps a frozen role revision id to a list of resources. Omission on
save preserves existing defaults. Each template's `resources` and each pool's `slotResources["1"]` (one-based)
can remove inherited ids with `remove` and append resources with `add`, in that order. The template used by
the slot determines the role. A manager uses its template's defaults and overrides.

Each resource has `id`, `name`, `kind` (`machine`, `docs`, `knowledge`, `hardware` or `other`) and optional
`description` and `reference`. To request execution on an existing machine, set `machine` to its registered name.
To include text from a project Source, set `source` to a revision id from the catalog's `sources` and `path`
to a relative file name. For example, a slot can use `{"remove":["default-host"],"add":[{"id":"build-host",
"kind":"machine","name":"Build server","machine":"builder"}]}`. References alone trigger no reads or routing.
At dispatch, a resource selecting the workflow's assigned machine retains its `envScript`, `workDir` and
`timeoutSeconds`. A different target gets the defaults for a new assignment. Each run freezes those settings.

The discussion and manager prompts group worker slots by resource names, kinds and capabilities. Long lists
can shorten the descriptions of these groups. Workers receive their own assignments at dispatch, including
up to four selected files (first 4,000 characters each). A retry reads the files again. The Board shows the
launch snapshot under **Team**; the run's saved input contains the text supplied to that attempt.

A local worker pool can define up to 16 `targets` (64 across the force), for example
`[{"id":"core","repo":"/project/core","revision":"main"},{"id":"ui","repo":"/project/ui"}]`.
The server resolves `revision` (default `HEAD`) to `commit` in the mission snapshot. In a task spec, use
`"target":"core"` to select a pool entry by ID. A single entry is implicit. A pool with multiple entries
requires an explicit choice. This applies to manual graphs, idea drafts, manager plans and added tasks. Targeted
tasks use a local worktree on `waw-force/<mission>/<task>` and can be reassigned within their original pool.
The template continues to determine role, workflow and resources. The selected target determines the checkout.

Migration `015_force_ideas.sql` adds saved conversations. A `plan` replaces unlaunched drafts after validation.
Each launch records its mission id on the draft in the same transaction. On a version conflict read the thread
again before making another change. A changed task force catalog requires a fresh plan.

For `accept` and `revise`, send `expectedAttempt` with the id of the attempt you reviewed. `retry` and `cancelTask`
also support this check (use `null` if the task has never started). If a new attempt has replaced it, the server
returns `409 stale_attempt`. Reload the mission and review the new result before deciding.

**Manager replies.** The manager's workflow gets a Text brief beginning with `TASK FORCE PHASE: plan`,
`TASK FORCE PHASE: update` or `TASK FORCE PHASE: summary` on its own line. It includes instructions, objective,
pool ids, slot overrides and limits. It must return the plan **as text** through the workflow End. Example for a pool with
id `eng` and one named `qa`:

```json
{"tasks":[
  {"id":"api","title":"Implement the API","pool":"eng","dependsOn":[],"criteria":"Include a request example"},
  {"id":"ui","title":"Build the editor","pool":"eng","worker":"eng:2","dependsOn":[],"criteria":"Keyboard accessible"},
  {"id":"check","title":"Verify integration","pool":"qa","dependsOn":["api","ui"],"criteria":"Report the test results"}
]}
```

The scheduler assigns an available slot when `worker` is omitted. The manager can return an update such as
`{"tasks":[],"actions":[{"action":"retry","task":"api","worker":"eng:3","note":"Check the fixture first"}]}`.
Use an empty `worker` on a retry or revision for automatic placement. The scheduler validates the whole update
against the board the manager reviewed before committing any changes. The summary phase takes a plain text
answer. These are values inside the workflow; the live provider still follows the Agent's regular typed output
contract. A template passes its Role title and instructions through the task input. It does not rewrite the
called workflow's agents or authorize additional tools.

**Worker workflows.** A template's workflow takes one Text input (`task`, `question` or `objective`, and optionally
`evidence`) and ends at a `core.text-end@1`, a document End or a `core.text-loop-end@1` (`release.TEXT_ENDS`). The
Text Loop End takes `text`, the Loop's `reason` and a `statusByReason` StatusMap, so a Loop whose rounds run out
can end `partial`. Any terminal status other than `completed` fails the attempt. The error says why the run ended:
the message of its failure, which names the step (`the run ended failed: Work: the attempt took 700 s (limit 660 s)
(after 2 retries)`), else its error code or exit reason. If the run returned a text answer anyway, its first 3,000
characters follow the error (`force_runner.outcome`). The next attempt's brief shows the latest earlier error up
to 3,200 characters (older ones 800), so a retry, rework or manager update sees the open comments.
`core.text-append@1` (`text`, `more` → `text`: the two joined by a blank line, an empty part left out)
builds such a history in a Loop slot. The starter's **Engineer with review loop** (`force_starter.loop_graph`)
shows the pattern: up to three rounds of an engineer Agent with `workspace: "write"` and a read-only reviewer
(`comments`, `approved`). Approval exits `approved` → `completed`; `budget_exhausted` → `partial` with the last
report and its open comments.

Each assignment gets a fresh workflow run. The launch budget applies to that run's activation tree, including
child workflows. The force separately bounds worker concurrency, tasks and attempts. A retry gets its own run
and retains the earlier attempt's history. A crash between `run_meta` reservation and the next mission update
is reconciled by `force_dispatch.attempt_id`. Recovery uses the engine's normal checkpoints. External effects
have the same recovery constraints as any Studio workflow.

## Stores

A store is one SQLite file, `<state_dir>/agent-studio/<store>.sqlite3` (tables: [SCHEMA.md](SCHEMA.md#agent-studio-stores)).
Stores are independent: separate projects, catalogs, principals, runs and evidence. The UI calls a store a
*workspace* (the store named `default` is shown as **Personal**) and keeps store, database and schema details under
**Settings → Advanced**. Its workspace picker lists every store and is hidden while there is only one; the default
store is `[studio] store` / `WAW_STUDIO_STORE` ([CONFIGURATION.md](CONFIGURATION.md)). Names match
`[a-z0-9][a-z0-9_-]{0,47}`. Engineering takes its teams from every ready store, and each repository names the store
of its team ([ENGINEERING_TEAMS.md](ENGINEERING_TEAMS.md)). Its links into Studio open that store; if the store was
removed meanwhile, Studio says so and shows the default store's projects.

A store is created only on request: the UI's first use of **Projects** when the default (or selected) store has no
file yet, **Set up** / **Update** or **New workspace** in Studio Settings, or `init`. **New workspace** checks the name against
the server's rule, the listed stores and `default` / `personal` (reserved for the Personal workspace), then sends
`POST /api/v1/studio/stores/{store}/init` with `{"create": true}`: the server makes the store only if it has no file
yet, deciding under the same lock as every init and reset, and otherwise answers 409 `store_exists` and leaves the
existing store as it is (of two tabs creating one name at once, one makes it, the other is refused and lists it
without opening it). Without `create` (or with `false`), `init` keeps its old meaning. The UI never initializes an
existing store that is not ready (an older schema needs an explicit **Update**). `init` is idempotent and
serialized, so two tabs setting up the same store at once make it once. **Reset workspace…** deletes and re-creates
it (it refuses a file that is not a Studio store). Reset is the only delete.

The server checks a store fully (schema, pins, the probe history, `PRAGMA quick_check`, foreign keys) when it first
opens it, after init or reset, and when another file is at the path or the file shrank. After any other change (a
commit since the last check, `PRAGMA data_version`, or a new size or modification time) it reruns only the checks
whose cost does not depend on the data: the file kind, the migration ledger and schema, the journal mode, the seed
pin, the installation id the store first passed with and the local project. A request to an unchanged store costs
one `stat` and one PRAGMA, and no request scans a store's tables, also while runs commit; a replaced, tampered
(ledger, schema, pin, installation) or half-made file is still refused (409 `store_unusable`) on the next request.
The full scan's corruption checks run again at the next open or restart. The status routes (`GET /api/v1/studio/stores`, `GET /api/v1/studio/stores/{store}`) name a store but no
longer return its file path.

Each store has two built-in principals: `local-owner` (every capability; the signed-in WAW user) and
`local-reviewer` (read, approve, answer). Their tokens are in `<store>.sqlite3.principals.json` (created mode 0600,
written once the store transaction that holds their digests has committed); send one as `X-Studio-Token` (the UI's
**Settings → Principal token → Apply token**) to act as that principal. A wrong token is refused (401). If the file is lost, `init` issues new
tokens (the store keeps only their digests).

## Capability packs and source collections

A store's catalog is the set of installed capability packs (`backend/app/studio/catalog/<pack>.json` with their
implementations in `backend/app/studio/impls/<pack>.py`). `init` installs `core`. Further packs are an operator
action:

| Pack | Provides |
|---|---|
| `core` | Integer/Text/Boolean records, arithmetic tasks, Ends (among them the projection End `core.project@1`), Approval and Clarification Waits, an isolated local write, the read tools `tool.read-echo@1` and `tool.signed-echo@1`, the folder tools `source.list@1` / `source.read@1` / `source.search@1` (see **Source** under [Authoring](#authoring)), the expression test provider `provider.expr@1`, the tool-calling test provider `provider.tools@1` and the opt-in live provider `provider.host-cli@1` (one of the host's agent CLIs; see **Live Models** above). |
| `wiki` | Wiki evidence review types, the read-only source tools `wiki.read@1` / `wiki.search@1` (every call audited), the trusted gate tasks Open / Assess / Project / Collect / Decide, the End "Render sealed evidence" and the test provider `provider.wiki-double@1` (its role comes from the pinned Skill's front matter: `role`, `match`, `claims`, optionally `depends` {claim: [claims it depends on]} and `overstate` {claim, revision} to aim the `overstate` fault). |
| `perf` | Performance optimizer capabilities (P01–P03) over the project's observations: Profile, Measure (exact Fraction gate), Rank, Propose / Implement leaves with the test provider `provider.perf-double@1`, Guard, Inspect, the Review Wait (a `studio.reply` from another principal), the Observe Wait (`pull_request.state_changed`, delivered through the project's delivery inbox and reconciled against the newest `pull_request` observation), Promote (one `merge_receipt` per delivery) and Finish; the timeout End `perf.stop@1`; for nested Round fixtures a sample read `perf.sample@1`, a minimum-gain check `perf.gain@1`, the End `perf.gain-end@1`, a patch measurement
`perf.patch-sample@1` (the patch an Agent returned must equal `<plan>@<outer>.<round>`, else `unbound_patch`) and the
candidate End `perf.candidate-end@1`. Nothing reaches a real repository, device or PR. |
| `intake` | Natural-language intake: the `UserMessage` / `Answer` / `MessageHistory` / `IntakeContract` / `TaskProposal` / `TaskSpec` types, the Task Understanding provider `provider.intake-local@1` (a deterministic interpreter: the patterns come from the pinned Skill's front matter `fields`, `units`, `corrections`) and its test double `provider.intake-double@1` (the only one that offers the test-fault settings `malformed`, `forgeSpan`, `forgeValue`, `claimComplete`, `transientFailures`, `permanentFailure`), the trusted tasks Open / Validate / Seal / Limit / Unavailable / Expire / Append, the Clarification Wait `intake.ask@1` (purpose `clarification`) and the End `intake.end@1`. |
| `kbench` | KernelBench B580 optimization (see [KernelBench B580 optimization](#kernelbench-b580-optimization)): the `Kb*` evidence records (case, projection, baseline, design and sealed design, build, blind prediction and its seal, timing with paired runs and the full check, Steps 6-11 re-diagnosis, attempt, review, state, final verification, report), the handoff Waits Projection / Baseline / Design / Build / Predict / Timing / Re-diagnosis / Review / Final (`studio.reply`, a record reply; a reply that cites the wrong digest or kernel, or non-live evidence when the case requires live evidence, is fenced and the Wait stays open), the trusted gates Open case / Projection gate / Seal design / Seal prediction / Compare and accept / Stop rules, the tasks Brief / Resume / Close / Unanswered handoff and the End Report. No graph, sample or measurement. |
| `wikitask` | The glue between a ready intake result and the `wiki` review: the trusted adapter to a typed `WikiQuestion`, the response formatters and the User Output End. |
| `perftask` | The glue between a request and the `perf` optimizer: the `PerfProfile` / `PerfProfiles` types (an authorized measurement profile: its match fields, the goal / metric / bound fields and the environment), Keys `perftask.profiles@1` (the profiles' match keys for the validator; an optional Run Time pin narrows them to one, and a pin outside the list fails the run `access_denied` before any interpretation), the trusted adapter `perftask.state@1` (a ready TaskSpec of the profile the validator selected → the initial `PerfState`: metric, bound and unit must match the workload, else `invalid_goal`), the Finish `perftask.finish@1` (perf Finish plus its status and reason) and the formatter `perftask.respond@1`. No device is ever substituted: a request no authorized profile matches ends `partial` `profile_unavailable` with the optimizer undispatched. |

Test faults act only on a deterministic test double (a provider implementation that declares `double = True`, such
as `provider.expr@1`, `provider.tools@1` and the packs' `*-double` providers): a real provider's profile that carries
`transientFailures`, `permanentFailure` or a pack's fault settings runs as if it did not, and the host's test-only
fault hooks never reach it. A pack's recorded `fault` observations act only on a store whose host has the test-only
flag `test_faults` set (no route or setting sets it), and a slow fault advances the run's virtual clock: nothing waits
on the wall clock.

A pack holds no graph: authors draw every workflow by hand from an empty project. A pack is only typed descriptors
and the names of their implementations: installing one that names an implementation this build does not register,
or a write capability that does not write to the isolated sink, is refused whole (nothing of it is installed). An
installed descriptor never changes. A run whose provider's implementation is no longer registered fails
`provider_unavailable` before any answer.

In the wiki review, the Decide gate re-checks every cited source revision: a claim whose source changed reopens
together with every claim that depends on it (a dependency cycle in a draft fails the run `invalid_output`), and a
favourable review that finished before the change cannot release it, nor can a person's approval of the earlier
draft at a sign-off Wait, before or after the gate (a replayed approval returns its first answer, a new one to the
closed Wait is refused with 409 `wait_closed`, a reply naming the stale subject reaches no Wait). Source findings go to research before writing
findings, and a writing finding is kept until a current review clears it. A partial result lists its unresolved
questions and, when the final review judged some not covered, says so ("Final review (round N) judged not covered:
Q2").

A project's **observations** are what the outside world reports to a pack (`measurement`, `profile`, `branch`,
`pull_request`, `fault` (test stores only), `sample` rows `{id, kind, body}`). An admin appends them with
`POST /api/v1/studio/stores/{store}/projects/{project}/observations` (`GET` lists them); a row is immutable and the
newest row of a kind is the current state. Runs never write them. A provider's notification and the rows it reports
are delivered together through the delivery inbox (see [Running and debugging](#running-and-debugging)).

A project can have a read-only **source collection** (versioned documents the `wiki` pack's source tools read). The
operator appends revisions; runs never write it. To point tools at a folder from the UI instead, author a
**Source** component (see [Authoring](#authoring)). A new revision of a path becomes its current revision; a `(path, revision)`
is immutable.

```bash
M=".venv/bin/python -m backend.app.studio"
$M --store author-wiki install-pack wiki
$M --store author-wiki projects                       # find the project id
$M --store author-wiki sources --project <id> --add tests/fixtures/studio/wiki-sources-initial.json
$M --store author-wiki sources --project <id>         # list (current flags, digests)
```

The same is available as `GET|POST /api/v1/studio/stores/{store}/packs` and
`GET|POST /api/v1/studio/stores/{store}/projects/{project}/sources`.

## Authoring

In a project, **Create** a component of one of ten kinds: workflow, agent, skill, type, model, tool, policy,
role, source, agentsmd (an AGENTS.md file). Each opens a draft; **Validate** shows typed diagnostics at their location, **Save draft** keeps it (a stale
generation is refused), **Freeze revision** makes an immutable numbered revision, **Dependents** lists who pins a
revision and **Archive** hides a definition from pickers without breaking pins.

### Categories

A project's definitions of every kind can be filed under categories of that project (`categories.py`, table
`definition_category`, migration `016_categories.sql`). In **Library → Components**, the **#** button beside a
definition files it under a new or existing category, moves it to another one, or clears it. **By kind** / **By
category** sets how the list is grouped; this choice is saved in the browser as `studio.definitions.group`. The
category filter shows one category or the uncategorized definitions; the built-in choices (All categories,
Uncategorized) are listed apart from the project's categories, and the built-in group is headed *— Uncategorized —* in
italics, so a category literally named Uncategorized is never mistaken for it. A filtered category that loses its last
definition sets the filter back to All categories, so a category made again later with that name does not narrow the
list. A save answered after the user opened another definition's form closes only its own form. While a definition's
write is pending, a form of it reopened meanwhile (also after folding the component list or another remount) is
disabled, cannot send a second write and closes when the first one ends; other definitions stay editable. A write answered
after the project was left and opened again reloads the catalog of the project as it is open now (`useCategoryWrites`),
not of the view that sent it.
The Designer's palette (`NativeCanvas`, `PaletteDef.category` filled by `StudioDesigner`) lists its **Definitions**
the same way: once any definition of the project has a category, they are grouped under their categories
(alphabetically, case-insensitive), then *— Uncategorized —* in italics; a project without categories keeps one flat
list. The palette search also matches the category name, and a group with no match is hidden.
`PUT /stores/{s}/definitions/{id}/category` takes `{category}` and returns `{definition, category}`. An explicit `null`
or blank value clears the category; a body without `category` (or no body) is refused (400 `invalid_category`), never
read as a clear. Names are trimmed,
inner whitespace is collapsed, and the limit is 64 characters on one line (`invalid_category`). A name that differs
only in case from a category the actor can see in that project uses the existing spelling. Setting a category requires
`edit` and a definition visible to the actor.

The project catalog returns each item's `category` (`null` if none). A category is used only for organization. Setting
or clearing it does not write a draft or revision. Pins, releases and runs do not read it. A project export adds
`category` to each filed definition, and a whole-project import restores it. Documents without categories import as
uncategorized. A store upgraded to 016 starts with no categories.

Every kind has its own form (`frontend/src/components/studio/`); no body is written as JSON. The isolated checks
below live in `backend/app/studio/editors.py` and record no run, dispatch or usage.

- **Workflow**: the Designer (`StudioDesigner.tsx`, handoff `Designer.md` §1) shows one workspace per workflow:
  - The design bar, or the run bar when a run is selected (run id, pinned revision, state, verdict, Into / Over /
    Out, Continue, Stop, Follow live).
  - With a run selected, the run's invocations on the left.
  - The Workflows canvas (`NativeCanvas`: palette of the project's catalog, inspector, undo/redo, keyboard wiring),
    always mounted. A run is replayed on it through the default-off `replay` / `onReplay` props. The Designer is
    its host through `CanvasApi.host` (all default off, so the Workflows view is unchanged): `ownBar` (no draft
    banner, Publish / Save / Discard or "never published" notice: only the read-only and stale notices, and the
    executable status once a revision exists), `ownUndo` (no toolbar Undo / Redo; the keys still work),
    `hideEditTools` (a replayed run hides Undo, Redo, Group into Loop, Extract and Delete), `keepInView` (fit, at
    most 100%, on open without a stored viewport and after a placement outside the view) and `words` (Studio says
    freeze / frozen). The default-off `defs` prop (`PaletteDef`) adds a search box and the project's definitions
    (kind, revision, permitted usage, open, place) to the palette, replacing the Designer's own list.
    - With Follow live on, the Designer passes the canvas a `followed` token and a `pointer`, both optional and absent
      in Workflows. The token is built from the run's status, held gate, waits, node and round as its RunView last
      reported them. Each change reads the shown iteration's replay and the run list again. The replay shown stays
      until the newer one arrives. The `pointer` is the held gate's site and phase, drawn on that node.
    - The run's event stream (`GET …/runs/{id}/stream`) sends a `status` event when the run's status or its held
      gate ids (`held`) change. A debugger hold or its release changes no status, so this is how a follower hears it.
    - The Runs & history tab's launch line reads the launched run's status from the run list.
  - The store, project and open component are kept across a reload in this browser (`persist.ts` key `studio.nav`),
    with the Designer's selection and dock per workflow (`studio.designer.<store>|<definition>`); a project that is
    gone returns to the picker. The Studio header always has a store / project picker. **New project** calls
    `POST /stores/{s}/projects` with `{name, requestId, withRoot: true}`. One transaction and receipt cover both
    the project and its same-named workflow draft (`root` in the response is the definition ID). Omitting
    `withRoot` keeps the empty-project API. The project header switches between **Designer** and **Library**.
    The latter offers **Components** for authoring and **Catalog** for browsing. A project without workflows
    opens in Library. Both editors stay mounted across switches. The palette's search box (`ncv-palette-top`) is sticky
    above project definitions and grouped stencils. A dismissible first-workflow guide uses the same placement,
    search and End configuration actions as the palette and inspector. Hidden canvases skip automatic fit.
  - A resizable bottom dock, initially collapsed. **Validate** opens the single diagnostics list. Studio groups
    missing handler and empty return-status messages for a placeholder End into one action in the inspector;
    Freeze still checks the original validation result. **Runs & history** links the current run, event log and launch form.
    Replay keeps a separate selection from design. Each followed root gate selects its site once unless history is
    pinned. The dock also holds the form of a definition opened from the left and, with a run
    selected, the **Debugger** panes (`StudioDebugPanes`): data, computation, control and checks, all read from one
    cut. Clicking an event, a check or a value pins the cut there (a value also becomes the focus); while the run goes
    on only the "newer events" indication changes, and **Live** returns to the latest commit. A slow answer to an
    older click is dropped.

  Data nodes with `input` are run inputs; the End's outputs are the run's result. The inspector of a placed Agent
  shows the revision and the exact pins it resolves. **Open bound component** opens the Agent's form in the dock, and
  **Pin rN here** re-pins the site. On a frozen revision, the canvas's **Open bound Skill** (`CanvasApi.openSkill`;
  the workflow engine's bound Skill view is never asked) resolves the site through
  `GET /studio/stores/{store}/revisions/{rev}/skill?path=` and opens exactly that Skill revision in the dock's
  package editor, even when the Skill has a newer one. While the author's open draft of the Skill starts from
  another revision, the package shown is the revision's own (`POST …/skill-packages/drafts` with
  `{kind: "revision", revision}`: no Studio draft is made or changed) and Freeze / Adopt are off. Layout-only changes to a frozen revision are kept per browser in `localStorage`
  (`waw.studio.layout.<store>.<revision>`), because revisions are immutable. Selection, viewport and focus are
  restored on return. Into / Over / Out are enabled only when `GET /studio/health` lists them in
  `debugger.stepModes` (`["into", "over", "out"]`) and the held gate allows them (Out is off at a root activation);
  each one posts `{command: "step", gate, mode}` to the run's commands.

  The workspace stays the same while the dock changes: expanding a placed Agent and editing a bound Skill
  open in the dock. Following a caller in Library preserves that dock and the canvas element, its zoom, scroll, node positions,
  selection, keyboard focus and the stored draft are left as they were. An extraction the boundary check refuses
  (for example a Join without its Fork) shows `incomplete_boundary` with the nodes to add, keeps **Extract** disabled
  and changes nothing (the store answers `not_extractable`).

  The control nodes (Decision, Branch, Merge, Loop with slots and feedback) are placed from the palette; there is no
  Round stencil. A Merge that carries data loses its control-only `completion` output when its first merged port is
  added (the grammar requires every case to give each result port a value) and gets it back when its last merged
  port is removed. The Studio profile allows one top-level Loop followed by End; other nodes go inside its body.
- **Data** (`studio/data.py`, `StudioData.tsx`): select a data node to open the data inspector. A run input shows
  every frozen value version of its port (`GET …/data/values?port=`) in WAW's typed value form (`DataEditor`'s
  `ValueEditor`): append rows, add map entries, edit a document (its media type is kept) and attach an artifact
  (`POST …/data/attachments`, shown by its metadata, never its bytes); **Freeze value** makes a new version based
  on the shown one and changes no type or workflow revision. A literal projection is edited the same way, previewed
  on chosen versions (`POST …/data/preview`: nothing runs and nothing is stored) and applied to the draft. For a
  typed data node the inspector shows the type's impact on every site that pins it (`GET …/data/types/{T}/impact`)
  and adopts a newer type revision for this workflow only (`…/adopt`); an incompatible change (a unit, a removed or
  newly required field) is refused at each port that reads the type. A folded collection lists its rows: pinning
  one is layout only, and exposing it to a free input port (`POST …/data/expose`) adds one typed projection task as
  a new revision, never a port per row; a restricted field is refused (`restricted_transfer`).
- **Catalog** (`studio/catalogview.py`, `StudioCatalog.tsx`): **Library → Catalog** uses WAW's `LibraryView`
  over the store (`…/components/library`, `…/components/library/skills/{definition}`,
  `…/components/library/skills/archive`): each Skill with its revisions, status (draft, revision, unused,
  archived) and callers (the Agent revisions that pin it); **Open caller** opens the caller in Components. A caller
  hidden from the viewer leaves no name, id or count. Archiving hides a revision from the default list; pins to it
  still resolve. `GET /stores/{store}/runs/{rid}/pins` lists a run's pins with their resolution: `exact` (the
  recorded revision and digest), or `missing_pin` when the bytes are gone; nothing newer is substituted and a launch
  of that revision is refused. The palette leaves out hidden Agents and marks unavailable ones.
- **Agent**: interface (typed inputs, outputs, outcomes; at least one outcome), instructions, and pins of a model
  (WAW's `ModelPicker` with a `source` over the store's Model revisions), a Skill, tools, a policy and optionally a
  Role. A tool call the policy's `allow` does not grant fails the run with
  `access_denied` (recorded). The Role pin is recorded only; it grants nothing at run time. Optional `sources`
  pins Source revisions that every source tool of the Agent also sees.
  An Agent may also choose its **AGENTS.md files** (`agentsMd: {inherit, files, isolate}`, optional; see below).
- **AGENTS.md** (kind `agentsmd`, `studio/agentsmd.py`, form `AgentsMd.tsx`): one Markdown instruction file,
  `{text, description?, scope, origin?}`. `text` is required (`empty_agents_md`) and at most 64 KB
  (`agents_md_too_large`); `description` at most 500 characters; `scope` is `agent` (an Agent picks it) or
  `project` (every Agent that inherits project files gets the latest unarchived revision). **Import from host**
  (`POST /stores/{s}/agents-md/import {path}`: an absolute path of a Markdown file this server can read) or
  **Upload…** copies a file's text and records `origin {path, sha256}`; the file is not followed afterwards.
  An Agent's choice `agentsMd` has `inherit` (the project-wide files first, in name order), `files` (its own
  AGENTS.md revisions, in order, each once: `duplicate_agents_md`) and `isolate` (default true). Freezing the Agent
  pins every file: its own at `agentsMd.files[i]` and the inherited ones, written into the body as
  `agentsMd.inherited` and pinned at `agentsMd.inherited[i]` (a file it also picks itself is given once, where it
  picks it). A later change to a project-wide file reaches the Agent only at its next revision (Apply or Freeze);
  until then its preview says `stale_agents_md`, and the inspector offers **Refresh the inherited pins** (Apply
  of the same fields) even with nothing else edited. Every publish that refreshes the inherited pins checks the
  refreshed files (an over-limit list is refused); an import keeps the pins it carries. Together the files have at most 256 KB and 30 files. The files
  are given, in order, in the system message of every model call of the Agent (after its instructions, before the
  Skill: "Project instructions (AGENTS.md)"), and the call's request records `agentsMd {files: [{name, sha256}],
  isolate}`. With `isolate` the agent CLI of a `provider.host-cli@1` Model runs with its own AGENTS.md discovery
  turned off (opencode: a standalone run without project or global AGENTS.md / CLAUDE.md; codex: its
  project files). **Preview effective instructions** (`POST /stores/{s}/projects/{p}/agents-md/preview` with
  `{agentsMd}` or `{revision}`, optional `model`, `liveModel {provider}` (a live Model chosen, not applied yet),
  `machine`) lists the files in order with their sizes, the prompt
  part they make and warnings: `isolation_limited` where the CLI still loads files by itself (codex's
  `$CODEX_HOME/AGENTS.md`, Antigravity, the OpenCode server, a remote machine) and `not_isolated` when isolation is
  off; without `machine` an `isolation_remote` note says a run launched on a machine also loads that machine's
  files. A frozen revision (also a read-only, older one) previews its own pins. `GET /stores/{s}/projects/{p}/agents-md` lists the project-wide files of now. An Agent without `agentsMd`
  is given no file and is not isolated, exactly as before (its release and requests are unchanged). Export / import
  carries the AGENTS.md revisions and keeps each Agent's pins, inherited ones included.
- **Skill**: WAW's `SkillPackageEditor`, embedded with `apiBase` on the store's package drafts
  (`/studio/stores/{store}/projects/{project}/skill-packages/drafts…`). A package draft is made from a Studio Skill
  draft (its origin is the draft's base revision), new, or imported (folder or archive, refused before any draft is
  made when unsafe). **Adopt** writes exactly the checked snapshot into the Studio draft. A changed snapshot needs a
  new check, and the verification run is `409 VERIFICATION_UNAVAILABLE`.
- **Model**: a provider descriptor (the adapter: WAW's `ModelChoice` with a `source` over the host's providers),
  then, as a separate field, the model identifier among those the adapter declares, and the settings it declares.
  A new Model shows every pinned field from the start, disabled until an adapter is chosen. The pinned fields
  (all optional; one the body omits resolves to what the adapter declares, `studio/modelspec.py`): `model` (the
  model identifier, one the adapter declares), `modalities` `{input, output}` (of `text image audio file`),
  `structuredOutput`, `toolSupport`, `limits` `{outputTokens, timeMs}` (at most the adapter's) and `connection` (a
  reference the host authorizes; the local profile authorizes none, and the local doubles use none). Each value
  the adapter does not allow is refused at its field: `unsupported_setting` at `settings.<name>`,
  `unsupported_model` at `model`, `unsupported_modality` at `modalities.<side>`, `unsupported_option` at
  `structuredOutput` / `toolSupport` / an unknown `limits.<name>`, `limit_exceeded` / `invalid_limit` at
  `limits.<name>`, and `unsupported_connection` / `unauthorized_connection` / `missing_connection` at `connection`.
  Such a draft does not freeze and its isolated test calls nothing. The revision pins the fields; the release's
  model profile carries them resolved (`spec`), and each provider call honours them: an answer with more output
  tokens than `limits.outputTokens` (the provider's own report, else the deterministic estimate) is rejected
  (`output_limit`), and one that takes longer than `limits.timeMs` on the run's clock is discarded as a transient
  failure (`time_limit`) and retried. An Agent that binds Tools to a Model without tool support has
  `tools_unsupported` at `tools`. `models/test` answers one prompt with explicit inputs under the Model's limits;
  its `comparison` has one row per capability (model identity, structured output, output modalities, tool support,
  the two limits) with what the Model requests, what the adapter declares and what the call showed, `mismatch`
  where the observation contradicts the declaration or the requested identity.
- **Tool**: a registered operation, a scope (`read` or `write`; a write-effect capability under `read` is refused),
  optionally `permit` (`{argument: [allowed values]}`), typed ports, timeout and default arguments. `tools/preview` checks the
  arguments and shows the Policy decision. `tools/execute` runs a read, or a write that lands only in the isolated
  sink. A denied write calls nothing and leaves one audit record. A Tool of a source operation (`sources: true` in
  its descriptor) may pin Source revisions (`sources`) it also sees; pinning them on any other operation is
  `unused_sources`. The isolated test sees the project-scope Sources and the ones the tested Tool pins.
- **Source**: a folder the source tools read live at each call (the author keeps its content stable):
  `{location, include, exclude, scope, description?}` (`studio/sources.py`). `location` is `/path` or `~/path` on
  this server or `<machine>:/path` on a machine of the Machines view (over the app's ssh connection; a bastion is
  refused). `include` / `exclude` are glob lists on the path inside the folder (`*` and `?` stay within one folder,
  `**` crosses folders, a trailing `/` is everything below); new Sources take `["**"]` and `[".git/**"]`. `scope:
  project` makes the latest revision of the Source (not archived) visible to every source tool of the project;
  `scope: pinned` only to a Tool that pins it or to the tools of an Agent that pins it, at the pinned revision (a
  pinned revision wins over the latest one). Diagnostics: `missing_location`, `invalid_location`,
  `unknown_machine`, `invalid_globs`, `invalid_scope` and the warning `missing_folder` (the local folder does not
  exist now). Tool paths are `<source name>/<path in the folder>`: `source.list@1` (`prefix?`, `limit?` ≤ 1000)
  returns the visible Sources and their files; `source.read@1` (`path`) returns one UTF-8 text file (≤ 1 MiB) with
  its `sha256` and `modified` time; `source.search@1` (`terms`, `prefix?`, `limit?` ≤ 200) returns the lines that
  contain any term, case-insensitive (binary files and files over 1 MiB are skipped). A path with `..`, an absolute
  path, a symlink that leads out of the folder, a file outside `include` / inside `exclude` or an unknown Source
  fails the call; at most 20000 files of a folder are looked at per call (`truncated`). A store made before
  migration 008 gets the three tools when it is initialized again.
- **Policy**: allowed scopes (`allow`; omitted = the host ceiling, `[]` = nothing), a `budget` and optional tool
  `rules`. The budget (1..512) bounds the activations of each Agent bound to the Policy in one run (its invocation
  tree, counted from `wf_charges`, so a retried operation counts once); the run's launch budget bounds the whole
  tree, so the tighter one stops the Agent. The activation past the Policy's bound is checked at dispatch, before
  the provider is called, and stops the run `blocked` / `policy_budget_exhausted`; without a budget only the launch
  budget applies. The preview's `budget` row shows that bound (`launch` in the preview body: the launch budget to
  preview against, default 100). Any other key is `unknown_selector` (a Policy cannot edit host grants, approve or pick an identity), a
  scope outside the host profile `grant_escalation`. A rule is `{role?, tool?, operations?, resources?, fields?,
  effect?, limits?, required?}`: `role` / `tool` select the calls (a Role / Tool revision of the project, pinned;
  omitted = every role / every pinned Tool), `operations` lists Tool operations, `resources` maps a Tool input to its
  allowed values (`"prefix*"` for a prefix), `fields` projects the Tool's record result, `effect` is a ceiling
  (`read` < `write`) and `limits.maxCalls` (0..20, the host's bound) caps the calls one provider call may make under
  the rule. An omitted restriction inherits the host ceiling, an explicit empty list permits nothing. Without
  `rules` the Policy restricts grants only (existing `{allow, budget}` bodies are unchanged); with `rules` (also
  `[]`) a tool call that no covering rule permits is refused at dispatch (`access_denied`, the tool is not called,
  the denial is recorded) and a permitted call records its rule and returns the projected result. A pinned Tool that
  no rule can permit is left out of the Agent's manifest; a `required` rule's Tool is required (`missing_grant` when
  the Agent does not pin it or it is not effective). Field-located diagnostics: `unknown_selector` (rule key,
  operation, resource input, projected field), `invalid_selector`, `invalid_effect`, `invalid_limits` and
  `contradictory_binding` (a required rule that its own restrictions or the allow list forbid). `GET
  …/policies/vocabulary` gives what a rule may name: the host-grant registry with the current ceiling, the effects,
  the project's Roles and Tools (operation, scope, inputs, record result fields), installed operations, record types
  and limits. `policies/preview` lists each grant and rule beside its effective result on this host (after the host
  ceiling and the allow list), the reason for a denial and what it inherits, and decides Tool requests (`{tool,
  role?, args?}`) with zero provider calls and zero dispatches.
- **Type**: form, table and raw views of one draft. `values/check` checks a sample (raw text included: a key
  written twice is `duplicate_member`).

### Access, isolation and private markers

All of it lives in `backend/app/studio/access.py` and is checked against the grants as they are *now*, at
validation, launch, dispatch, every tool call and every later read (a revoked right is never restored from a frozen
Policy, a preview token or an old receipt).

- **Grants.** Principals hold project capabilities (`read edit run debug approve answer admin`, plus `review`: read
  restricted values and private markers). The host ceiling of a project (`read write approve local_write sink_write
  answer`) is revocable per project: `GET/POST /studio/stores/{s}/projects/{p}/host-grants`
  (`POST …/grants` with principal `local-host`). An Agent's effective tools are its pinned tools ∩ its Policy ∩ the
  ceiling; `requiredTools` that are not effective give `missing_grant` (validation) or deny the dispatch.
- **Binding changes.** Every binding change goes through the compose routes (`POST revisions/{rev}/binding/preview`,
  then `POST revisions/{rev}/binding` with the token, see Composition). The preview applies these access rules: its
  `manifest` shows the site's effective tools before / after, what is dropped and what blocks it (`missing_grant`,
  `unauthorized_binding`, …). Committing needs `edit` for a draft (`asDraft`) and `admin` to activate a new
  revision; a blocked change is refused (`binding_invalid`). A changed grant, a revoked right or a moved head makes
  the token stale (409 `stale_preview` / `stale_head`). A Policy reaches a workflow site in two reviewed steps: the
  Agent's `policy` pin (a new Agent revision), then the site `nodes.<path>.handler` (a new workflow revision that
  rebinds only that site).
- **Private markers.** A Skill's front matter `private:` list and the lines (≥ 6 characters) of its `private/`
  files are its markers; they belong to the first Agent that binds the Skill (copies included). Another Agent
  binding such a Skill is `unauthorized_binding` and is refused again at dispatch. Markers never reach another
  binding's assembled input; they are removed from every run read for principals without `review`.
- **Restricted values** (type `visibility: reviewer`, and values derived from them) cannot flow into another Agent,
  a Branch selector or a child return (`restricted_transfer` / `restricted_disclosure`); reads show
  `{"restricted": "reviewer"}` without a digest to principals without `review`. A privileged action input that
  needs a grant (e.g. `core.authorized-write@1`'s `approval`) accepts only a value carrying it
  (`core.grant-approval@1`).
  A literal typed into a graph (a Data node value, a literal argument or field) is part of the revision source and
  is not redacted, whatever its type (owner decision): anyone who may read the revision sees it. Bring restricted
  data in as a run input or a produced value instead.
- **Hiding.** `POST …/projects/{p}/visibility` `{principal, definition, visible}` hides a definition from one
  principal: it leaves catalog, palette, drafts, dependents, exports and runs (also as a called child: invocations,
  events, data, usage, tool log), with no name, id or count; its ids answer 404.
- **Reads.** `GET …/revisions/{rev}/skill?path=C1.A&digest=` resolves the Skill a leaf site binds through the
  pinned child revisions (`digest_mismatch`, `not_a_leaf`); `GET …/runs/{rid}/tools` is the tool audit;
  `GET …/runs/{rid}/export` exports a run as the actor may see it now (no prompts, memory, credentials or markers).
  Project and revision exports (Export and import) leave through one exit: `access.filter_export` drops every
  definition hidden from the actor, and every revision of one, with no placeholder, before the document is signed.
- **Assembled input.** Each provider attempt stores a record of what it was given: digests of its messages and data,
  the memory keys, the tool manifest and the retrieved records. It stores no prompt content; the content of recent
  attempts is kept in memory only, for the host's own checks.

Every provider descriptor declares its `capabilities`: `{models (the identifiers it serves, the first the default),
modalities {input, output}, structuredOutput, toolSupport, limits {outputTokens, timeMs}, connection (none,
optional or required)}`; a pack whose provider declares none is refused at install. A store installed by an older
build keeps its providers' earlier list of tags (read as those tags, no identifier and no limit of their own).
An Agent may list the provider capabilities it needs (`"needs": ["text"]`, of `structured`, the output modalities
and `tools`); they are read from the Model's pinned fields, and a model may narrow them further
(`"capabilities": ["structured"]`). An Agent whose model does not offer what it needs has `missing_capability` at
`model`.

Presence, null and projections:

- A run input with `"required": false` is optional: a run without it leaves it absent (no version), and only an
  optional Agent port (`{"type": T, "required": false}`) may read it (`optional_input` otherwise).
- A type with `"nullable": true` accepts `null` as a value, so an explicit null is present and distinct from absent.
- The End `core.project@1` has no fixed ports. Each output port returns the input port of the same name unchanged,
  with the type of the data it reads (units and custom types included). A destination of another type is a
  diagnostic at the End (`unit_mismatch`, `type_mismatch`); nothing converts implicitly.

Secrets and tool limits:

- An Agent may name secret references, `"secrets": ["NAME"]` (`A-Z`, `0-9`, `_`), never a value
  (`invalid_secrets`). The host resolves a reference only while a tool call that names it runs. The value is the
  file `<store>.sqlite3.secrets/<NAME>` beside the store (written by the operator; never by a run); no body, preview, run record, event or export holds it, and a
  tool result that echoes it is redacted. A call naming a reference its Agent does not hold is refused
  (`access_denied`, recorded, the tool is not called). An unconfigured reference fails the call.
- An Agent node, or a `workflowAgent` call node, may carry a call-site limit,
  `"limits": {"tools": [actions], "maxToolCalls": n}`. It narrows the Agent's tools at that site (and, on a call, at
  every leaf below it): the host intersects every limit on the call path, and the calls past the smallest
  `maxToolCalls` are refused. A refused call is recorded with its reason and never reaches the tool. An Agent leaf's
  limit may name only the Agent's own tools; anything else is `grant_escalation` at `nodes.<path>.limits.tools`.
- `provider.tools@1` is the expression provider plus tool calls. The Skill front matter lists them under `tools`,
  in order, as `{action, args: {name: expression}, credential?, as?, optional?}`. `as` binds the result for later
  calls and the outputs. A refused or failed `optional` call binds `null` and the Agent goes on.

### Designer discussion

Every Designer's dock (a child's opened with Edit child included) has a **Discussion** tab
(`backend/app/studio/discussion.py`, `frontend/src/components/studio/StudioDiscussion.tsx`): the app's standard agent
discussion — `MessageView`, the composer, `ModelChoice` (agent / model / reasoning), the job stream, Cancel and Retry
— about the workflow open there, which designs or changes it from the author's plain words. The stored conversation
is the `copilot_thread` / `copilot_message` tables ([SCHEMA.md](SCHEMA.md); the names are those of schema 9).
All routes are under `/api/v1/studio/stores/{s}`.

- **Options.** `GET discussions` lists the enabled `providers` (`available` and a `reason` as `/bootstrap` reports
  them, `behaviour`, `liveAgents`), the app's `default`, and `liveRuns` / `liveReason` (whether new Agents can bind
  a live Model). `[workflows] live_models` does not gate a discussion; no setting is changed.
- **Threads.** `GET workflows/{def}/discussions` lists one workflow's threads; `POST discussions/threads {workflow}`
  starts one (no agent is chosen up front), `GET discussions/threads/{t}` reads it. A thread titled
  `Copilot · …` (v9) reads `Discussion · …`, and a stored answer's role `copilot` reads `agent`.
- **Mixed inputs.** Discussion and runtime messages accept an optional ordered `items` array. With items,
  `text` may be empty. Types can repeat. Each item has `name`, `mediaType` and one content field: `text` for
  UTF-8 documents (`text/*`, JSON, XML and structured `+json` or `+xml` types), or `data_url` for a base64
  PNG, JPEG or WebP data URL. Limits: 32 items, 128 KiB per document, 5 MiB per picture, 16 MiB total before
  base64 encoding. Discussion responses show item names and media types without the content.
  The store keeps the contents as blobs with the message. The current turn, automatic repair and retry receive
  the documents in the prompt and temporary image files. History includes only names and media types. A provider
  with `images: false` (OpenCode in server mode) refuses pictures with `409 images_unsupported`.

  For example, these fields ask the agent to compare two JSON documents with the same filename. Their positions
  distinguish the two versions. The intervening note is a separate item.

  ```json
  {
    "text": "Compare the reports.",
    "items": [
      {"name": "report.json", "mediaType": "application/json", "text": "{\"count\": 7}"},
      {"name": "note.txt", "mediaType": "text/plain", "text": "The second report excludes archived entries."},
      {"name": "report.json", "mediaType": "application/json", "text": "{\"count\": 5}"}
    ]
  }
  ```

- **Turns.** `POST discussions/threads/{t}/messages {text, items?, mode: discuss|propose, target?, workflow, model_choice?}`
  stores the author's message and a pending answer (`202`; `409 discussion_busy` while one is answered) and answers
  in the background. `model_choice` is `{provider, model, variant}` as in every discussion: none (or the one in use)
  keeps the thread's session (`SessionService.session_for_model`); another one gets a session of that agent, model
  and variant (origin `agentsys`: not listed in the wiki's session pickers). A malformed choice is `400`, an agent
  the app does not enable `409 provider_unavailable`, one that cannot start now `503 PROVIDER_UNAVAILABLE`; nothing
  is stored then. Each turn is a job of the app's agent runner
  (`jobs.enqueue_turn`) in the thread's own empty folder `<state>/workflow-sandbox/discussions/<thread>`, read-only
  where the CLI has such a mode and with no skills; its job id is in the answer's `meta.job` while it runs (stream,
  `POST /api/v1/jobs/{id}/cancel` → `failed` with `CANCELLED`, permission requests as in any discussion), and the
  answer's `choice`, `session` and `attempts[].observed` (the model and variant the CLI reported) stay in `meta`.
  `POST discussions/messages/{m}/retry {model_choice?, session?: "new"}` answers a failed answer again in place.
  Studio offers the agent no tool, but does not sandbox it: what it may do itself is the CLI's own behaviour
  (`hostcli.behaviour`, shown under the picker: Codex read-only sandbox, Antigravity plan mode, OpenCode its own
  configured permissions). `workflow` is the Designer's working copy and the base of a proposal; `target` the
  selected node path or `data:<id>`. The prompt carries the guide (what Studio can do, and that Agents have no
  tools, so evidence is a run input), the actions (task handlers: ports, grants, outcomes, `effect`), Waits, Ends
  and types of the release, the callable workflows, the project's Agents, the working copy with its Agents named
  (`agent:<Name>` for the latest revision, `agent:<Name>@r<N>` for an older pin), the selection and the last 24
  messages (with the newest design that could not be applied and its problems), whichever agent wrote them. The
  propose mode documents every node kind, Loop slots (`initial`, `current`, `feedback` per repeat target),
  deterministic routing (chained Branches on the checkers' Booleans, no "combine" Agent, no retry the author did
  not ask for) and how to change a graph without rebuilding it, with `discussion.PATTERNS` (each one a valid
  design, `test_studio_discussion_patterns.py`). It answers one JSON object: `{reply, questions, ready}` (discuss)
  or `{reply, assumptions, design: {agents, workflow}}` (propose). A design's Agent nodes name Agents
  (`agent:<Name>`): a listed Agent that does not exist is created, a listed existing one is changed
  (`instructions`, `interface`), an unlisted name pins the latest revision of that project Agent, `@r<N>` that
  revision, and a literal `agent.<rev>` is kept. Beyond the validator, a step that reads data a later step of its
  scope writes (accepted for an optional port, but never there) is `reads_later_output`, and an older pin moved
  outside the selected step is a `pin_moved` warning. A design that cannot be realised at all keeps its
  `diagnostics` and `design` in the answer's `meta` (`unrealised`). A pending answer that no task of this process
  answers reads as `failed` (interrupted by a restart).
- **Preview and repair.** The server realises the design inside a savepoint it rolls back (Agents created or
  applied with `quickagent`, handlers resolved, `service.validate_component` on the whole graph) and, while there
  are errors, sends them back to the CLI (at most `REPAIRS` = 2 times). The proposal keeps the design, the base and
  its digest, the `identities` of every Agent it names (each name's latest revision, or none; each `@r<N>`), a diff
  in words, the diagnostics, `callers` (the interface change from
  `grammar.interface_of` and the workflows whose frozen revisions call this one, `service.reverse_dependencies`) and
  `users` (other workflows that pin a changed Agent), and `agent`: the agent and model that answered it. Each time
  a thread is read, every proposal's `live` is computed again for its own `agent` (`live_for`: that agent and model
  when `hostcli.problems` allows live workflow calls with it now, else none, with `liveReason`), so it follows
  `POST /studio/live` without a restart; a v9 proposal's agent is its stored `live`, else the answer's choice, else
  the thread's. The Designer reads the options and the shown thread again on `studio-live-changed` and on focus;
  its live / local choice belongs to each proposal card. Its loads of a thread are dropped when another thread is
  selected meanwhile, and the composer's draft and `model_choice` are stored per thread.
- **Apply.** `POST discussions/messages/{m}/apply {workflow, agents: live|local}` is refused when `workflow` is not the
  proposal's base (`409 stale_proposal`), when any Agent identity drifted (`409 stale_revision`: a newer revision,
  or an Agent of a new name made since, which is never overwritten), when the proposal is discarded
  (`proposal_closed`) or has errors (`422 invalid`); otherwise it freezes the Agents at once (new ones on the
  proposal's own agent and model, checked again now — the default when live; `409 live_off` otherwise — or the shared local
  Model) and returns the resolved body, kept in `meta.applied`:
  applied again on its base it returns the same body with `replayed` and freezes nothing. The Designer reads the
  palette with its pins and commits it as one undoable change only if the working copy is still the base after
  those awaits; otherwise, or after a lost reply, **Put into working copy** replays it once the working copy is the
  base again. The workflow is not saved, frozen, run or deployed, and no frozen revision is edited; an Undo of the
  graph does not remove the frozen Agents. A store of schema 8 gets the discussion's tables at `init` (Initialize),
  nothing else changing; a v9 thread continues as it is (`test_studio_discussion_upgrade.py`). `POST
  discussions/messages/{m}/discard` closes a proposal.

### Project Agent

**New Project / Agent** (`backend/app/studio/planner.py`, `frontend/src/components/studio/StudioProjectAgent.tsx`,
the two-line button beside **New project**) plans a whole new project from the author's requirements through one of
the host's agent CLIs, using the workflow grammar from [Designer discussion](#designer-discussion). The conversation is the
`planner_thread` / `planner_message` tables ([SCHEMA.md](SCHEMA.md)). Creating projects requires `admin` on `local`.

- **Availability and opt-in.** `GET /stores/{s}/planner` reports live model availability, enabled providers, their permissions and the author's
  `threads` (newest first). `POST /stores/{s}/planner/threads {provider, model, variant}` starts one (`400` at `provider`,
  `409 live_off` / `provider_unavailable`, `403` without `admin`).
- **Turns.** `POST …/planner/threads/{t}/messages {text, mode: discuss|propose, answers?}` stores the author's message
  and a pending answer (`202`; `409 planner_busy` while one is answered, `409 project_created` once the thread created
  its project) and answers in the background, in a fresh CLI session in an empty folder (`planner._ask`). `answers`
  is `{to: <the agent's last answer>, items: [{question: q<N>, choices: [...], custom}]}`: each choice must be one the
  question offered (one only unless `multiple`), `custom` is the author's own answer; answering an older answer's
  questions is `409 stale_questions`. The answers are written into the message as `question → choices; own answer`.
  The prompt is the workflow limits (`discussion.LIMITS`), the release's actions, Waits, Ends and types
  (read on a project made in a rolled-back savepoint), and the last 24 messages with each question asked and its
  choices. Each fresh session also receives the complete design of the latest valid open plan, even when the
  plan predates that window. The author's first message (the brief) is always included whole, and their newest words whole up to
  48000 characters (older ones shortened). Discuss answers `{reply, questions: [{question, choices, multiple}], ready}` (at most 5 questions of at most
  6 choices; a plain string is an open question). Propose adds the shared grammar of Agents and graphs
  (`discussion.GRAMMAR`, `discussion.PATTERNS`) and answers `{reply, assumptions, project: {name, summary}, agents,
  workflows: [{name, purpose, workflow}]}` (1–6 workflows with unique names; every Agent of the project listed once).
- **Preview and repair.** In a savepoint it rolls back, the server creates the project, then one workflow draft per
  planned workflow and realises each graph with `discussion.realise` (the Agents made on the first). While there are
  errors (a missing or duplicate name, an Agent without interface, a graph the validator rejects; paths
  `project.name`, `agents.<i>`, `workflows.<i>.workflow.<path>`) it sends them back to the CLI (at most `REPAIRS` =
  2 times). The plan keeps the design, each workflow's inputs, outputs, steps (the diff in words) and diagnostics.
  A plan that could not be realised at all is kept in `meta` (`unrealised`) and cannot be created.
- **Create.** `POST …/planner/messages/{m}/create {name?, agents: live|local}` realises the plan again for real in
  one transaction: the project (named `name`, else the plan's), its Agents frozen at revision 1 (on the thread's CLI
  or the local test Model) and each workflow saved as a draft holding its graph (not frozen, not run). It returns
  `{project, name, workflows, agents, first}` and the UI opens `first` in the Designer. A plan with errors now is
  `422 invalid` and nothing is created; asked again it returns the same project with `replayed` (`meta.created`); a
  discarded plan, or one superseded when another plan of the thread was created, is `409 plan_closed`. `POST …/discard` closes a plan. A store of schema 11 gets these tables at
  `init` (Initialize).

## Composition

`backend/app/studio/compose.py` (routes in `compose_routes.py`) reuses the composition previews of
`workflows/agents.py` on a Studio body. All paths are under `/api/v1/studio/stores/{store}`; every write takes a
`requestId` (a retry is answered once, another body under the same id is `409 request_conflict`) and runs in one
transaction (a failure stores nothing).

| Request | What it does |
|---|---|
| `POST drafts/{draft}/convert` `{generation, site, body?, layout?, name?}` | The Agent leaf `site` becomes a `workflowAgent` call of a new child workflow (frozen r1, plus an open draft of it). The child's entry is the same node id with the same Agent revision; bound inputs become child inputs, literal inputs stay literals in the child, an absent optional input stays absent and a bound optional one stays optional (`required: false`) in the child; the End passes the outputs through (a fixed End of the same port names, else one whose port types fit, else `core.project@1`). A call-site limit stays on the caller's call node and the child's leaf inherits it; the child holds no Skill, model, tools, policy or secrets of its own. The leaf's one outcome is routed as `completed`. Refused (nothing stored): more than one outcome (`outcome_translation`), an outcome that writes only some outputs (`partial_outputs`), an unrouted outcome (`route_repair`), no pass-through End for the port types (`no_return_handler`). `body` / `layout` are the editor's unsaved state, saved with the conversion. The reply has `before` (the exact prior node), `outcomes`, `ports`, `presence`, `child`. |
| `POST drafts/{draft}/extract` `{nodes, preview?, generation, name?}` | The selected nodes become a child workflow called in their place. The preview gives the boundary, the interface and the authority (`before`); a cut Fork-Join or Branch-Merge is `incomplete_boundary` with `missing`, and its commit is `422 not_extractable`. |
| `POST revisions/{rev}/binding/preview` `{site, target, repair?}` | `site` is `nodes.<path>.workflow`, `nodes.<path>.handler` or an Agent's `model`, `skill`, `policy`, `tools[i]`. Returns `from`, `to`, `head`, `token`, `diagnostics`, `runnable`, and for node sites `node` (before/after), `kept`, `choices` (visible data of each input's type), `otherSites`, `dependencies`, `authority`. `repair` is `{next, in, out, data}` for the new node. Stores nothing. |
| `POST revisions/{rev}/binding` `{site, target, token, repair?, asDraft?, requestId}` | A new revision of the caller that changes only `site`. `409 stale_head` if the caller has a newer revision, `409 stale_preview` if the token does not match, `422 binding_invalid` if the preview has errors; with `asDraft` an invalid result is saved as a draft instead (`activated: false`). Content identical to an earlier revision is that revision (`created: false`, `activated: false`). |
| `POST revisions/{rev}/binding/rollback` `{site, requestId}` | The binding the site had before, as a new revision; every other change is kept. When nothing else changed since, that content is the earlier revision itself: the reply is that revision with `created: false`. |
| `GET revisions/{rev}/binding/history?site=` | Each revision up to `rev` with what the site was bound to. |
| `GET projects/{project}/library?q=&kind=&revision=&site=` | The project's definitions; with `revision` and `site`, each revision has `compatible` and `problems`. |
| `POST projects/{project}/authority` `{body}` | Each Agent a body reaches, with its policy `allow`, tools and sites. |
| `GET projects/{project}/export` | `agent-studio-project@1`: every definition, all revisions (body, layout, note), the Skill blobs and a digest. |
| `GET revisions/{rev}/export` | The same format for one revision: `root` and the definitions it reaches, up to the revisions reached ([Export and import](#export-and-import)). |
| `POST imports/preview` | The import below, undone: `{valid, code, diagnostics, plan}`. |
| `POST imports` `{document, name, requestId}` or `{project, document, name \| into, requestId}` | Without `project`: a new project from an export (object or exported text); with `project`: the document's root revision as a draft of that project ([Export and import](#export-and-import)). For a new project: Revisions are validated in dependency order; the first invalid one refuses the whole import with paths `definitions[<name>].revisions[<n>].body.<path>` and repairs. A call cycle is `call_cycle` with its path; a key written twice in the text is `duplicate_key`. |

Call paths: `call_cycle` is reported at the call site whose path returns to the draft's own definition (any
revision, any route, also one never taken), with the path in the message; more than `grammar.MAX_DEPTH` (8) nested
calls is `depth_exceeded`. Launch checks both again, so a stored revision that breaks them dispatches nothing.
Launch also walks every revision the launched one reaches through its pins: a definition hidden from the launching
principal (a project grant that hides it) is `422 binding_denied` at the caller's own site, naming nothing behind it,
and nothing is reserved or dispatched.

**Edit child** and **Open child** (`StudioDesigner.tsx`, the inspector of a selected `workflowAgent` node in
design mode; not in a run) open a child workflow in a tab of the root Designer, as in a file editor. The root
Designer (the one AgentStudio mounts) holds a flat list of tabs (`TabSpec`: definition, mode, revision, the tab and
call it was opened from); each tab is a nested `StudioDesigner` kept mounted, hidden when another tab is shown, so
its working copy, undo history, selection and viewport stay until it is closed. Every tab draws the same frame: the
design bar, the palette, the canvas column and the side panel. The palette and inspector widths are the account's
shared panes (`usePane`), and the side panel's tab, its fold and its focus mode are the root's (`Shell`, passed to
every child tab), so a tab switch moves none of them. A panel tab a workflow has nothing for (a component another
tab opened, the debugger of another tab's run) shows its inspector or its runs, and the shared choice stays. The
tab strip (`as-tabs`, built by the root) and the child's caller bar (`as-child-bar`) and read-only or stale-draft
notice (`EditorBar`) are drawn at the top of the canvas column (NativeCanvas's `head` prop), by the shown tab only;
a tab chosen in the strip gets the focus in the strip the new tab draws. A tab still loading or failed draws the
same frame (placeholder palette and side panel at the shared widths, the strip and caller bar in the column), so it
can be left and closed. Tabs nest: a call in a child tab
opens a tab whose caller is that child. **Edit child** (`edit`) loads the child's draft or newest revision and
stores its layout with that definition, as when that workflow is opened directly, never in the caller's; there is
one edit tab per workflow (the root's own workflow included), because drafts and layout saves queue per definition.
**Open child** (`view`; also Enter or a double-click on a selected call, and **open** in the call hierarchy,
which opens a tab per level) loads the pinned revision (`?revision=N`) read-only (`Source.readOnly`): no draft is
read and no layout is stored. An open tab with the same key (edit: the definition; view: definition and revision)
is shown again instead, and moves under its new caller unless that caller is below it. **Open…** in any tab, a
workflow Designer in the dock and the project Library's **Open workflow** (AgentStudio's `StudioProject`, through
the root's `guard`) share one decision: the tab of that workflow is shown when one is open, else the root Designer
is replaced, after a confirmation when the root or a child tab has unsaved changes. The same `DesignerGuard`
(`open(definition, {run, live})`, `leave(what)`) serves linked runs and Task Forces' run links: a run of a workflow
open in an edit tab is shown in that tab (`runFor`); a run of another workflow replaces the Designer only when
confirmed, and a run in another project asks before the project changes (`ProjectGuard` in `AgentStudio.tsx`). A
navigation answered after a newer one (`live()` false) does nothing. Choosing another revision in the bar
(`switchRevision`) asks first when the working copy is dirty. A hierarchy path (`then`) is dropped when its tab is
left before it loads. A conversion (`onConverted`) opens the new child as an edit tab of the converted call, with
the child's first node selected. A child whose catalog arrives after the author went to another tab opens without being shown (`Hub.open`
`quiet`). When a tab's workflow leaves the catalog, the tab closes and its descendants that are still listed move
under the nearest surviving tab, `detached` (the name of the caller that left): their old `site` named a call of
that caller, so it is never looked up, focused or pinned in the new parent, even when a call there has the same
name and calls the same child. Edit child or Open child from a call attaches the tab to that call again. Studio
asks the same `leave` before anything that closes the project (the project and workspace pickers, Settings' workspace
and principal changes, a new project, a project made by the Project Agent), after the task force check, and drops
the navigation when a newer one came meanwhile. A rename (a new catalog name)
relabels the tabs without loading any Designer again. The caller bar of a tab checks that its call site still
names the tab's workflow: a rebound or removed call shows no pin and pins nothing. Closing a tab closes the tabs opened from it, after a confirmation when one has unsaved
changes. Leaving a tab (Back, a caller in the trail, **Open…**) first stores its pending layout change (`settle`),
so a reload right after keeps moved nodes. The canvas records a scroll at once and stores it after 300 ms, so a
tab left at once keeps its pan. A child that cannot be loaded still shows the tab strip and its caller bar, with
**Retry**. Tabs live in the page only: a reload starts with the root workflow alone.
The caller bar of the child shows the trail of callers, the call site and its pin (`as-child-pin`). A freeze of
the child changes no caller. When the child has a revision newer than the pin, **Pin r*N* here** (inspector) or
**Pin r*N* at *site*** (bar) rewrites that call's `workflow.revision` in the caller's working copy (`repinCall` in
`NativeCanvas.tsx`, using the palette's `calls` stencil of the newest revision). It reconciles inputs, outputs,
data and routes like an Agent repin, as one undoable change. A frozen caller is changed only by a later freeze,
or by the binding route above.

The UI panels are in `frontend/src/components/studio/StudioComposition.tsx` (`ConvertLeaf`, `ExtractNodes`,
`SiteBinding`, `ProjectTransfer`) over `studio/compositionApi.ts`. The Designer mounts them through `ComposeSite`
in the inspector: Convert for a selected Agent leaf of the working copy, the binding of a selected call or Agent
site of the frozen revision shown (when the working copy has no edits), and Extract for the nodes marked with
Shift+click (on a stored draft without unsaved edits; the panel offers to save one). A conversion sends the working
copy with it and becomes one step of the canvas history (`Editor.absorb`: the server already saved it, so the bar
reads "saved"); Undo puts back the exact prior node (the reply's `before`) with its wires, keeping the selection and
the viewport, and leaves an unsaved change to save. The new child opens in the Designer's dock as a second Designer
(same workspace), with the entry Agent selected. `ProjectTransfer` is folded under the project's component list
(**Export / import project**); an import opens the new project.

When no installed End returns the exported values of an extraction unchanged, the extraction ends the child with
the site-typed `core.project@1` End (as a conversion does).

## Running and debugging

**Launch** a frozen workflow revision with JSON values for its run inputs, in `normal` or `debug` mode, optionally
with an activation budget. In the Designer, the launch dialog (Run, Debug, F5, Ctrl+F5) asks for each typed input and
the rules before it launches ([User guide](USER_GUIDE.md)). A debug run takes rules:
`[{"id": "b1", "kind": "break", "site": "Loop/Review", "round": 1}]` (or `"kind": "assert"` with an `expr`, a
`severity` of `required` (default) or `warning`, and `pause`). An assertion's `check` is `threshold` (the default:
an `expr`, or `target` `operator` `expected` with an optional `unit`), `evidence` (the named `evidence` must be
present) or `recurrence` (a `hypothesis` operand already rejected in the same `context` warns once, on its first
recurrence). An assertion is `pass`, `fail`, `unknown` or `skipped` (its site never ran: an optional branch; a rule
may document its `applicability`). Unknown evidence is never a pass, and each piece of evidence is reported
`present`, `missing` (not produced) or `restricted` (produced but not readable by the plan's author, and then never
recorded). A failed warning is `fail` with `severity: warning`: recorded, it never holds the run or changes its
route. Each verdict names its operands' exact data versions (`refs`) and the rule version. A unit that does not
match the operand's type is refused at launch (`422 incompatible_unit`), before any run exists. `GET
runs/{id}/verdicts` returns `{verdicts, summary}`: the required counts, the first failure with its refs, the unknown,
skipped and warning verdicts, so a completed run keeps a failed required check visible; a required check that was
skipped without a documented applicability keeps the summary `unknown`. While a successor is held at a gate, the outputs already committed stay readable. A held
run shows **step / continue / stop**; Waits show **Approve / Refuse** or an answer field. The run view lists events,
values per Round, usage per attempt, and the recorded Round boundaries; a boundary can be forked with overrides
(preview first; the preview lists replayed and skipped effects).

A task attempt that outlasts its descriptor's attempt timeout on the store clock is retried as a new attempt of the
same operation on the same input versions; a result that arrives later for the timed-out attempt is recorded once as
a discarded `late` step and changes nothing. The attempt timeout is the run policy's (60 s; on a machine, 4 × its
`timeoutSeconds`), or for an Agent on a live Model the time its calls may take, when that is longer (**Live Models**
above). The timeout is the attempt's lease: a result that arrives at or after it is expired (also when it arrives
exactly at the deadline), and its reply is not reused by the retry. When another
worker moved the run on during an adapter call (a sibling arm's return), the worker rereads the run and commits its
result there if the operation, its attempt and its input versions are unchanged, without calling the provider again
(also when the reread ends after the lease, because the result arrived in time). Any other error while committing an
answered attempt fails the run `handler_error`. The attempt is never sent to the provider a second time. A result reported in another unit than the output port's
type (`NativeResult.units`) fails the run with `unit_mismatch` and no retry; nothing is converted.

A Wait that declares an external event (for example the perf Observe Wait, `pull_request.state_changed`) is
resolved only by its provider's delivery, never by a reply: `POST runs/{run}/replies` to it is refused (422
`external_event`) before anything is admitted, and the run view lists the Wait's `event` without reply controls.
The provider side is the project's **delivery inbox**, an operator / test-harness action that needs `admin` on the
project (authors and reviewers cannot use it):

| Route | Body → response |
|---|---|
| `POST /api/v1/studio/stores/{store}/projects/{project}/deliveries` | `{run, event, payload, deliveryId, requestId, observations?}` → `{run, deliveryId, event, inboxEvent, inbox, resumed, observations, deliveredBy, status, seq}` |

`event` must be an external event some installed Wait capability declares (`studio.reply`, and so approvals and
answers, never are: 422 `unknown_event`), and `payload` holds exactly that event's correlation fields as text (422
`bad_payload`), for example `{providerAccount, repositoryId, optimizationPrId}`. `run` names the project's run whose
synthetic world (its event channel) receives it. The optional `observations` rows (as in `…/observations`) are
recorded in the transaction that admits the delivery, so a merge's reported state and its notification land
together. The event then enters the engine inbox under `deliveryId`: it resolves the matching Wait now, or stays
`pending` for the Wait that registers later (the Observe inbox is durable from the pair's creation). A `deliveryId`
enters a run's world once: a replay returns the first answer (`replayed: true`), the same id with another body is
409 `delivery_conflict`; a `requestId` reused with another body is 409 `request_conflict`. Each delivery is kept as
an audit record (who delivered what into which run, the inbox event and the runs it resumed); an interrupted delivery
is completed by its replay.

A Wait whose `timeoutSeconds` (the core Approval and Clarification: 86400) passes takes its `timeout` route: the
server checks every 30 seconds and drives the run on; a reply sent after that is refused (409 `wait_closed`). A run
that ends while it waits (cancelled, failed or blocked) cancels its open Waits in the commit that ends it: the run's
`waits` and `questions` no longer list them and a reply is refused (409 `wait_closed`).
Continuing a debug run held at an Approval never approves it.

**Usage** (`GET …/runs/{run}/usage`) gives, per metric, `[subtotal, covered, eligible, total]`: `eligible` attempts
are those whose provider reports per request, `covered` those with a known value (a reported 0 is known), `subtotal`
the sum of the known values and `total` the subtotal only when every eligible attempt is covered; uncovered attempts
are listed under `missing`, and nothing is extrapolated or turned into 0. A repeated or cumulative report is counted
once. A provider that is one opaque host call (`usageScope: host`) leaves the figures and the provider request count
unknown (`requests.providerRequests` null; host calls and durations stay known). Where a provider names a
tokenizer, a separate `estimate` (for example `utf8-bytes-4@1`: one token per four bytes of the visible request and
reply data) says what it covers and omits; it is never added to reported usage and keeps no text. Cached input and
reasoning output are subsets, shown on their own.

A launch may ask for hard `limits`, e.g. `{"tokens": {"max": 1000, "strict": true}}`. No provider of this build can
bound tokens before a request is sent, so such a launch is refused before anything runs (422
`unenforceable_limit` at `limits.tokens`, naming the providers). The diagnostic's `alternatives` list the attempt
bounds the engine enforces, each a launch field: `budget` (node activations of the run's invocation tree, 1..512)
and `retries` (transient retries of one activation, 0..5, default 2: at most `retries + 1` attempts each).
`timeBound` is null: no time bound is offered.

## Machines

A workflow can be **assigned to a machine**: one of the server's Machines (the Machines view or
`[[development.hosts]]`; a bastion cannot be assigned), reached over SSH. The assignment holds the machine, an
`envScript` (sourced before every command there, e.g. the oneAPI and Python setup), a `workDir` (each run's commands
start in its own folder `<workDir>/<run>`; default `<the machine's work dir>/studio/<run>`) and `timeoutSeconds` (the
limit of one command, 60..86400, default 1800). In the Designer the run bar's **Machine** chip shows the assignment
and opens **Runs → Machine** (Assign / Run here); **runs on** at launch. A server or store without the assignment
routes shows no chip, and the Launch runs on this server.

An env script that is missing or fails ends the command (or the agent turn) before anything else runs there (exit
97, `WAW_ENV_FAILED` on stderr): the run stops `blocked machine_env_failed`. A command whose folder is missing ends
with exit 98 (`machine_cd_failed`).

| Route | Body → response |
|---|---|
| `GET …/definitions/{def}/machine` | → `{definition, assignment}` (null: this server); needs `read` |
| `PUT …/definitions/{def}/machine` | `{machine, envScript?, workDir?, timeoutSeconds?}` → the same; needs `edit`; an unknown machine or a bastion is refused (`machine_unknown`) |
| `DELETE …/definitions/{def}/machine` | → `{definition, assignment: null}` |
| `GET …/runs/{run}/machine` | → `{run, machine, calls}`: the machine the run runs on and every command and agent turn it ran there, in order |

A launch freezes the assignment into the run (`machine` in `GET …/runs/{run}`; forks keep it), so a later change
affects later runs only. A launch's own `machine` overrides it: a name, an object `{name, envScript, workDir,
timeoutSeconds}`, or `null` (this server). On a run with a machine:

- a task that acts on the machine (`machine.Remote`, e.g. the kbench machine tasks) runs its commands there and
  nowhere else. A run with no machine stops `blocked machine_required`. An unknown or unreachable machine stops it
  `blocked machine_unavailable`. Nothing falls back to this server. A task attempt may last
  4 × `timeoutSeconds`;
- an Agent on the live host agent-CLI provider runs its turn with the machine's own CLI (as of its last probe), over
  SSH, in the run's folder there, after the env script. The turn limit is the larger of the Model's and the
  machine's. The CLI is not asked for a read-only sandbox, because the folder is the run's work area. Whether the
  CLI is logged in on the machine is the machine's affair: a turn that fails is recorded as failed;
- every command and turn is recorded in `machine_call` (the command, folder, exit status, the tail of its output, the
  times) and listed under **On machine** in the run view; a command still running is listed without an exit status;
- `POST …/runs/{run}/replies` records and delivers the reply, then drives the run in the background, like a launch:
  it answers once the run rests or after 5 seconds with `status: running` (the machine job it unblocked goes on;
  `?wait=true` waits for rest). A retry with the same `requestId` answers `replayed` with the recorded admission and
  runs nothing again (the builder's client resends a timed-out request that has a `requestId`).

## Export and import

There is one document format, `agent-studio-project@1`, and one set of routes (`compose.py`, table above).
`GET /stores/{s}/projects/{p}/export` exports a whole project; `GET /stores/{s}/revisions/{rev}/export` exports one
revision: the same document with a `root` ({definition, revision}) and only the definitions it reaches through its
pins (also through their earlier revisions), each with its revisions up to the last one reached. Both are signed by
`digest`; a document changed after export is refused (`digest_mismatch`).

`POST /stores/{s}/imports` without `project` recreates the document as a new project (table above). With
`{project, document, name | into, requestId}` it imports the document's root workflow revision into that project of
the same store: as a draft of a new definition (`name`, else the root's name) or a new draft of the existing
definition `into`. The copy keeps the exact revisions the root pins, so the import is checked as a whole and refused
(422 `import_invalid`, every diagnostic listed at its call site, nothing written) when the document is unsigned or
changed (`digest_mismatch`), a pinned revision is not in this store (`missing_pin`) or has other content than the
exported one (`dependency_changed`), belongs to another project (`foreign_dependency`) or is not readable by the
importer (`unauthorized_dependency`), the name is taken (`name_taken`) or the draft would call itself (`call_cycle`
at the call site, with `cycle`: the steps {definition, name, revision, site}). `POST /stores/{s}/imports/preview`
(same body, either mode) runs the import and undoes it: `{valid, code, diagnostics, plan}` (the plan lists the
root's dependencies by site); nothing stays written.

A **fork preview** (`POST runs/{id}/fork/preview`) names `round` and `side` (`before` restarts at that Round's entry;
`after` needs the committed repeat into the next Round, so a terminal Round only offers its own start) or `select`
(`{run}` of a nested invocation: the preview offers the enclosing outer Round and how much work it repeats, and
returns no token). Overrides are typed and bounded: `overrides` (Loop slot values at the boundary), `inputs` (run
inputs from the boundary forward; earlier decisions keep their values) and `observations` (simulated rows only the
branch reads, labelled `simulated`) and `sites` (exactly one call site of the root revision, e.g.
`{"nodes.Steps/Second.handler": "<agent revision>"}`, bound to another revision; checked like any rebinding with the
binding preview, so an incompatible target is `incompatible_revision` and the current one `unchanged`; the branch runs
a hidden archived revision of its own with only that pin changed, so no project head moves). Anything else (a budget)
is refused before anything is written, and so is a boundary whose recorded versions are missing or corrupted
(`missing_snapshot`). The boundary is sealed inside the Round-entry transaction, so a crash leaves either no entry and
no boundary or both. When the run is not at a sealed boundary (`after` a Round whose repeat is not committed yet),
the preview returns `unsafe_boundary` with its `blockers` (an unresolved protected `write`, a pending `wait`, an open
`join` with its pending arms, an in-flight `call`, a held `gate`, else `unsealed`), no token and an explicit `offer`
of the Round's start, which is never taken on its own; `GET runs/{id}/fork/entries` lists every entry with its state.
A root without a Loop of its own (a flat caller, e.g. an intake clarification that calls the business Loop) is forked
with `select: {run: <the invocation owning the Loop>, round}`: its boundary also seals the caller frames, and the
branch restores them as fresh waiting frames (fresh caller operation and invocation, the imported caller values, the
pinned bytes and release of the source invocation) without asking the intake again; Waits reached in the suffix,
approvals included, belong to the branch. Every preview and lineage lists the release's external `dependencies` (models,
providers, tools) with their declared `version`, `unknown` where none is declared, and `reuse: "none"`: every reached
call of the suffix is dispatched again, also with inputs identical to the parent's. Confirming (`POST runs/{id}/fork`
with the token and a request id) creates one branch per request id, also when retried after the token expired; a
consumed token conflicts. `GET runs/{id}/fork/lineage` shows a branch's parent, boundary, overrides, the imported
versions with their origin and the inherited prefix apart from its own work; `GET runs/{id}/fork/diff` aligns a
branch with the run it was forked from by Round (inherited Rounds resolved from their owner) and names the missing
steps, the first changed operand and each side's requested and effective exit. It is the general run comparison's
Round alignment (`debug.align_rounds`, the `steps` of [Compare runs](#running-and-debugging)) with its sides named
`source` and `fork`; only the check that the run is a branch is its own. The lineage, the diff and the comparison's
`steps` need only `read` on both runs and show values as the actor may see them now: without `review` a restricted operand or override (also one derived
from a restricted value) is a placeholder, is not compared (a hidden change is never named as a change) and the
lineage withholds the `overrideDigest` that would confirm a guess. In the event log (and so in the run export) the
call and return of an invocation whose workflow is hidden from the actor name no handler or workflow.

A Wait descriptor may name `deadlineBy`, a Number input (`port`) or a field of a record input (`port.field`)
carrying an absolute deadline: a Wait reached again (another Round, another operation) then keeps that original
deadline instead of starting a new one.

The debugger (`studio/debug.py`, routes in `studio/routes_debug.py` under `/api/v1/studio/stores/<store>`):

- **Rules.** A rule matches a site (`Loop/A`), optionally one call path (`"call": "Loop[2]/A"`), one Round and one
  workflow revision. Before rules see the bound inputs, after rules the committed outputs. A conditional break
  (`expr`) holds only when its condition is true; an unknown operand never holds. Matching rules are evaluated in id
  order, and one gate carries all of them (`reasons`). A retry attempt is held again only by a `perAttempt: true`
  rule. An after-phase verdict or hold commits in the same transaction as the step's outputs.
- **Gates.** A gate is held once per (rule, checkpoint) and labelled with its scope: `arm` (the Fork and arm),
  `invocation` (call path and depth) or `run`. `POST runs/<id>/commands` takes `continue` or `stop` with a `gate`
  and a `requestId`. A replay returns the first answer (`replayed`). A second command for the same gate is
  `gate_consumed`, an unknown gate `stale_command`, an old `head` `stale_head`. A command at or after `expiresAt`
  is `gate_expired`, which fences the gate and cancels the run. `GET runs/<id>/gates` lists the held gates.
- **Step.** `POST runs/<id>/step` with `mode` `into`, `over` or `out` (Out is refused at the root with
  `step_out_at_root`):
  - Into a call stops at the child's first activation, before its dispatch.
  - Into or Over a leaf stops at the successor and shows the leaf's committed result (`stepResult`).
  - Over a call waits for the call's return.
  - Out stops at the parent's successor after it consumed the child's result.
  - Into a Fork holds the first newly enabled arm.

  The step intent is stored with the releasing gate. An earlier rule interrupts and clears it (`interrupted`). A
  Wait suspends it and keeps the Wait's original deadline across restarts. `GET runs/<id>/step` says where the step
  stands: `held`, `interrupted`, `waiting`, `released`, `pending` or `ended` (with the terminal status).
- **Run-wide hold.** `POST runs/<id>/hold` stops new dispatches in the whole run tree and lists the work already in
  flight (`inFlight`). Waits still settle. Continue releases it.
- **Cuts.** `GET runs/<id>/cut?at=` shows the run at one commit: its events, each invocation's position, the data
  versions committed by then and the verdicts.
  - Without `at`, the cut follows the latest commit (`live`).
  - `POST runs/<id>/pin` returns an opaque `cut` token (run, cursor, optional `focus` version) that later reads
    keep exactly. Only `newer` (activity after the cut) changes.
  - `GET runs/<id>/history?at=&direction=prev|next` moves one commit back or forward.
  - `GET runs/<id>/cuts/compare?a=&b=` lists what happened between two cuts.
  - `POST runs/<id>/watch` reads committed values (`pending` when nothing is committed yet).
  - `GET runs/<id>/producer/<version>` traces a value back, each link with its control cause and its `how`:
    `copy` (with the `predicate` and the selected `path` that routed into the Round), `projection` (the caller's
    `mapping` and the `child`), `result` (a sealed child result), `computed` (the step and its inputs) or `imported`
    (a branch's value at its cutoff, with its `origin`; the chain continues in the source run).
  - `POST runs/<id>/navigate` moves a selection without changing the run: `open` (an `event` cursor or a data
    `version`, optionally at a `cut`), `producer` (of the selected version, or of the selected step's input `port`),
    `back`, `previousRound` / `nextRound` (the same node of the same call in the neighbouring local Round), `parent`
    (the caller's call step), `view` (`combined`, `data`, `computation` or `control`) and `live`. The answer has the
    selection (invocation, call path, Loop, Round, node, attempt, parents), its pane and a `selection` token that
    carries the cut and the back stack (at most 32): a view change keeps both. `409` `no_parent`, `no_round`,
    `no_back` or `no_producer` when there is nowhere to go.
  - Event pages never end inside a checkpoint.
- **Back to a draft.** `POST runs/<id>/draft` opens a draft from the run's revision.
- **Compare runs.** `POST /compare` with `a` and `b` takes a run id or `{run, callPath?, loop?, round?}`, so you can
  compare two runs of the store, two invocations or two Rounds of one run. Each side needs read access. The result
  aligns them by stable id:
  - pins and data, with value, unit and type changes (a unit change is never compared as a value; a renamed label
    is the same field)
  - per-Round values and the first differing one
  - added, skipped and rerouted work
  - changed node mappings and handlers (`projections`)
  - the verdicts of each rule by occurrence (`verdicts`)
  - the Round and node alignment of both trees (`steps`: per Round the steps only in one side, the first changed
    operand and the requested and effective exit; the fork diff is this alignment)
  - the final status of each side

  Every debugger read (cuts, pins, history, producer, navigation, comparison) leaves out invocations hidden from the
  reader and withholds the values it may not read.

## Messages and clarification (Run Time)

A workflow whose run input is a `UserMessage` record (`{text, attachmentRefs, contextRefs, locale?}`) or a
`MixedMessage` can be started from a message instead of JSON. For `MixedMessage`, `message` can also include `items` in the
[Designer discussion](#designer-discussion) format. Every message names its target explicitly: `runtime` runs the selected frozen
revision (never silently the newest); `design` is refused with `design_time_unavailable` and changes nothing. The
text is frozen byte for byte as an input version (origin `message`, or `correction` with `correctionOf`) and the run
is launched with the message's `requestId`: a lost response retried with the same id returns the same run, another
body under the id is `request_conflict`. Attachments are input versions of this project with a document value
(`{mediaType, text}`, at most 128 KiB); URLs and other projects' values are `reference_not_granted`, a context run
the sender may not read is `context_denied`. Nothing in the text is fetched, executed or treated as authority.

Reinstall the `intake` pack in existing stores to add `MixedMessage` without changing the installed
`UserMessage` type or any frozen revision. To use a Prepare loop with mixed inputs, select **Open (mixed message)**
(`intake.open-mixed@1`) and connect its `MixedMessageHistory` to the interpreting Agent. The request keeps its
items on each round. Each document also has its own history entry (`kind: document`, version
`<inputVersion>#items[i]`). Quote offsets are byte offsets within that document. A quote cannot span two
documents, and a picture cannot supply a text quote. Clarification answers remain text and references.

`items` are inline inputs, separate from `attachmentRefs`. Both **Interact** and **Launch** freeze them in
order. A frozen `MessageItem` contains `name`, `mediaType` and either the document's `text` or the picture's
`sha256` and `bytes` (byte count). Reuse the input version ID to run the same value again. Supply the picture
as a data URL again when creating a new version. Project readers can retrieve a single item with
`GET /stores/{name}/inputs/{ver}/items/{index}`. Documents are served as plain text. A correction carries only
the items submitted with that correction. A live agent receives the pictures referenced by its input from the
run; choose a CLI and model that accept images.

A graph may interpret the message: the author draws a Prepare child (its own Loop: Open → Interpret → Validate →
Choose → Seal | Ask → Append | Limit | Unavailable | Expire), whose Interpret site is any Agent or Workflow Agent that
proposes candidate fields with their exact quotes. Validate checks every quote against the message bytes, applies the
contract's aliases, units and corrections, and decides ready / ask / limit / unavailable; the proposal never decides.
`maxReplies` N permits at most N questions and N + 1 interpretations; an unanswered question times out after
`windowSeconds` (`clarification_timeout`); exhausted replies return a partial `clarification_limit` result with the
open fields; a denied local repeat returns `budget_exhausted`. No business node runs before the task is ready.
A contract field may name other fields in `unless`: it is then required only while none of them holds a value (a
selected profile supplies the device and workload, say). With `profileFields`, a complete task is matched against the
supplied `TaskProfiles`; no match is `unavailable` (`profile_unavailable`, gap `profile`), never a substitute.

A question belongs to one Clarification Wait. Exactly one admissible answer is accepted per question (a second
respondent gets `answer_slot_taken`); the answer is frozen as its own input version and continues the same root run.
An approval wait cannot be answered with text, a clarification cannot be answered through the approval/reply route
(`wrong_purpose`), and debug commands never answer anything. Losing `read` or `answer` between admission and
resolution fences the answer and fails the run with `access_denied`.

| Route (`/api/v1/studio/stores/{store}`) | |
|---|---|
| `POST /messages[?wait=true]` | `{target, project, revision, port?, message, requestId, mode?, plan?, budget?, correctionOf?}` → 201 `{run, inputVersion, digest, origin, status}` |
| `GET /runs/{run}/questions` | the open questions: wait, questionId, revision, subjectDigest, deadline, fields, prompt, turnsLeft |
| `POST /runs/{run}/waits/{wait}/answers` | `{requestId, questionId, expectedWaitRevision, subjectDigest, answer: {text, attachmentRefs}}` → 202 receipt |
| `GET /runs/{run}/transcript[?cut=N]` | message, question and answer items at their event cursors and the result with the operation that ended the run (its End, or the step that failed or blocked it; none when it stopped between steps) and that node's path; reading sends nothing |

The Interaction Panel (`frontend/src/components/StudioInteractionPanel.tsx`, API `studioInteractionApi.ts`) is the
**Interact** tab of the Designer's dock. It stays mounted across tab changes and dock collapse, preserving the
conversation and in-progress answers. **Start run** creates a run; **Answer** continues one. The composer identifies the workflow and its frozen revisions (newest first; a selected older
revision is never replaced by a newer one), Run Time as the only enabled target, the transcript of the current run,
one answer box per open question and the run's other pending actions (an approval, with its grant) listed apart with
no answer box; a run read as ended shows neither, even beside questions read just before its end. The result names its End operation and opens the run on that node; a failed or blocked run's result
names the step that ended it and opens there (**open run** at the node where it stopped when no step ended it, e.g.
cancelled or out of budget). The unsent text is kept per store,
project and workflow (session storage): it survives switching projects and is never offered to another workflow. A
refused refresh (403/404) clears the shown transcript and questions and stops refreshing.

## KernelBench B580 optimization

The `kbench` pack and `scripts/kbench_studio.py` turn the kbtorch-optimize-case workflow (one kbtorch case, one target
workload, at most 5 iterations, the goal R = t_proj / time >= 0.85) into an authored Studio project, in the order of
the kbtorch prompt (`scripts/b580/prompt_template.txt`): the design is sealed before code, the final build and its asm
come next, the blind prediction is made from that asm and sealed against the kernel sha, and only then is the kernel
timed. The Studio runs the order and its gates; everything that needs the B580 is a **handoff**: the run waits with a
request, and a person (or an agent CLI they run on the B580 host, e.g. with the kbtorch skill) answers with the
evidence as a typed JSON record. No measurement is ever produced by the Studio.

**Build the project** (only authoring operations: install the pack, create a project, freeze the Skills, Models,
Agents and two workflows; it prints the revision ids):

```bash
# a sandbox store, built and run once on the bundled fixture evidence
.venv/bin/python scripts/kbench_studio.py --db /tmp/opencode/kbench/studio.sqlite3 --demo
# a sandbox store, built and run once by replaying a finished kbtorch run directory (labelled archive)
.venv/bin/python scripts/kbench_studio.py --db /tmp/opencode/kbench/replay.sqlite3 --replay RUN_DIR [--public KBTORCH]
# a store of the running server (through its routes; the token is never printed)
.venv/bin/python scripts/kbench_studio.py --server auto --store kbench
# the same, with the Design and Predict Agents on a live agent CLI ([workflows] live_models)
.venv/bin/python scripts/kbench_studio.py --server auto --store kbench --live opencode
# the same, with Design and Predict as handoffs answered outside the Studio (no Agents)
.venv/bin/python scripts/kbench_studio.py --server auto --store kbench --handoffs
```

`--db` uses the store file in the script's own process: only for a store no running server has open.
`--server auto` reads the server's address and token from the configuration (`WAW_CONFIG` when set, e.g. an agent
worktree's) and initializes the store if it is new. Who designs and predicts is a literal of the loop (`authors`) and
is stamped on every attempt:

- default `dry-run`: the Agents use the deterministic expression provider and a dry-run Skill (a placeholder design
  per iteration, and a prediction between t_proj and the best time); they call no model and the report is never live;
- `--live PROVIDER[:MODEL]` (`live-agent`): the Agents pin `provider.host-cli@1` and a Skill with the same
  instructions and no dry-run expressions;
- `--handoffs` (`handoff`): Design and Predict are handoff Waits too (a Brief task writes the design request);
- `--replay RUN_DIR` (`archive`): the handoff project, run once; every handoff is answered from the files of a
  finished kbtorch loop directory (`13_design.json`, `13_prediction.json`, `kernel.h` and the log's asm gate, the
  paired `runner_iterN[_nocomp].json`, `check_full_iterN.json`, the measured counters and `design_asm_check`, the
  hypothesis of a continued gap, and for the final handoff the runner and full check named by `result.json`'s
  `sources` and the `steps verify` line recorded in `agent_report.md`). The baseline sha and `case.md` are read from
  `--public` (the kbtorch checkout, default `~/project/kernelbench-torch`). Only the inputs of each step are read,
  never the archive's own comparisons, outcomes or stops: the Studio gates decide. Files are read and hashed only;
  no archive code is imported or run. The replay refuses a run that is not on a B580 (`result.json` and
  `00_device.json`), a prediction the log does not mark `blind`, an iteration without a recorded asm gate, and a final
  record whose tree on disk does not hold: `best/` and `candidate/` must be the same source tree, its `kernel.h` the
  kernel the Studio accepted, result.json's candidate sha256 and the files of the accepted `iterN/`, and a numbered
  scoring runner or full check (`runner_iterN.json`, `check_full_iterN.json`) must be of that iteration. A step the
  archive has no usable record for leaves the run waiting at that handoff and prints why. Nothing of the archive is
  committed or shown to a model.

**The workflows.** *KernelBench B580 optimize* (launch it with a `case` input of type `KbCase`): Open case (budget
1-5, goal in (0, 1], tolerance >= 0.5 %, the target among the workloads; else `failed invalid_case`) → **Projection**
handoff (`KbProjection`: bytes or flops per call, BW or peak, the launch latency L measured on the device, t_proj) →
**Baseline** handoff (`KbBaseline`: SYCL or Triton, the baseline kernel's sha256, its runner time, the Steps 6-12
report and counters, the case notes) → Projection gate (t_proj within 2 % of L + bytes / BW, or L + flops / peak,
and not below L; else `blocked projection_inconsistent`) → the child workflow *KernelBench iteration loop* → Close →
**Final** handoff → Report. A root handoff unanswered in 7 days ends `blocked handoff_timeout`. The loop (a Loop of at
most 5 iterations; the case's budget stops it earlier) runs per iteration:

| Step | Kind | What it enforces |
|---|---|---|
| Design | Agent or handoff | One `KbDesign`: `verdict` lever / no-lever / unremovable / no-theory, the lever, its theory and derivation, the asm `properties` it relies on, the parameters it leaves `undetermined`. It sees the case, the projection, the baseline (runner time, diagnosis report, counters, case notes) and the state (every earlier attempt and reviewed hypothesis), never a timing of this version. |
| Seal design | gate | Seals the design (digest of case, iteration, authors, design) before code; a lever needs a theory, a derivation and properties. No lever at the goal in iteration 1 with a deliverable SYCL baseline → `goal` (the baseline delivered; at the goal otherwise → `knowledge-gap`); unremovable below the goal → `unremovable-gap`; no theory → `theory-gap`; other no-lever → `knowledge-gap`. |
| Build | handoff | `KbBuild`: the final build after the asm gate: a real kernel sha256 (64 hex), the non-empty asm and evidence, the design revisions; must cite `designDigest`. |
| Predict | Agent or handoff | The blind `KbPrediction` from the sealed design and the build's asm: the time basis, a time range, one tier per counter (hard, spill, traffic, instruction), the asm evidence and the rationale (all required). |
| Seal prediction | gate | Seals the prediction against the design digest and the kernel sha, before timing. |
| Timing | handoff | `KbTiming`: the paired runs (candidate and its baseline, batch spread, compression on and off), the judged basis (the prediction's), the full check of every workload, fix attempts (<= 3); must cite `predictionDigest` and `kernelSha`. |
| Re-diagnosis | handoff | `KbDiagnosis`: the measured counters (a per-kernel value as `name[kernel]`; every judged tier measured) and the `design_asm_check`; must cite both. |
| Compare and accept | gate | R = t_proj / time on the judged basis; the time against the range ± max(spread, tolerance, 0.5 %); hard and spill tiers exact, traffic within 2 % (a direction under 10 % of the call's DRAM bytes recorded only), instruction recorded; the asm as kbtorch judges it (a property the compiler denies is `compiler-limited`). Accepted = correct on every workload and no run slower than its paired baseline. |
| Stop rules | gate | In order: incorrect → `correctness`, a counter outside its tier with a missing property, or a missing property → `implementation-gap`, a counter outside its tier → `model-gap`, the time outside the range → `prediction-gap`, an accepted match at the goal → `goal` (never a slower version), an undetermined parameter → `knowledge-gap`, the budget used → `budget`, else the next iteration. An accepted version becomes the best (the last accepted kernel). |
| Review | handoff | Only with the case's `continueGaps` and budget left, after a `model-gap` or `prediction-gap`: `KbReview` `continue` with a hypothesis and its evidence (the loop goes on, the hypothesis kept on the attempt) or `stop` (the gap is the stop). A review not labelled `b580-run` makes the run not live. |

Each handoff request (shown on the open Wait in the run view and in `GET …/runs/{run}`) says what to do and ends with
the values the reply must cite (`designDigest=…`, `predictionDigest=…`, `kernelSha=…`). Answer in the run view (the
answer field takes the record as JSON) or with `POST /api/v1/studio/stores/{store}/runs/{run}/replies {wait, value,
requestId}`. A reply of the wrong type is refused 422; one that cites another digest or kernel, a build without a
real sha or asm, a prediction without evidence, rationale or tiers, a timing with more than 3 fix attempts or on
another basis, a re-diagnosis that leaves a judged tier unmeasured, or (with the case's `requireLive`) any
record not labelled `b580-run` is **fenced**: nothing is recorded and the Wait stays open (a design by dry-run or
archive authors ends the run `blocked not_live` at Seal design). The answering principal is stored as `attestedBy`,
whatever the reply says.

**The final verification.** Close asks for the delivered tree: the last accepted kernel, the SYCL baseline when no
version was accepted, or nothing (a Triton baseline and no accepted version: `delivered: false`, no synthetic best).
The `KbFinal` reply must cite that `kernelSha`, give the paired runner (baseline and candidate medians, spread) and
the full check of every workload (all correct), a `steps verify` output whose first line is exactly `OK: run
deliverables consistent`, and not be slower than its baseline; anything else is fenced.

**The report** (`KbReport`, the run's output; the fields of the kbtorch `result.json`): `stopCategory`, `stopWhy`,
`delivered`, the delivered kernel and its iteration, `baselineUs` / `candidateUs` / `speedup` / `efficiency`
(t_proj / candidate) from the final runner (null when nothing is delivered), `ratio` (R of the best version on the
judged basis, e.g. compression off), the runner, full check and verify line, the reviewed hypotheses and every
attempt with its digests, tiers, comparison and outcome. The status is completed for `goal` with a delivered tree,
partial otherwise. `live` is true only when every record (gap reviews included) is labelled `b580-run` and no design
or attempt was by dry-run or archive authors;
otherwise `notice` begins with **NOT LIVE** and says why. The `--demo` evidence
(`tests/fixtures/studio/kbench-fixture.json`) is labelled `fixture` throughout and ends `goal` at iteration 2 with
`live: false`: it checks the wiring, it is not a B580 result.

### Machine mode: measured on the B580 machine

With `--machine NAME`, the builder makes the **machine project** and assigns it to that machine (see
[Machines](#machines)). The machine tasks then run kbtorch itself on the machine over SSH, instead of the handoffs
that report measurements. Every command runs from the kbtorch checkout `repo` (a run input) after the env script,
with `$repo/src` put in front of the machine's `PYTHONPATH`; whatever the env script set stays after it. The machine
tasks label their records `b580-run` with `attestedBy: machine:<name>`, and only after the machine reported an Arc
B580 (else `blocked not_b580`):

```bash
.venv/bin/python scripts/kbench_studio.py --server auto --store kbench --machine arcs0004 \
  --env-script /path/on/the/machine/env.sh --live opencode        # or --handoffs, or neither (dry run)
# the same, and launch one run and follow it
  … --launch --repo /path/on/the/machine/kernelbench-torch --case add-constant-001 --workload i32_16M
```

Root: **Probe** (the case, the device, the run directory `<run folder>/kbench-<case>` with the run's own copy of the
case's public folder, `cases/<case>/public`; the device-bw table as `00_device.json`, measured with
`kbtorch.profile device-bw` when none is cached; `kbtorch.profile list`, whose rows are the case's workloads (a
launch may leave `workloads` empty and `workload` "": every listed workload, and the last measured one as the
target); whether unitrace is there) → Open → **Bytes** (an Agent or handoff
`KbBytes`: the minimum bytes read and written per call, or flops and the peak, with the derivation) → **Projection**
(`kbtorch.profile t-mem` measures the bandwidth at that read fraction and the latency; t_proj; writes kbtorch's
`04_projection.json`) → **Baseline** (the baseline copied into the candidate slot of the run's copy;
`runner_baseline.json`, the baseline's counters with `kbtorch.profile collect` into `iter0/`, case.md) → Projection gate → the loop → Close → **Final** → Report. The loop:

Design → Seal design → **Implement** → **Build** → Predict → Seal prediction → **Timing** → **Asm check** →
**Re-diagnosis** → Compare → Stop rules.

- **Implement**: an Agent on the machine writes `public/candidate/kernel.h` through the asm gate. A handoff instead
  replies with a `KbKernel`: the source, or "" when the file in the slot is final.
- **Build**: `iterN/kernel.h`, then DumpZEBin and `ocloc disasm` of the case's kernels into `iterN/asm`, the sha256
  and kbtorch's census. Nothing is timed. A kernel that does not compile stops the run `blocked build_failed`.
- **Timing**: after the seal. It checks that the slot holds the sealed kernel, then runs
  `runner --full --check-only --keep-going` (an incorrect version stops the run `blocked candidate_incorrect`) and
  the paired runner on the target with compression on and off.
- **Asm check**: an Agent or handoff writes the design_asm_check.
- **Re-diagnosis**: `kbtorch.profile collect --no-stall --no-asm` into `iterN/`. It gives the DRAM bytes (on and
  off), kernels per call and, per kernel, the GRF mode, private and spill bytes and the occupancy.

Every build, run and collect uses the run's copy, so the checkout's `cases/<case>/public/candidate` is never
changed and two runs of one case on one machine do not share a slot; the private folder is never copied. The
**Final** step puts the delivered kernel into `best/` (the delivered tree) and the copy's slot, checks its sha256, and runs the full check
and the paired runner. Its `verify` begins `MACHINE VERIFY OK` and lists these checks. kbtorch's `steps verify` is
not run: it checks a kbtorch RUN_DIR (log, result.json) that the Studio replaces with its run record.

A counter the machine does not measure (a group it does not expose, or no unitrace) is left out and named in the
evidence, never filled in. A judged tier without a measured value is `not-measured`, never a match, and the
attempt's `counterOutcome` is then `not-measured`. Such an attempt never reaches the goal, whatever its R: the stop
rules go on (to the budget, whose `stopWhy` names the counters that were not measured). A collect that fails keeps
its console in `iterN/collect.console.log` and its tail in the evidence.

The report is live only with live or handoff authors (the case's `requireLive` is set for them). A dry-run machine
project measures on the machine, but its designs are placeholders.

Not modelled: Fast mode's choice of the target among tied workloads (the case names the target), the fix-attempt
loop and prediction revisions (done on the B580 host before the Timing reply, which reports the attempts), the known
measurement artifacts (the host's `kbtorch.steps compare` applies them; report the counters it judged) and the
`--full` mode.

## Command line

```text
python -m backend.app.studio [--store NAME | --db FILE] [--server URL|auto] COMMAND
  doctor | migrate | seed | init | status | path | reset        store administration (M0)
  enqueue --key K --value N | read ID | serve-probe [--port P]  the M0 diagnostic probe
  stores                                                        every store and its status
  packs | install-pack PACK...                                  capability packs
  projects | sources --project ID [--add FILE]                  projects and source collections
  manifest --out DIR [--dist DIR]                               frozen build and catalog manifests
```

With `--server`, `stores`, `status`, `init`, `reset`, `packs`, `install-pack`, `projects` and `sources` are sent to
that running WAW server (`auto`: the configured one), signed in with the configured access token, which is never
printed. Use it whenever the server is running: the server keeps each store's engine open, so a store must not be
reset from a second process.

`manifest` writes `build-manifest.json` (every source, migration, lock, harness and fixture file and, with `--dist`,
the UI build: path, size, SHA-256) and `catalog-manifest.json` (packs, implementations, providers, tools, grant
ceilings), and prints `buildSha256` / `catalogSha256`: the SHA-256 of each manifest's exact bytes.

## MS1 candidate

`scripts/studio-candidate.sh` prepares the installed WAW service for the trials: `stores` creates the stores
`author-wiki`, `author-perf` and `diagnostic`, each with `core` plus every capability pack of the build; `reset STORE`
re-creates one; `status` shows the server and each store's packs and projects; `manifest` writes the frozen
manifests to `<state_dir>/agent-studio/manifests/`. It writes nothing outside `<state_dir>/agent-studio/`, and while
the server runs every store change goes through the server (`python -m backend.app.studio --server auto …`).
`STUDIO_CANDIDATE=DIR` runs the same commands against a sandbox (own config, UI build, state and port, plus
`build` and `start`) for tests. See [studio/ms1/README.md](studio/ms1/README.md) for the exact launch, reset and
trial steps.
