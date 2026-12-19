# Workflows: the visual agent workflow engine

**Agent Studio → Workflows** is where you edit and run *workflows*: versioned definitions made of agents, tasks,
waits, bounded loops and an end node, executed by a durable engine. It implements
`Agent_Workflow_Implementation_Requirements_v4.md`. Two templates ship with it, **Wiki evidence review** and
**Kernel performance optimization** (revision 4, node registry `reference@4`). Each comes with seeded fixtures that
run with no credentials, no network and no GPU.

> **Synthetic data.** Fixture runs use scripted models, a synthetic versioned source store, a fake benchmark runner,
> a fake GitHub and a virtual clock. Every number, source, PR and commit in a fixture run is made up. The UI shows
> these runs with a **FIXTURE · … · synthetic data** badge, and live runs with **LIVE**.

## Contents

- [Quick start](#quick-start): setup, launch, verify
- [Results](#results): per-case results of the fixtures and the acceptance tests
- [The definition format](#the-definition-format): schema 2, releases, the portable project
- [The node registry](#the-node-registry)
- [The executor](#the-executor)
- [Fixtures](#fixtures)
- [Live adapters](#live-adapters): configuration, and the live integrations nobody has verified
- [Native workflows (schema 3 / 4) and the Data editor](#native-workflows-schema-3--4-and-the-data-editor): the
  profile demonstration
- [The component library](#the-component-library): find, publish a Skill revision, adopt it at one caller, archive
- [Composition](#composition): child workflows, their invocations, dependencies, extraction and recovery
- [Agents placed in a workflow](#agents-placed-in-a-workflow): the Agent stencil, its spec, validation, live runs
  and pins
- [Live model profiles](#live-model-profiles): the host's agent CLIs as a model adapter, the isolated check, live
  native runs
- [V7 qualification](ACCEPTANCE.md): every case of the requirements package with its verdict, the integration
  matrix and the author demonstration
- [HTTP API](#http-api)
- [Where the code is](#where-the-code-is)

## Quick start

From a fresh checkout (Python 3.11+, Node 18+; no credentials or GPU needed):

```bash
# setup (once): the pinned Python dependencies and the UI build
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock && .venv/bin/python -m pip install -e . --no-deps
(cd frontend && npm ci && npm run build)
# or all of it, plus the config file and the access token:  scripts/setup.sh --workspace /path/to/your/wiki

# verify: every revision-4 fixture end to end, with the trace oracle (prints PASS / FAIL per case)
.venv/bin/python -m backend.app.workflows run-fixtures
.venv/bin/python -m backend.app.workflows run-fixtures --release all          # also the 11 reference@1 fixtures
.venv/bin/python -m backend.app.workflows run-fixtures perf4 wiki4-withheld --json

# verify: the acceptance tests (§8: ENG, ISO, CFG, WIKI, PERF, REC and the trace oracle)
.venv/bin/python -m pytest -q tests/backend/test_workflows_engine4.py tests/backend/test_workflows_wiki4.py \
  tests/backend/test_workflows_perf4.py tests/backend/test_workflows_api4.py tests/backend/test_workflows_live4.py
.venv/bin/python -m pytest -q tests/backend/test_workflows.py                # reference@1 (earlier pinned runs)
(cd frontend && npx playwright test -g "Workflows:")                         # the editor and the run view

# check a file: a portable project, an export bundle or a bare definition (schema 1 is converted, and reported)
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/templates/kernel-performance-optimization.json
.venv/bin/python -m backend.app.workflows schema workflow-schema-2           # print a shipped JSON Schema
.venv/bin/python -m backend.app.workflows manifest --release reference@4     # handlers, roles, Skills, digest

# launch: the app server (the workflow engine starts with it and resumes unfinished runs)
scripts/start.sh                  # foreground; or scripts/service.sh install for a background user service
```

`run-fixtures` exits 0 only if every case ends with its expected status and exit reason **and** matches its
checked-in trace. A failed case prints the first divergent transition (see [Results](#results)). It uses a
temporary database and leaves no state behind.

In the app: click **Agent Studio** in the activity bar. Under **Workflows**, pick a template, click **+ Add**, then
open the **Runs** tab and click a **▶ fixture** button.

## Results

Measured on this checkout with the commands above.

**Fixtures** (`run-fixtures --release all`): **55 of 55 as expected**, 44 on `reference@4` and 11 on `reference@1`.
13 cases have a hand-written trace, and all 13 match (`trace oracle: match`). No case diverged. When one does, the
line names the first divergent transition: its section, its row, the field, and the actual row. Here is the output
for a copy of the `perf4-limit1` trace edited to expect a rejection at the gate:

```
FAIL perf4-limit1 [reference@4]: partial / budget_exhausted at iteration 1 · trace oracle: accepted row 4, field
outcome: expected 'rejected', actual 'accepted' (actual row {'iteration': 1, 'node': 'optimization_loop.validate',
'outcome': 'accepted', 'to': 'optimization_loop.create_prs', 'kind': 'node', 'ids': {…, 'head': 'h1', …}})
```

| case | release | ends | iteration | trace |
|---|---|---|---|---|
| `wiki4` | reference@4 | completed / approved | 2 | match |
| `wiki4-withheld` | reference@4 | partial / unresolved_evidence | 4 | match |
| `wiki4-late-change` | reference@4 | completed / approved | 2 | — |
| `wiki4-stale-overreach` | reference@4 | completed / approved | 2 | — |
| `wiki4-rework` | reference@4 | completed / approved | 2 | match |
| `wiki4-partial` | reference@4 | partial / unresolved_evidence | 3 | — |
| `wiki4-regenerated` | reference@4 | partial / unresolved_evidence | 4 | — |
| `wiki4-omitted-decision` | reference@4 | failed / invalid_output | 1 | — |
| `wiki4-researcher-read` | reference@4 | failed / invalid_output | 1 | — |
| `wiki4-reused-record` | reference@4 | failed / invalid_output | 2 | — |
| `wiki4-dependencies` | reference@4 | partial / budget_exhausted | 1 | match |
| `wiki4-dependency-cycle` | reference@4 | failed / invalid_output | 1 | — |
| `wiki4-escalation` | reference@4 | completed / approved | 2 | — |
| `wiki4-injection` | reference@4 | completed / approved | 2 | — |
| `wiki4-private-marker` | reference@4 | completed / approved | 2 | — |
| `wiki4-scope-marker` | reference@4 | failed / invalid_output | 1 | — |
| `wiki4-crash` | reference@4 | completed / approved | 2 | — |
| `perf4` | reference@4 | completed / target_met | 2 | match |
| `perf4-rejected` | reference@4 | completed / target_met | 3 | match |
| `perf4-goal76-limit1` | reference@4 | completed / target_met | 1 | match |
| `perf4-limit1` | reference@4 | partial / budget_exhausted | 1 | match |
| `perf4-head-revalidated` | reference@4 | completed / target_met | 2 | match |
| `perf4-boundary` | reference@4 | completed / target_met | 1 | — |
| `perf4-guard-205` | reference@4 | partial / experiment_budget_exhausted | 2 | — |
| `perf4-merge-guard-205` | reference@4 | blocked / post_merge_verification_failed | 1 | — |
| `perf4-met` | reference@4 | completed / target_met | 1 | — |
| `perf4-one-slot` | reference@4 | partial / experiment_budget_exhausted | 2 | — |
| `perf4-71-70` | reference@4 | partial / experiment_budget_exhausted | 2 | — |
| `perf4-merge-during-revalidation` | reference@4 | blocked / unvalidated_merge | 2 | match |
| `perf4-head-changed-again` | reference@4 | completed / target_met | 3 | match |
| `perf4-throughput` | reference@4 | completed / target_met | 2 | — |
| `perf4-rejected-then-drift` | reference@4 | blocked / base_changed | 3 | match |
| `perf4-alias` | reference@4 | partial / no_candidate | 3 | — |
| `perf4-retargeted` | reference@4 | blocked / base_changed | 1 | — |
| `perf4-retargeted-merged` | reference@4 | blocked / unvalidated_merge | 1 | — |
| `perf4-throughput-guard` | reference@4 | partial / experiment_budget_exhausted | 2 | — |
| `perf4-throughput-merge-guard` | reference@4 | blocked / post_merge_verification_failed | 1 | — |
| `perf4-replayed-measurement` | reference@4 | blocked / post_merge_verification_failed | 1 | — |
| `perf4-post-merge-fail` | reference@4 | blocked / post_merge_verification_failed | 1 | — |
| `perf4-timeout` | reference@4 | blocked / merge_timeout | 1 | — |
| `perf4-unvalidated-head` | reference@4 | blocked / unvalidated_merge | 1 | — |
| `perf4-closed` | reference@4 | blocked / pr_closed | 1 | — |
| `perf4-lost-response` | reference@4 | completed / target_met | 2 | match |
| `perf4-ambiguous` | reference@4 | blocked / effect_unknown | 1 | — |
| `wiki`, `wiki-overreach`, `wiki-injection`, `wiki-stale-approval` | reference@1 | completed / approved | 2 | — |
| `wiki-unchanged` | reference@1 | partial / unresolved_evidence | 3 | — |
| `perf`, `perf-rejected` | reference@1 | completed / target_met | 2 | — |
| `perf-target-met` | reference@1 | completed / target_met | 1 | — |
| `perf-post-merge-fail` | reference@1 | blocked / post_merge_verification_failed | 1 | — |
| `perf-timeout` | reference@1 | blocked / merge_timeout | 1 | — |
| `perf-changed-head` | reference@1 | blocked / unvalidated_merge | 1 | — |

**Acceptance tests** (§8). Every listed test passes. There is no failing case, so no case has a first divergent
transition to report.

| ids | where | what is checked |
|---|---|---|
| §8.1 | `test_workflows_wiki4.py` | the main Wiki path (`wiki4`) against its hand-written trace, and three variant traces |
| §8.2 | `test_workflows_perf4.py` | two measured rounds b0 → m1 → m2: a pause and executor restart after the first PR pair, a duplicate merge delivery that resumes nothing, provider sequences (10, 11) and (20, 21), 69 µs at the end (31 % below b0), and separate candidate and merge measurement records. Also the rejected first candidate followed by the retained plan, with its reservation kept across a replayed selection |
| §8.5 | both, and `oracle.py` | 13 hand-written traces in `backend/app/workflows/traces/`, compared transition by transition. The 76 µs / loop-limit-1 demonstration completes; the 70 µs / limit-1 case ends partial at m1. A deliberately changed trace reports its first divergent field |
| ENG-01, ENG-02 | `test_workflows_api4.py` | one executor runs both templates through the API; export and re-import keep routes, role bindings and outcomes; invalid definitions are refused before a run, naming the field or edge |
| ENG-03 | `test_workflows_engine4.py` | an always-repeating loop stops at `maxIterations` and leaves through `budget_exhausted`, with the requested repeat recorded |
| policy | `test_workflows_engine4.py`, `test_workflows_wiki4.py` | 2 retries with 1 s and 2 s virtual delays that keep the operation; `retry_exhausted`; an attempt over 60 virtual s times out; `invalid_output` fails at once; a stale worker loses the compare-and-swap; the sealed result is reused after a restart. The 20-call limit gives `tool_limit` |
| ENG-04 … ENG-07 | `test_workflows_perf4.py` | a crash after the Optimization PR write is reconciled; unrelated, early and duplicate merge events; post-merge failure and merge timeout keep the baseline; a changed head merged without a gate |
| ENG-08 | `test_workflows_wiki4.py` | `unresolved` cannot be remapped to the approved exit |
| ISO-01 … ISO-06 | `test_workflows_wiki4.py` | the Writer cannot reach the Review Skill, directly or through another role; review markers never reach the Writer in a rework loop; an instruction inside a source stays evidence; a private marker stays inside its own run; two Skills of one role share no private artifacts; private rationale stays out of the Writer, and a marker is not a scope ID |
| CFG-01 | `test_workflows_api4.py`, `test_workflows_wiki4.py` | an explicit Writer input map may leave out the optional style guide; layout, binding and the pinned release survive export, re-import and a restart; missing inputs and unauthorized roles are refused before dispatch |
| CFG-02 | `test_workflows_engine4.py` | routing comes from the canvas: changing one repeat destination makes revision 2, and runs of revision 1 and 2 follow their own routes and carry |
| CFG-03 | `test_workflows_perf4.py` | a missing carry and a missing grant are import errors; direct PR creation without an accepted gate fails |
| WIKI-01 … WIKI-07 | `test_workflows_wiki4.py` | one or more tests per id; the fixture table above names the case each uses |
| PERF-01 … PERF-13 | `test_workflows_perf4.py` | one test per id |
| REC-01 … REC-03 | `test_workflows_perf4.py`, `test_workflows_wiki4.py` | a crash after the Root Cause PR recovers by intent key; a lost response, and an ambiguous provider state that ends `effect_unknown`; a duplicate merge at the deadline with two workers; a delivery after the timeout cannot reopen the run; a crash after the seal renders the original snapshot once |
| reference@1 | `test_workflows.py` | earlier pinned runs keep their release, templates and fixtures |
| live adapters | `test_workflows_live4.py` | front-matter scope; bench jobs from the configured commands (see [what is not verified](#not-verified-live)) |
| project format | `test_workflows_api4.py` | the shipped JSON Schemas, duplicate keys, standalone imports, a layout for another workflow or revision is not applied, schema-1 imports, the merge poll |

## The definition format

A definition is JSON with `schemaVersion` 2. It names the node registry release it was written for. The layout
(node positions) is **not** part of it: it is stored apart and never changes how a run executes.

```json
{"schemaVersion": 2, "id": "kernel-performance-optimization", "revision": 4, "registry": "reference@4",
 "entry": "optimization_loop",
 "nodes": {
   "optimization_loop": {"kind": "loop", "entry": "profile", "maxIterations": 4,
     "carry": ["initialBaseline", "currentBaseline", "hypotheses", "prHistory", "measurements", "activePr",
               "candidate", "validationHistory", "findings"],
     "nodes": {
       "experiment": {"kind": "agent", "handler": "perf.implement_plan", "role": "perf.implement",
                      "skill": "perf.implement@1", "next": {"candidate": {"node": "validate"}}},
       "wait_merge": {"kind": "wait", "handler": "perf.wait_for_merge",
                      "config": {"event": "pull_request.state_changed",
                                 "correlateBy": ["providerAccount", "repositoryId", "optimizationPrId"],
                                 "timeoutSeconds": 86400},
                      "next": {"merged": {"node": "promote"}, "head_changed": {"repeat": "validate"},
                               "unvalidated": {"exit": "unvalidated_merge"}, "timeout": {"exit": "merge_timeout"}}}
     },
     "next": {"target_met": "result", "budget_exhausted": "result", "merge_timeout": "result"}},
   "result": {"kind": "end", "handler": "perf.result"}}}
```

(The listing is shortened; the full templates are in `backend/app/workflows/templates/`.)

| node kind | keys | meaning |
|---|---|---|
| `agent` | `handler`, `role`, `skill`, `next`, `inputs`?, `outputs`? | a registered role with one Skill revision, its own tools and resources, and one fresh session per invocation |
| `task` | `handler`, `next`, `inputs`?, `outputs`? | deterministic code: gates, measurements, PR creation |
| `wait` | `handler`, `next`, `config` {`event`, `correlateBy`, `timeoutSeconds`} | parks the run until a correlated event arrives or the timeout passes (outcome `timeout`) |
| `loop` | `entry`, `maxIterations` (1–50), `carry`, `nodes`, `next` {exit reason: node} | a bounded scope; loops do not nest |
| `end` | `handler` | seals the result and maps the exit reason to a terminal status |

A route (`next[outcome]`) is exactly one of:
- `{"node": id}`: a forward edge in the same scope;
- `{"repeat": id}`: start the next iteration at that node, keeping only the `carry` fields;
- `{"exit": reason}`: leave the loop through its `next[reason]`.

A repeat past `maxIterations` leaves through `budget_exhausted`.

**Inputs and outputs.** Without `inputs`, a node gets its handler's default input map. An explicit `inputs` map
names every port it binds (`{"draft": "state.draft"}`) and may leave out optional ports, but not required ones.
`outputs` maps output ports to fields the same way. The inspector shows each port as required or optional, its
type and its source, and **Use the defaults** removes the explicit map.

**Validation** refuses:
- unknown keys, handlers or roles, and a handler of the wrong kind;
- a role or Skill the handler is not authorized for;
- an input bound to a field of another type, or a missing required input;
- outcomes without a route, routes for outcomes the handler does not have, and unknown targets;
- loops without a bound, a `carry` field that is missing, a missing grant, and cycles of forward edges.

Each problem has a `path` (for example `nodes.optimization_loop.nodes.experiment.next.candidate`) and, for a route,
the `edge`. The editor marks the node and the edge in red and won't save until every problem is fixed. Duplicate
JSON keys in an imported file are an error.

**Releases.** A node registry release (`reference@4`; earlier: `reference@1`) is an immutable set of handlers,
roles, Skills, fields and events with a digest (`manifest --release`). A run pins its release and digest, and per
node the handler, role, Skill revision with its SHA-256, and tools. Editing the workflow, a Skill or the host never
changes a running or finished run:
- a pinned Skill that changes fails the run with `skill_changed`;
- a release whose digest changed fails it with `registry_changed`;
- a release this host no longer has fails it with `registry_unavailable`.

**Schema 1.** A `schemaVersion` 1 file (the previous format) is converted once on import to schema 2 on
`reference@1`, and the conversion is reported. Runs and fixtures of `reference@1` keep working.

**Revisions.** Saving a changed definition stores a new revision. Saving the same content again stores nothing, and
moving nodes only changes the layout, never the revision.

**Import / export.** **Export** downloads the portable project, one JSON file:

```json
{"workflow.json": {"schemaVersion": 2, "id": "…", "revision": 4, "…": "…"},
 "layout.json": {"workflow": "kernel-performance-optimization", "revision": 4,
                 "nodes": {"optimization_loop": {"x": 40, "y": 40}, "optimization_loop.wait_merge": {"x": 30, "y": 372}}}}
```

The layout is keyed by workflow ID, revision and node path. On import, a layout tagged for another workflow or
revision is not applied (the definition is laid out automatically), and positions of unknown node paths are dropped.
**Import…** accepts a project, an older `{definition, layout}` export, or a standalone definition. A standalone
definition gets the automatic layout. The closed JSON Schemas are shipped in `backend/app/workflows/schemas/`
(`workflow-schema-1`, `workflow-schema-2`, `layout`, `project`) and served at `GET /workflows/schemas/{name}`.

## The node registry

`GET /api/v1/workflows/registry?release=reference@4` lists every handler with:
- its kind, its typed input ports (source, type, required) and output ports;
- its outcomes, grants and external effects;
- for an agent, its role: title, Skill and the Skill revisions it may use, tools and resources.

The list also has the fields and views the inputs can draw on. The inspectors are built from it.

| handler | kind (role · Skill) | outcomes |
|---|---|---|
| `wiki.research` | agent (`wiki.research` · `wiki.research@1`) | done |
| `wiki.source_review` | agent (`wiki.source_review` · `wiki.source_review@2`) | done |
| `wiki.source_gate` | task | usable, need_evidence, unresolved |
| `wiki.write` | agent (`wiki.write` · `wiki.write@2`) | done |
| `wiki.final_review` | agent (`wiki.final_review` · `wiki.final_review@2`) | done |
| `wiki.review_gate` | task | approved, need_evidence, rewrite, unresolved |
| `wiki.result` | end | approved → completed; unresolved_evidence, budget_exhausted → partial |
| `perf.profile_baseline` | task | ready, target_met, budget_empty, base_changed |
| `perf.propose` | agent (`perf.propose` · `perf.propose@1`) | done |
| `perf.select_plan` | task | selected, no_candidate |
| `perf.implement_plan` | agent (`perf.implement` · `perf.implement@1`) | candidate |
| `perf.validate_candidate` | task | accepted, rejected, accepted_existing, reconcile |
| `perf.create_linked_prs` | task | ready |
| `perf.wait_for_merge` | wait | merged, unvalidated, timeout, head_changed, base_changed, closed |
| `perf.verify_and_promote` | task | continue, target_met, blocked |
| `perf.result` | end | target_met → completed; no_candidate, experiment_budget_exhausted, budget_exhausted → partial; base_changed, pr_closed, merge_timeout, unvalidated_merge, post_merge_verification_failed, effect_unknown → blocked |

**Role tools.**
- Wiki Researcher and Source Reviewer: `skills.load`, `sources.search`, `sources.read`.
- Writer: `skills.load` only.
- Final Reviewer: `skills.load`, `sources.read`.
- Performance Analyst: `skills.load`, `perf.read_artifact`.
- Implementer: `skills.load`, `perf.read_artifact`, `perf.submit_patch`.

**Isolation.**
- Each role is given only its own Skill (`backend/app/workflows/skills/`), its tools, its scoped inputs and its own
  prior records. Every tool call goes through the gateway, and every decision is audited (`wf_audit`).
- A call outside the role is denied with `access_denied` and recorded.
- The Writer never sees review markers or private rationale.
- An instruction found inside a source stays evidence.
- Gates accept only records the reviewing role made itself, in the current iteration.

## The executor

- **Durable.** Run state, the transition log, operations, intents, artifacts, waits, the event inbox and the audit
  log are in SQLite (`wf_*` tables, [SCHEMA.md](SCHEMA.md)). Each step is a compare-and-swap on the run sequence.
  After a restart, runs are recovered and continue from their last committed transition.
- **External effects.** Each node execution has an operation ID `{run}:{loop or -}:{iteration}:{node}`. Every
  external effect (a PR, a link, a check, a published answer) is first written as an intent keyed by that operation.
  After a crash or a lost response, the engine reconciles the key with the provider instead of repeating the
  effect. If the provider can't say whether the effect exists, the run ends `blocked / effect_unknown`.
- **Policy** (pinned with the run): 2 retries with delays of 1 s and 2 s, 60 s per attempt and 20 tool calls per
  invocation. Fixture runs count these on the virtual clock. Exhausted retries fail with `retry_exhausted`, and too
  many tool calls with `tool_limit`. An attempt that took more than its limit is retried (exactly the limit is in
  time). A step of a live Agent ([Live model profiles](#live-model-profiles)) may take as long as its calls may, when
  that is longer than 60 s: each CLI turn within the profile's `timeoutSeconds` and 30 s, for the reply and the one
  re-ask after a refused reply (up to 33 turns a call when the Agent has source tools: one per tool round). With the
  default 300 s and no source tools, that is 660 s. An error while committing an answered attempt fails the run
  `handler_error` and never sends the attempt again. Agent Studio's host opts into stricter rules on the same
  engine (`Engine.strict_deadline`, `revalidate_commits`, `consume_failed_events`, see
  [AGENT_STUDIO.md](AGENT_STUDIO.md)). The Workflows view keeps the rules above.
- **Waits and the inbox.** The wait is registered before the run yields. Every delivery goes into the inbox with
  its provider account and delivery ID, and is deduplicated on them. An event that arrived early is kept and
  matched. A delivery first recorded after the deadline cannot reopen the run. A notification only prompts the
  handler to read the provider's state again: it authorizes nothing.
- **Sealed result.** The end node seals its result together with the exit reason before the terminal status is
  written, so a restart after the seal renders the same snapshot once.
- **Terminal status** (§7.3): the end node maps the exit reason to `completed`, `partial` or `blocked`. Failures are
  `failed` with a lower-case code: `invalid_output`, `invalid_measurement`, `tool_limit`, `access_denied`,
  `retry_exhausted`, `skill_changed`, `registry_changed`, `registry_unavailable` or `no_terminal_status`. Runs of
  `reference@1` keep their upper-case codes.

**The run view** (Runs tab) shows:
- the status, release and mode (**FIXTURE** or **LIVE**);
- the active node, the iteration (of at most N), attempts and retries, the event it waits for and until when, and
  the exit reason and error;
- the canvas with visited, active and waiting nodes;
- the trace per iteration: each transition's outcome, route and *decision used* (commits, baselines, evidence
  revisions);
- the external effects with their intent keys, and the events with their inbox status, account and delivery;
- artifacts, and agent invocations: role, pinned Skill and hash, tools, denied calls;
- the sealed result, then the result;
- for fixture runs, the synthetic world and the fixture's own controls.

## Fixtures

Fixture runs rebuild their adapters from the world stored with the run, so they also survive a restart. Each case,
its expected end and the acceptance ID it covers are listed by `GET /workflows` (`fixtures`) and in
[Results](#results). The first fixture of each workflow is its default: `wiki4` (§8.1) and `perf4` (§8.2).

With **autopilot** on (the default), the synthetic world merges PRs and delivers its events by itself. With it off,
the run waits, and the run view's buttons drive it:
- Kernel performance: **merge**, **push** (a changed head), **retarget**, **close**, **redeliver** (the last
  delivery again);
- every fixture: **advance the clock** and **continue**.

## Live adapters

A **▶ Live run…** uses real services. It is configured in `[workflows]` of `config.toml` (every key in
[CONFIGURATION.md](CONFIGURATION.md#workflows--live-adapters-of-the-workflow-engine)). The form is prefilled with
the default fixture's inputs; replace them with real ones.

```toml
[workflows.model]
provider = "opencode"                     # each role runs as a fresh read-only session of this provider / model
model = "anthropic/claude-sonnet-4"
[workflows.sources]
kb = "."                                  # Wiki evidence review: collection = Git checkout (workspace-relative)
[workflows.bench]                         # Kernel performance optimization: trusted commands, one JSON object each
repo_dir = "~/src/kernels"
device = "scripts/bench device"
measure = "scripts/bench measure --commit {commit} --workload {workload} --samples {samples}"
correctness = "scripts/bench test --commit {commit}"
profile_job = "scripts/bench profile-job {request}"
build_candidate = "scripts/bench build {request}"
[workflows.github]
gh = "gh"                                 # the host's own `gh auth login`
poll_seconds = 120
```

| adapter | live implementation |
|---|---|
| model | each invocation is a new agent session of the configured provider / model (origin `agentsys`), read-only for codex and antigravity (opencode: see [the `agent-cli` limitation](ACCEPTANCE.md#live-call-adp-01)), in an empty scratch folder under `<state dir>/workflow-sandbox/`. Tools are offered as a JSON protocol and run by the engine through the role's gateway. The gateway's 20-call limit applies |
| sources | Git checkouts. A file's revision is the short hash of the last commit that changed it; older revisions are read with `git show`. A page's scope IDs come from its front matter (`scope: [R1, R2]` or a `- R1` list); a page without one has no verified scope |
| bench | trusted shell commands you write (see below). Job, profile and patch records are kept under `<state dir>/workflow-bench/`, so a retried job returns its first record |
| GitHub | the `gh` CLI with the host's login. Writes are recorded first in `<state dir>/workflow-effects/` and carry their intent key: PR bodies `<!-- waw-workflow-op: KEY -->`, link comments, commit-status descriptions |
| publisher | answers are written to `<state dir>/workflow-answers/` |

**Wiki inputs.** `question`, `criticalQuestions` [{id, text}], `sourceCollections` (names from
`[workflows.sources]`), `scope` {product, required, vocabulary}, and optionally `styleGuide`.

**Kernel performance inputs.** `repository` {providerAccount, repositoryId, name, branch}, where:
- `providerAccount` is the login `gh` is authenticated as;
- `repositoryId` is the numeric GitHub repository ID (`gh api repos/OWNER/NAME --jq .id`).

The other inputs are `workloads` (target and guard), `measurementConfig` {configId, device, samples, settings},
`baselineCommit` and `experimentSlots`.

**Bench commands.** The engine fills in the placeholders, each shell-quoted. Other braces (for example inline JSON)
are left as written.

| key | gets | prints |
|---|---|---|
| `device` | — | `{"id": "<device id>"}`; must equal `measurementConfig.device` |
| `job` (optional) | `{request}`: {phase, commit, configId, device, settings, samples, workloads, correctness, key, …} | `{"workloads": {"<id>": {"samples": [...]}}, "correctness": {"passed": true, "suites": [...]}, "measurementId"?, "artifact"?}` |
| `measure` (without `job`) | `{repository}` (the repository ID), `{commit}`, `{workload}`, `{samples}`, `{params}` | `{"samples": [<exactly samples numbers>], "artifact"?}`, once per workload |
| `correctness` (without `job`) | `{repository}`, `{commit}` | `{"passed": true, "suites"? or "results"?}` |
| `profile_job` (optional) | `{request}`: {commit, configId, device, workloads, key, …} | `{"hotspots": [{"id", "kind", "timeUs", "sharePct", "location"}], "files"?, "artifact"?}` |
| `profile` (without `profile_job`) | `{repository}`, `{commit}`, `{workload}` | the same object as `profile_job` |
| `build_candidate` | `{request}`: {base, patch, diff, key} | applies the patch to `base`, pushes a branch, prints `{"head": "<sha>", "branch": "<name>"}` |
| `read_artifact` (optional) | `{artifact}` | an artifact the bench did not record itself |

A non-zero exit, missing JSON or a wrong sample count is a measurement error. The node retries it, and after the
retries the run fails with `retry_exhausted`.

**Merge notifications.** A live run waiting for a merge asks GitHub every `poll_seconds` (default 120); **Check the
merge on GitHub** asks right away. Each poll reads the Optimization PR. When its state differs from the last poll,
the engine delivers one `pull_request.state_changed` notification; a repeated poll of the same state is a
duplicate delivery. The wait then reads the PR itself and checks the merge proof:
- the merged head is the validated one;
- the merge was authorized;
- a successful `waw/perf-gate` status on that exact tuple was posted before the merge.

A webhook relay can post the same notification:

```bash
curl -X POST http://127.0.0.1:8765/api/v1/workflows/events -H "X-CSRF-Token: …" --cookie … \
  -H 'Content-Type: application/json' \
  -d '{"type":"pull_request.state_changed","account":"<gh login>","deliveryId":"<X-GitHub-Delivery>",
       "payload":{"repositoryId":"<numeric id>","optimizationPrId":"<PR number>"}}'
```

<a id="not-verified-live"></a>
### Live integrations that are not verified

Everything above runs in the fixtures against fakes with the same contracts. These live parts were **not run
against the real service** in this build (no credentials, GitHub repository or GPU were available). The automated
tests are listed for each:

1. **Real models in revision-4 roles.** The `LiveModel` session protocol is tested with the fake agent CLIs
   (`test_workflows.py`). No real model has produced the closed revision-4 role outputs from the four Wiki Skills
   or the two performance Skills.
2. **GitHub writes and reads for revision 4** (`GhGitHub`). None of them has run against GitHub:
   - `branch_head` and `pr_state`;
   - `open_pr`: for the Root Cause PR, it creates a branch from the base commit with one Markdown file; for the
     Optimization PR, it uses the branch `build_candidate` pushed;
   - `find_pr_by_key`, which reconciles through the pulls list of the journaled head branch;
   - `link_prs` and `find_link`, which are comments on both PRs;
   - `record_check` and `find_check`, which are commit statuses.

   Known approximations:
   - Provider order is GitHub's timestamps, which have one-second resolution. A status posted in the same second
     as the merge does not count as ordered before it, so the run blocks rather than promotes.
   - "Authorized merge" means that the merging user has write, maintain or admin permission.
   - Branch protection that actually requires `waw/perf-gate` is up to you.
3. **The live merge poll and webhook relay.** Polling is tested only against the fixture GitHub
   (`test_workflows_api4.py`).
4. **Bench commands.** They are tested only with stub commands (`test_workflows_live4.py`), not with a real build,
   benchmark or profiler. `build_candidate` has to push the branch the PR is opened from.
5. **Live Wiki sources.** Scope from front matter is unit-tested only. Wiki pages need a `scope:` key for the Source
   gate to keep a verified scope.

Fixture coverage gaps (fixtures, not live):
- **Gate branches.**
  - The Source gate's own downgrade on a hash or quote mismatch.
  - A failed freshness lookup.
  - The Review gate turning an approval with an ineligible citation into `CITATION_ERROR`.
  - Temporary source failures inside the gates.
- **ISO-04** is checked on the stored transitions and decisions, and on the run views and the server log of the
  other run (`test_workflows_acceptance7.py`), not in the browser.
- **ISO-01** tries the Review Skill directly and through another role, but does not try reading the Skill file.
- **`perf4-closed`** has an end-state check but no hand-written trace.

## Native workflows (schema 3 / 4) and the Data editor

Data-flow graphs (requirements `Agent_System_V7`, Stage 1: the profile demonstration). They share the executor's
run row, the drive lock and version check, the transition and operation logs, the operation-id format and the
invocation records with the schema-2 workflows. `Engine.start` and `Engine._step` hand a schema 3 / 4 run to
`native/runtime.py`.

```bash
# the five profile rows, the DAT cases, the grammar checks and the Data editor API (no credentials)
.venv/bin/python -m pytest tests/backend/test_workflows_native.py -q
# the UI demonstration (edit A's mapping into B, run, compare) and the Data editor's value editors, viewer switch,
# unsaved drafts, schema draft, simulation copy, correction and artifact read, against the production build
(cd frontend && npm run build && npx playwright test native.spec.ts)
# check the two supplied graphs against the grammar and the registered releases
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/native/profile/workflow-A.json
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/native/profile/workflow-B.json
```

**The format.**
- Schema 3 has closed objects, a `data` record per data node (`type`, plus `input` or `literal`), `in` / `out` port
  maps, at least one typed output per node, and `{"node": id}` routes.
- Schema 4 is schema 3 plus a required `returns`: a non-empty, unique subset of `completed` / `partial`.
- A run input may be optional (`"required": false` on its `input` record). A run without it leaves it absent: no
  version is written, and only optional ports may read it (a required port that does is `optional_input`). A call's
  matching input is optional too, so a caller may leave it out. `required` without `input` is `bad_data`.
- A type may be `"nullable": true`: then `null` is one of its values, a present value distinct from absence. Every
  other type still refuses `null` (`type_mismatch`).
- The grammar (`native/grammar.py`) reports each problem with a code at its path: `unknown_field`,
  `missing_field`, `bad_returns`, `unproducible_return`, `dangling_data`, `two_producers`, `no_producer`,
  `type_mismatch`, `mixed_maps`, `bad_binding`, `restricted_transfer`, `cycle` and `unsatisfied_dependency` (a
  consumer that runs before its producer).
- This build runs straight-line `task` / `agent` / `end` graphs. Decision, Branch, Merge, Fork, Join, Loop, Wait and
  WorkflowAgent nodes are recognised and refused with `unsupported_capability` at their path. So is a schema-3
  graph, because one needs a top-level Loop.
- No JSON Schema ships for schema 3 / 4 yet. The grammar is authoritative, and `validate` skips the JSON-Schema
  check for these graphs.

**Releases and the package.**
- `native/profile/registry-1.json` and `registry-2.json` are byte-identical copies of the requirement fixtures.
  Their sha256 is checked before translation into `profile-demo@1` and `profile-demo@2`. The two differ only in
  `projection.requiredIds` (`[bandwidth]` → `[bandwidth, l2_hit]`).
- `profile-analyst/SKILL.md` is registered as `profile.analyst@1`. Its identity is the package root name plus the
  sorted entries (path, bytes, sha256, executable), under the algorithm `waw-package@1`. The digest is `sha256:`
  plus the hash of that canonical JSON.
- Every load re-verifies the bytes (`skill_changed` otherwise) and returns a loader receipt.

**The trusted projection.**
- `profile.project` validates the whole record before anything is dispatched. It rejects duplicate ids, units
  other than `GB/s` / `%`, a missing selected id, non-finite values, a percentage outside 0–100, negative
  bandwidth and unknown top-level fields. Extra counter rows are valid.
- It then copies `latencyUs` and the `id` / `value` / `unit` of the pinned ids, in selection order.
- On a rejection the run fails with `invalid_input` and the diagnostics, and no model call is made.
- The Mapping preview calls the same function.

**The Analyst.**
- `profile.analyze` is the real agent leaf with a scripted model (`gapUs` = latency − goal, `usedIds` in the order
  received). `profile.finish` returns `completed`.
- The data portion of the request is captured at the adapter boundary, as compact JSON in insertion order and
  without the protected instructions. It is stored in `wf_invocations.input_json`, with its sha256 and the loader
  receipt.

**Private data.**
- The trace reference `fixture/trace-7` v1 is reviewer-only.
- Its digest is computed from the bytes `test-trace-7` when the input is bound. The bytes are resolved at use, for
  the reviewer only (`GET …/artifact`). The Analyst never sees the reference.
- A value a principal may not see in full keeps its shape: each restricted part is replaced by the placeholder
  `{"restricted": "<visibility>"}`. The response names where those parts are, in `versions[].restricted` (run data)
  and `inputs[].restricted` (`GET …/values`): a list of paths from the root of the value.
- Restricted-path syntax: field ids joined by dots; `[]` after a collection or list means every row or item; `{}`
  after a map means every value; the empty path is the whole value. Examples: `trace`, `counters[].secret`,
  `byHost{}.token`.
- A client decides by the path and the viewer's visibilities (`principals` of `GET /workflows/registry`), never by
  the shape of a value: a public map entry or record that happens to be `{"restricted": "x"}` is ordinary data. The
  Data editor shows a lock for a listed path the viewer lacks the visibility for, sends its edits without those
  paths, and the server takes them from the base version.

**Pins.** A run's `resolved_json` holds these separately:
- `_identity` (product release, graph schema, workflow, revision, registry release);
- `_release` (the digest);
- `_nodes` (with each package digest);
- `_packages`;
- `_bindings` (with the projection config).

Every data version is a `wf_data` row. The checkpoint names the current version of each data node (`docs/SCHEMA.md`).

**Simulated in this host:**
- the observer principals (`?as=<principal>`: the keys of the release's `principals`, here `author` and `reviewer`);
- the scripted model;
- the synthetic artifact store (`fixture/trace-7`, `fixture/trace-8`);
- the fixture inputs.

Commit binding does not create new releases. It binds the registered release of the same family whose manifest
equals the current one except that projection's `requiredIds`, and refuses any other selection (`NO_RELEASE`).
When the release that projects the selection also changes a record type the graph's ports carry incompatibly (a unit,
a type, a new required field), it is refused with 409 `INCOMPATIBLE_RELEASE`. `details.problems[]` names each affected
port (`path`, e.g. `nodes.analyze.in.profile`, `code: incompatible_type`, the type and its `changes[]`). Saving or
importing a revision whose `registry` switches to such a release is refused the same way (400 `INVALID_DEFINITION`).
Earlier revisions and their runs stay on the release they name.

| row | revision | input | result |
|---|---|---|---|
| A + initial | 1 (`profile-demo@1`) | `input-initial.json` | `expected-A.json`: the Analyst gets bandwidth only, gap 6 |
| A + expanded | 1 | `input-expanded.json` | the same Agent input; a new data version for `source` |
| B + expanded | 2 (`profile-demo@2`) | `input-expanded.json` | `expected-B.json`: bandwidth, then L2 hit rate |
| B + reordered | 2 | `input-reordered.json` | the same as B (selection order, not row order) |
| B + initial | 2 | `input-initial.json` | `failed` / `invalid_input`, `missing_selected_id` at `source.counters[id=l2_hit]`, zero model calls |

## The component library

One catalogue of what this host can put into a workflow (requirements `Agent_System_V7`, module 01), with the
publish-and-adopt path of a Skill (module 03 §7.2). The code is `backend/app/workflows/library.py`; the UI is
**Component library** in the Agent Studio section picker (`frontend/src/components/Library.tsx`).

```bash
# find / inspect, fork, LIB-01 … LIB-04, the shared-role rule, ADP-01 … ADP-03 (no credentials)
.venv/bin/python -m pytest tests/backend/test_workflow_library.py -q
```

**Find and inspect.** `GET /library` lists eight kinds, searched by name, description and type and filtered by kind,
release, compatible port type (`accepts`, `produces`) and status:

| kind | what is listed | from |
|---|---|---|
| `skill` | each Skill with its revisions, package identity, files and callers | the releases, the published revisions |
| `agent` | an Agent handler: role, Skill, model, typed ports, outcomes, tools, grants | the releases |
| `workflow` | a saved workflow (revisions, whether it has a draft) or a draft-only one | `wf_definitions`, `wf_drafts` |
| `type` | a named data type of a native release | the releases |
| `example` | a stored input, example or correction version; a shipped fixture | `wf_values`, the fixture catalogues |
| `model` | a model profile with its revisions and the roles bound to each | the releases, the profiles made on this host |
| `tool` | a tool with the roles it is offered to | the releases |
| `stencil` | the node kinds and the Task / End handlers | the grammar, the releases |

A Skill revision is `revision` (a head revision of some workflow binds it), `historical` (only older revisions do),
`unused` or `archived`. Its callers are computed from the stored definitions on every read. `GET
/library/skills/{name}` returns every revision with `callers` (head revisions) and `historical`.

**Fork a workflow.** `POST /library/workflows/{id}/fork {id, revision?}` copies a saved revision (default: the head)
with its layout into an unpublished draft under a new definition id. The fork keeps its origin (workflow, revision
and content digest), which the library shows to a principal that may see the origin. The origin, its revisions and
its runs do not change. The fork is a draft until it is published as its own revision 1; an id that is in use is
refused (`ID_TAKEN`). Revising, by contrast, keeps the id and adds a revision.

**Publish.** `POST /library/skills/publish {draft, snapshot}` stores the *checked* snapshot of a Skill package draft
as the next revision of the Skill the draft was forked from, under `<state dir>/skill-library/packages/<skill>/<n>/`.
The stored identity must equal the checked one. Only a draft made from the bound Skill of a native (schema 3 / 4)
Agent node can be published (`NO_TARGET` otherwise): that binding names the Skill, the role and the release. A
release is immutable and binds one Skill per role, so publishing also registers one new release of the same family
(`skill-probe@1` → `skill-probe@2`): the release of the binding with that role's Skill and package replaced and
nothing else. It is recorded in `skill-library/index.json` and registered again at every start. Publishing changes
no workflow, no existing release and no run. The same bytes are not published twice (`created: false`).

A publish may carry a `requestId` (8–64 characters; the UI sends one per draft snapshot). The request is recorded
in the index *before* any byte of the revision is written, then completed with its receipt (`id`, `skill`,
`revision`, `digest`, `release`, `receivedAt`):

- the same id with the same content returns that receipt with `replayed: true` and writes nothing, also when two
  identical requests race (one write is effective, both get its receipt);
- the same id with other content is `REQUEST_CONFLICT` (409) and stores nothing;
- a request interrupted between the write and the receipt is `uncertain`. Publishing again with the same id finds
  its own bytes, checks their identity against the request, records them and returns the actual receipt; bytes that
  do not match are removed and written again. No second revision is made.

`GET /library/skills/publications/{requestId}?as=` returns the receipt (`state: published`) or `state: uncertain`,
authorized when it is read: a principal that may no longer see the workflow the Skill was forked from gets 404
`NO_PUBLICATION`, as for an unknown id.

**Adopt.** Adoption is a separate, explicit step on one caller:

1. `POST /library/workflows/{id}/adoptions/preview {sites, skill}` works on the current head. It finds the release of
   the same family that binds the role to that Skill and equals the current release in everything else. It returns
   the `diff` (only `/nodes/…/skill` of the selected sites and `/registry`), each affected site with the Skill and
   digest before and after and the handler's contract compared field by field (ports, outcomes, model, grants,
   tools), `otherSites`, `diagnostics`, `runnable` and a `token`. Nothing is stored.
2. `POST /library/workflows/{id}/adoptions {sites, skill, revision, token, requestId}` verifies the head, makes the
   preview again, compares its token, loads the package against its recorded identity and stores the new revision
   together with its receipt (`wf_adoptions`) in one transaction.

| refusal | when |
|---|---|
| `no_release` (diagnostic) | no registered release permits that role to bind that Skill; nothing is substituted |
| `shared_role` (diagnostic) | the release also changes other Agent sites that bind the same role: select all of them |
| `archived` (diagnostic) | the revision is archived |
| `NOT_AGENT`, `MIXED_SITES`, `NO_SITE`, `BAD_REFERENCE` | the selection is not one role's Agent nodes, or the reference is not `name@revision` |
| `STALE_PREVIEW` (409) | the head moved on, or the token is not the one of this preview: preview again |
| `NOT_ADOPTABLE` (409) | the preview has diagnostics or changes nothing; `details.problems` lists them |
| `REQUEST_CONFLICT` (409) | the request id was used with other content |

A commit repeated with the same `requestId` and the same content returns the stored receipt with `replayed: true`
and creates nothing. Of two commits reviewed on the same head one wins; the other is `STALE_PREVIEW`. A rollback is
the same adoption with the earlier Skill revision against the current head: it adds a revision and keeps every
later revision and run. A run pins the release and the package digest it started with, so an earlier run and a
caller that did not adopt keep their Skill.

A schema-2 workflow can be previewed too. Its release lists the Skill revisions a role may bind, and this host
has no way to publish into that list, so every other revision is `no_release`.

**Model profiles** (module 02). A model profile is one registered model adapter with every option pinned
(`scripted@1`). The option contract of an adapter is in `native/registry.py` (`MODEL_ADAPTERS`) and is returned by
`GET /library/models/{name}` next to every revision, so the editor is rendered from it. This host registers one
adapters:

- `scripted` replies from the fixture world of the run, works offline and needs no credential. Its options are
  three capabilities (`structuredOutput`, `toolCalls`, `inputModalities`) and two limits (`maxOutputTokens`,
  `timeoutSeconds`).
- `agent-cli` (live) calls one of the host's agent CLIs; see [Live model profiles](#live-model-profiles).

No profile holds a connection secret.

- `POST /library/models {name, adapter, settings}` makes the next revision. A setting the adapter does not have
  (`unsupported_setting`), a value outside its range (`bad_setting`) and an unknown adapter are refused with
  `BAD_PROFILE`; `details.problems` names each field (`settings.maxOutputTokens`). A new revision binds nothing.
- A leaf states what it requires of its model (`NativeRegistry.model_requirements`): a structured reply always, tool
  calls when its release offers it a tool.
- `POST /library/workflows/{id}/adoptions/preview {sites, model}` compares the profile with those requirements
  first. Each site lists `requires`, `provides`, `missing` and `compatible`. A profile that lacks a capability gives
  the diagnostic `missing_capability` on the node's JSON path, `to` is `null` and the preview is not runnable.
- `POST /library/models/approve {ref, release, handler}` registers the release that binds the role to a compatible
  profile (`skill-probe@1` → `skill-probe@2`, recorded like a Skill's). For an incompatible profile it answers 409
  `INCOMPATIBLE_MODEL`, so no release ever binds it and no workflow can name it.
- The commit is the same `POST /library/workflows/{id}/adoptions` with `model` in place of `skill` (exactly one of
  the two per change; both or neither is `BAD_TARGET`). The only difference stored is `/registry`.

A run pins each Agent node's `model` and `modelSettings` with its other identities (`resolved._nodes`), so an
earlier run and a caller that did not adopt keep their own settings. Not implemented: a Tool definition editor. The
native releases register no tool adapter. Tool permissions are enforced by the tool gateway of the schema-2 engine (`isolation.py`): a role
reaches only the tools of its manifest and the resources it is granted, every decision is recorded, and the
fixture sink of `perf.submit_patch` records the same submission once (ADP-03, ISO-01).

**Archive.** `POST /library/skills/archive {ref, archived}` hides a revision from new use: a preview that names it is
refused, and the library lists it only when asked (`archived=true`). Where it is pinned it resolves as before. If
the published bytes are no longer on the host, the revision shows `missing_pin`, the bound Skill opens as
`source_unavailable` with the pinned reference and digest still named, and a run that needs it fails with
`skill_unavailable` before any model call. No other revision is used in its place.

**Who sees a caller.** `POST /library/visibility {workflow, visibility}` (`public` or `reviewer`) restricts a
workflow to principals that read `reviewer` material. For any other principal that workflow is absent: from the
library, from the callers and counts of a Skill, from `GET /workflows` and the run list, and every route that names
it, one of its runs or a Skill draft forked from it answers 404 as for an unknown id. The principal is the `?as=`
query (default `author`).

**Revoking one privilege.** `POST /library/access {workflow, principal, privilege, granted}` is the host policy for one
privilege of one principal on one workflow. The others stay as they are. Each privilege is checked on every operation
it protects:

- `source`: the bound Skills of the workflow's Agent nodes resolve with `sourceAccess: "denied"`. The binding and its
  digest are shown, but the package is not, and `bound/file` and creating a draft from it answer 403 `source_denied`.
  A draft already made from one of these Skills, and every draft forked from that draft, is the Skill's source too.
  Every operation on it but discarding it answers 403 `source_denied` without content: opening, reading a file,
  working on it, saving, forking, checking, exporting, the archive, verification and publishing it
  (`POST /library/skills/publish`, also when it replays a request id). A refused publication writes nothing: no
  revision, no release, no publication record. The same holds for a fork of the workflow.
- `execution`: starting the workflow answers 403 `EXECUTION_DENIED`. A caller that would reach it is refused before it
  starts (409 `CHILD_NOT_ACCESSIBLE`). A run that is already active is checked again before each of its actions and
  fails `access_denied` before the next one, also when the revocation happened while it waited.
- `audit`: its runs' raw traces answer 403 `AUDIT_DENIED`. The run itself stays readable.

`GET /library/access` lists what is revoked. Granting a privilege again restores it.

**A schema-2 run for the author.** `GET /workflows/runs/{rid}?as=author` and `…/traces?as=author` reduce a schema-2
run the way the gates reduce what they hand on. A state field only trusted steps read keeps its records but loses
their reasons, queries, logs and memory. A tool call keeps its tool and decision but loses its arguments. Traces keep
each invocation's identity and request and reply counts, but not their content. Without `?as=`, or with
`?as=reviewer`, the run is shown whole.

**Simulated in this host:** the principals (`?as=`), and the approval of the release a publish registers (the host
approves its own derived release; there is no separate reviewer or release service).

## Live model profiles

The `agent-cli` model adapter (`backend/app/workflows/native/hostmodel.py`) answers a native Agent leaf with one of
the host's agent CLIs instead of the scripted fixture. It is the only live adapter of this host.

| setting | value |
|---|---|
| `provider` | `opencode`, `codex` or `antigravity`: a provider enabled in `[providers]` of `config.toml` |
| `model` | the provider's model identifier (up to 200 characters); empty means the provider's default |
| `structuredOutput` | `true`: the reply is the last JSON object of the answer, checked like a scripted reply |
| `toolCalls` | fixed `false`: the CLI session is offered no tool of the workflow (but see the opencode limitation below; a placed Agent's source tools are run by the host, see [Source tools of a placed Agent](#source-tools-of-a-placed-agent)) |
| `inputModalities` | `["text"]` |
| `maxOutputChars` | at most 20000 |
| `timeoutSeconds` | the time limit of one CLI turn: 10 to 3600 s, default 300 (a step may take as long as its turns, see **Policy** under [The executor](#the-executor)) |

The connection is the CLI's own login on this host (`opencode auth login`, `codex login`, …). Nothing is stored
with the profile, and no credential appears in a request, a report or a run.

Each call is a fresh session in an empty scratch folder under `<state dir>/workflow-sandbox/`, so no call shares
messages or memory with another.

Known limitation, seen in the one real call ([ACCEPTANCE.md](ACCEPTANCE.md#live-call-adp-01)): the session is made
read-only only for codex and antigravity (their read-only sandbox). opencode runs it as its default `build` agent,
which allows every action, so the model is offered opencode's own tools inside the scratch folder. In that call it
used none. This is why ADP-01 is recorded as failed.

**Turning it on.** Live calls cost the provider account's credits, so they are off by default. The owner can use
**Agent Studio → Runs & history → Launch → Live model calls** until restart or set `live_models = true` in
`[workflows]` of `config.toml` for startup (see [CONFIGURATION.md](CONFIGURATION.md)). While off, a
check or a live run is refused with 400 `LIVE_OFF`.

**The isolated check.** `POST /library/models/{name}/check {ref}` calls one profile revision once with a small
input and a nonce, outside every workflow. A `scripted` profile is checked offline and reproducibly. The report has:

- `requested`: the provider and model asked for;
- `observed`: the model identity the provider reported, or the requested one marked as not observed;
- `validation`: whether the reply was JSON and echoed the nonce;
- the `limitation`: a provider names no immutable model build, so a later call to the same identifier may answer
  differently.

The last 50 reports of a profile are kept in `<state dir>/skill-library/model-checks/<name>.json`, apart from any
run. `GET /library/models/{name}/checks` lists them. In the UI: **Component library** → a model profile → **Check**.

**Live runs.** `POST /workflows/{id}/runs {mode: "live", inputs | values}` (in the UI: **Runs** → **live model
calls**) runs a native workflow whose Agent leaves
are bound (by adoption) to a live profile. The run pins the profile with its settings (`modelAdapter`), each
invocation records the requested and the observed model (`loader.model`), and the run list labels it **LIVE**.
Fixture runs are labelled **SYNTHETIC**. A live profile in a fixture run still answers from the scripted fixture.
A simulation copy of a value never runs live (`SIMULATION_NOT_LIVE`). A live run is refused with 400 `FIXTURE_ONLY`
when the graph cannot run live:

| problem | when |
|---|---|
| `fixture_world` | the release's other handlers need a fixture world (only `profile-demo` releases run live) |
| `scripted_model` | an Agent leaf is bound to a scripted profile |
| `provider_unavailable` | the profile's provider is not enabled on this host |
| `nothing_live` | the graph has no Agent leaf |

The Wiki review and kernel optimization workflows (schema 2) keep their own live adapters ([Live
adapters](#live-adapters)).

**Tests.** `tests/backend/test_workflows_hostmodel.py` and the browser tests `ADP-01 (live adapter)` and `Live run`.
They use the fake agent CLI `tests/fakes/fake-opencode`, which returns queued replies, so they show the adapter's
contract, not a real model's answers. To check a real model, enable `live_models` and click **Check** on a profile
of that provider.

## Composition

A schema-4 graph can call another saved workflow as an Agent (requirements `Agent_System_V7`, contracts
`Composition.md`, modules 05, 07 and 08). The call node is `{"kind": "workflowAgent", "workflow": {"id",
"revision"}, "in", "out", "next"}`. It names an exact child revision; nothing floats to a newer one. The call's
inputs are the child's run inputs, its outputs the child's End outputs, and its routes the child's declared
`returns`. A leaf outcome such as `done` never stands in for `completed` or `partial`. The code is
`native/calls.py` (the runtime), `native/nesting.py` (node paths through calls), `native/dependencies.py` (the
dependency graph), `native/composition.py` with `native/composition/` (the fixture project) and `agents.py` (switch,
adopt and extract).

```bash
# CMP-01 … CMP-12, AGT-01 … AGT-04, VIS-02, DAT-08 (child return), RUN-02, RUN-03, OBS-01 … OBS-03 (no credentials)
.venv/bin/python -m pytest tests/backend/test_workflows_composition.py -q
# the composition fixture project (optimize@1 → round-cycle@1 → candidate@1), with the K1 trace oracle
.venv/bin/python -m backend.app.workflows run-fixtures --release composition-fixture@1
```

**Invocations.** Each call creates one child run (`wf_runs.parent_id`, `root_id`, `depth`, `call_path`). Its id is
derived from the caller's logical operation (`call_key`), so a restart finds the child it already created. A child
runs with its root's adapters, fixture world and pinned closure: the root pins every reachable revision when it
starts (`resolved_json` → `_definitions`), so a later revision of a child never changes a running tree. Fork arms
that call children run as separate invocations; a wait inside a child (or an arm) parks only that invocation. The
caller consumes a child's sealed result exactly once (`wf_returns`). It maps the public outputs, records a `return`
transition and routes on the child's status. A second delivery of the same result is a `duplicate` transition that
changes nothing. A child that fails or blocks makes its caller fail or block at the call node, with the child's
reason.

**Limits.** At most 8 nested calls (`maxCallDepth`), and 100 executable activations per tree (`maxActivations`),
charged once per operation in `wf_charges`. The activation that would exceed the budget blocks the tree with
`root_budget_exhausted`. A call cycle (`workflow_cycle`), a missing child (`dependency_unavailable`), an unbound or
mistyped port (`missing_input`, `unit_mismatch`, `unknown_port`) and an unrouted return (`missing_route`) are refused
when the graph is saved, at the node's JSON path.

**Dependencies.** `GET /workflows/{id}/export` lists every reachable definition under `dependencies` (callees
first). Import, a template and a fixture install them at their exact revisions. An identical stored revision is
kept; different content under the same `id@revision` is refused with 409 `DEPENDENCY_CONFLICT` and nothing is
stored.

**Inspection.** `GET /workflows/runs/{rid}/invocations` returns the whole tree of the run's root: per invocation its
workflow and revision, status and reason, depth, full lexical path, the caller's operation, the return the caller
consumed (with its caller transition and duplicates), its steps and its children, plus the activations charged.
`GET /workflows/runs/list` lists root runs only unless `children=true`. A child the principal may not see appears as
`{"run": null, "restricted": true}`. Each invocation also carries the caller's iteration (`parentIteration`), its own
`iteration`, the `activeNode` while it runs, the versions of its call `inputs`, the caller's versions written from its
result (`returned`) and its local `retries`. The bound Skill of a leaf inside a child opens from the caller with the full node
path (`GET /skill-packages/bound?workflow=optimize&revision=1&path=tune/roundAgent/attempts/build/analyze`, or
`run=` for the revisions a run pinned). The binding names the child revision, the `ancestry` of calls and the full
path. The call node itself has no Skill (`not_agent`, `kind: workflowAgent`), and a child the principal may not see
is 404.

**Switch an implementation, adopt a child revision.** `POST /library/workflows/{id}/implementation/preview {site,
workflow | handler, repair?, revision?}` shows the change at one site: the contract `before` and `after`, which bindings and
routes are `kept`, the child `hierarchy`, the `versions` difference against the site's current child (nodes,
dependencies, grants, interface), the transitive `grants`, the `otherSites` that call the same child, the
`diagnostics`, the `dependencies` from and to, and the `callers` of the workflow being changed. `handler` instead
of `workflow` turns the site back into a Task or Agent leaf of that registered handler (an Agent leaf binds the
handler's role and Skill); an unknown one is `unknown_handler`, both at once 400 `BAD_TARGET`. A site inside a Loop
body works the same way, and a route may be `{node}`, `{repeat}` or `{exit}`. A route that cannot be kept gives `route_repair` with the `lost` outcomes and the child's `returns`.
The `repair` names the bindings (`in`, `out`), new data records (`data`) and a route per return (`next`). The commit
`POST /library/workflows/{id}/implementation {…, revision, token, requestId?}` checks the head and the preview again
and stores the caller's next revision with a receipt (`wf_adoptions`, `source` `workflow`). With `asDraft: true` an
incompatible change is kept as the caller's draft with its errors. Saved revisions and other callers are unchanged.

`GET /library/workflows/{id}/callers` lists every stored call site that names a revision of `id` (`{workflow,
revision, site, child}`; the sites in workflows the principal may not see are absent, not even counted).
`GET /library/workflows/{id}/interface?revision=` says whether a revision can be used as an Agent (`eligible`,
`reason`) and gives its `inputs`, `outputs` and `returns`.

**Extract as Agent.** `POST /library/workflows/{id}/extract/preview {nodes, id, node?, title?}` checks that the
selection (top-level ids, or `loop/node` paths inside one Loop body) has one entry and one exit, contains every Fork with its arms and Join and every Branch with its
Merge (`incomplete_boundary` names the `missing` nodes), and returns values a registered untrusted End passes through.
It shows the derived `boundary` and `interface`, the leaves (with their roles, Skills and grants) that move, and the
child, and the `callers` of the workflow. A selection across scopes is `nested_scope`. A region inside a Loop body may
not cut the Loop's feedback edge: a selected node that routes `repeat` or `exit` is `feedback_edge`. The new call node
then takes the region's place in the body (entry, routes and slot feedback). `POST
/library/workflows/{id}/extract {…, revision, token, requestId?}` stores the child's revision 1 and the
caller's next revision together. With `definition` (the editor's working copy of a workflow never published or with
unpublished edits) instead of `revision`, the preview reads that copy, and the problems the copy already has are not
the extraction's (a problem inside the region is the child's, and blocks it). The commit then stores only the child
and returns the rewritten working copy (`caller`, `callNode`), which the editor keeps until it is saved as the draft
or published. Only a region with one exit is extracted: its child returns `completed` only.

**Delegation.** A call site may name a child only when the principal who makes the change (`?as=`, default
`author`) may see that child and everything it calls in turn (`delegation.py`). For that principal a workflow it may
not see is not there: save, import, validate and the switch / extract previews report `unknown_workflow` (or
`child_not_accessible` at the caller's own call site when the hidden workflow is further down), and a bundled
dependency it may not see is refused with 409 `CHILD_NOT_ACCESSIBLE`. An extraction checks the call sites it moves
into the new child the same way: in both previews (stored head and working copy) a hidden child there reads as an
absent one (`unknown_workflow` at `child.nodes.…`, without its ports), and the commit stores nothing. A switch to a
hidden child revision, its `/interface` and its `/callers` answer 404 `NO_WORKFLOW` with the message an absent one
gets. A run records the principal that started it
(`_principal` among the root's pins, copied to every child). A run whose closure reaches a hidden workflow is refused
before anything runs (409 `CHILD_NOT_ACCESSIBLE`, naming only the caller's call sites). The host policy is checked
again at each hop: when a child is about to be created and when its result is consumed. If the principal may no
longer call it, the caller ends `failed` / `access_denied`, the child is not started, or its result is consumed
unused. What a principal may not see is also kept out of what it reads. The run detail, data, replay, traces and
comparison drop the hidden child's pinned definition (`resolved._restricted` counts them) and replace its run id and
the caller's `call`/`return` decisions with `restricted`. An export leaves the hidden definitions out
(`restricted.dependencies`). The caller's own definition still names the child id.

**Layout.** A graph's layout also keeps which call nodes are expanded inline (`calls: {nodePath: {expanded}}`) and
the child canvas opened last (`view.open`: the call node paths, outermost first). Both round-trip through export and
import. The Main flow view (`view.mode: "focus"`) keeps its own state in `focus`: `open` (the Loop paths shown open),
`shown` (the data ids shown), `calls` (the call node paths expanded inline there, apart from `calls` of the other
views) and its own positions in `nodes` / `data`. Saving drops entries that no longer name a
Loop, node or data id of the graph.

**Simulated in this host:** the composition fixture's leaves (`ScriptedLeaves`: scripted Analyst and Implementer
replies, with the protected system message recorded as a digest only) and its events (`native/composition.py`).

## Agents placed in a workflow

A schema-4 graph can place its own Agents (the Agent stencil of the canvas, requirements `Agent_System_V7`
contracts `Composition.md` "One Agent stencil"). The optional top-level `agents` map holds one spec per Agent id.
Schema 3 has no such map (`unknown_field`), so older graphs and editors are unchanged:

```json
"agents": {"halver": {
  "title": "Halver", "role": "a careful latency analyst", "instructions": "Halve the latency you are given.",
  "model": {"adapter": "agent-cli", "settings": {"provider": "opencode", "model": "fake/alpha"}},
  "skill": "workflow.agent@1", "tools": [],
  "inputs": {"latency": {"type": "LatencyUs"}}, "outputs": {"result": {"type": "LatencyUs"}},
  "outcomes": {"done": ["result"]}}}
```

An Agent node names one Agent: `{"kind": "agent", "handler": "agent:halver", "role": "agent.halver", "skill":
"workflow.agent@1", "in", "out", "next"}`. Several nodes can name the same Agent.

The spec has these fields:

- `title`, `instructions`, `model`, `outputs` and `outcomes` are required. `role` is optional.
- `model` is `{adapter, settings, from?}`. Its settings are checked against the adapter's option contract
  (`registry.MODEL_ADAPTERS`, `profile_settings`), and a fixed setting such as `toolCalls` can't be changed.
- `skill` must be a reviewed package registered on this host: the shipped default `workflow.agent@1`
  (`native/inline/packages/workflow-agent`), or a package of the base release or another native release
  (`skill_unavailable`).
- `tools` is empty by default. It may list `sources.search` and `sources.read` (`inline.TOOLS`), each once
  (`bad_tools`). Any other tool is `tool_unavailable`, with the reason for the known ones (`inline.NOT_OFFERED`:
  `fs.read`, `fs.write`, `shell`, `web`, `roles.invoke`, `publish.answer`).
- `access` is optional: `{"sources": [collection…]}`, distinct names (`bad_access`; any other key is
  `unknown_field`). A source tool needs at least one collection (`missing_access`), and collections need a source
  tool (`unused_access`).
- Port types are types of the release (`unknown_type`). Each outcome lists distinct output ports, and every output
  is written by at least one outcome (`unused_output`).

Every problem has a path under `agents.<id>.` and is reported by `POST /workflows/validate`, on the draft and on
publish.

### AGENTS.md files of a placed Agent

An Agent spec may add `agentsMd: {inherit?, files: [{ref?, title?, text}], isolate?}`, and the schema-4 graph a
top-level `agentsMd: [{ref?, title?, text}]` of shared files. The Agent is given, in order, the shared files (when
it `inherit`s them; a shared library revision the Agent also lists itself, with the same copied text, is given
once, where the Agent lists it, and with different texts is refused: `conflicting_agents_md`) and then its own, in the system message of each model call ("Project instructions
(AGENTS.md)"). With `isolate` (default true) its agent CLI runs with its own AGENTS.md discovery turned off, as an
Agent Studio Agent's (codex still reads `$CODEX_HOME/AGENTS.md`; Antigravity, the OpenCode server and remote
machines can't turn it off, and the run's job notice says so). A file is either written in place or copied from a
library revision: `ref` names it (`name@revision`) and its `text` is the copy, so the workflow's own revision pins
it and a later library revision changes nothing until the author adds it. The library keeps them in
`index.json` (`agentsMd`) and the Library lists them as components of kind `agentsmd`: `GET /library/agents-md`
lists every file and revision, `GET /library/agents-md/{name}` one file with each revision's text, digest, origin
and the workflow revisions that give it (`callers`: head ones, `historical`: older ones), `POST /library/agents-md
{name, text, description?, origin?, create?, base?}` adds a revision (`create`: revision 1 of a new file, a name
taken is refused with `NAME_TAKEN`; `base`: the revision revised, a newer one is refused with `STALE_REVISION`;
the same text and description as the latest revision returns it with `created: false`), and `POST
/library/agents-md/import {path}` reads a Markdown file of this server (at most 64 KB are read; an unreadable file
is `agents_md_unreadable`). `POST /workflows/agents/agents-md/preview {spec, shared}` returns what a placed Agent
spec is given: the files in order (label, bytes, sha256), the exact system-message part its calls get and its
problems. The limits count every file an Agent is given, the shared ones it inherits included. Diagnostics: `bad_agents_md`, `empty_agents_md`, `agents_md_too_large` (64 KB a
file, 256 KB an Agent), `too_many_agents_md`, `duplicate_agents_md`, `conflicting_agents_md`, `bad_ref`, `bad_title`, `unknown_field`. The
files are part of the composed release (`config.inline.agentsMdSha256`, the role's `agentsMd` in the manifest), so
another text is another digest. An Agent without `agentsMd`, in a graph without one, composes exactly as before.

`native/inline.py` composes the base release with the Agents of a definition (`compose`). The result is a release
of the **same name** with a digest of its own. Its metadata records `derivedFrom`, `baseDigest`, `inlineAgents`
and `agentsSha256`. Each Agent becomes an `agent` handler with a role (`agent.<id>`), its Skill package and a model
profile `agent.<id>@inline`, and its handler `config.inline` carries the spec's sha256. `Engine.reg`, the grammar,
the library, the bindings and the Agent grants all read a definition's release through this composition
(`inline.release_for`). A run pins the composed digest, so a revision with a changed spec is a new pin, and a
restart composes the same digest again. An old run keeps its own (`registry_changed` guards a step).

Permissions only narrow. Outputs issue no grant, and a host revocation of the role (`agent.<id>`) refuses the call
before the model is asked.

### Source tools of a placed Agent

An Agent with tools gets a gateway of its own (`runtime._SourceTools`) instead of the tool-less one, and its handler
`config.inline` also carries `tools` and `sources`. An Agent without tools composes exactly as before, so its digest
is unchanged. The model is not given tools of its own. `HostAgentModel` adds the tool protocol of the live adapters
(`live.TOOL_PROTOCOL`) and the manifest to the prompt. When the answer is `{"tool", "args"}`, the host runs it through
the gateway and sends the result back in the same session as untrusted data, or `Tool call denied: …`, until the
answer is an outcome. Each call is checked against:

- the tools the run pinned, minus those the current host policy revokes (`engine.revoked["agent.<id>"]`; a revoked
  tool also leaves the manifest; there is no API that sets it);
- the Agent's `access.sources` that the host configures now (`[workflows.sources]`, `live.source_collections`).
  A live run of an Agent that names a collection the host doesn't configure is refused before it starts
  (`source_unavailable` in `FIXTURE_ONLY`);
- the pinned `maxToolCalls` (`_policy`): one call too many fails the step (`tool_limit`). The adapter also stops
  after `MAX_TOOL_ROUNDS` rounds.

`GitSources` reads only pages inside a collection: never an absolute path, `..`, a hidden file such as `.git`, or a
link out of it, and a `revision` must look like a revision, never an option. Every decision is in the invocation's
`authz`, and its `tools` lists the manifest. The run's `resolved._nodes.<node>` pins `tools` and `access`. The library
item of a placed Agent shows them too. `GET /workflows/agents/options` adds `tools` (the catalogue), `notOffered`,
`sources` (the host's collections) and `maxToolCalls`.

Limitations:

- The `agent-cli` capability `toolCalls` stays fixed `false`. It describes tools of the model's own CLI session, and
  none are offered. The source tools are run by the host, not by that session.
- The model's session is still the one described under [Live model profiles](#live-model-profiles). opencode applies
  its own permission rules in the empty scratch folder, so a read-only session is not enforced there.
- Web search, writing files, running commands and calling other agents are not offered. The host can enforce web
  search only for codex, and read-only only for codex and antigravity (`agents/jobs.py`), and the native leaf
  boundary has no step that asks for an approval. Such tools would need an approval step at the leaf and a provider
  that enforces the scope. Until then they are refused at validation.

A placed Agent only runs live:

- A fixture run of a graph that places one is refused with `AGENTS_LIVE_ONLY`, and the runtime fails such a leaf
  (`agent_live_only`) rather than script it.
- A live run needs `[workflows] live_models = true` and a live profile (`agent-cli`): `LIVE_OFF`, `FIXTURE_ONLY`
  with `scripted_model`.
- A graph made only of placed Agents, control nodes and an End may run live on any release. A task or wait of a
  fixture release still makes it fixture-only (`fixture_world`).

Each call goes through the host agent CLI, the same way as a live model profile (`hostmodel.py`), with the role
sentence and the instructions as the protected prompt. The run's `resolved._nodes.<node>` records the handler,
role, Skill, package digest, model adapter and settings. Each invocation records the model the provider reported.

`GET /workflows/agents/options` lists what the canvas may offer: the reviewed Skills, the adapters with their
option contracts, whether live calls are on, and the default spec. The component library lists each Agent a
visible workflow places as an `agent` component with `placed: true` and its `spec`. **Agent from Library** copies
that spec in, under an id of its own. Adopting a library Skill or model at a placed Agent is refused
(`PLACED_AGENT`): you edit the Agent in its inspector, which makes a new revision.

In the canvas (`NativeCanvas.tsx`):

- **Profiles.** A placed Agent runs live only, so the inspector's **Profile** offers only the live adapters of
  `agents/options` (those with `live`), and **＋ New Agent** starts on one. A spec that already names another profile
  (for example `scripted`, copied or imported) shows it as it is, marked *can't run a placed Agent*. It can't be chosen
  again, and the inspector says which profile to choose instead. A setting the profile doesn't have is listed with a
  **Remove** button.
- **Malformed values.** Ports, outcomes or settings that aren't the expected shape are shown with what they hold, and
  editing that field replaces them. A spec that isn't an object at all can be replaced with a new Agent spec. Undo
  restores it.
- **Host options.** If `agents/options` can't be read, the inspector says so and offers **Retry**, instead of showing
  no profiles or tools.
- **New ports.** The new input and the new output each have their own type picker (`ncv-agent-in-new-type`,
  `ncv-agent-out-new-type`). Both start on the release's `Text` type, else its first string scalar, else its first
  type. They never start on a type the release lacks.
- **Unused Agents.** Deleting the last node of an Agent keeps its spec, so it can be placed again from **Existing
  Agent**. The Agents palette lists each Agent that no node places, in any scope (Loop bodies included), with its
  problem count. **Remove…** deletes one after you confirm, even if it is invalid, and Undo restores it. An Agent in
  use is never removed.
- **Tools and permissions.** With no tool, the summary says that the workflow gives the Agent no tool and that the
  host only sends it its inputs. It also says whether the CLI session is read-only depends on the provider (codex and
  antigravity; not opencode). The only tools offered are the host's read-only source tools.

```bash
# validation, a live run through the fake opencode CLI, restart, new revisions, reuse, refusals, export / import
.venv/bin/python -m pytest tests/backend/test_workflows_inline_agents.py -q
# the source tools: permitted and refused choices, host-run calls, host policy, the call limit, pins, escapes
.venv/bin/python -m pytest tests/backend/test_workflows_inline_agent_tools.py -q
```

The browser tests are `tests/frontend/workflow_agent.spec.ts`.

## HTTP API

All endpoints are under `/api/v1` and need the session; mutating ones also need the CSRF header. Errors are
`{"error": {"code", "message", "details"}}`, and definition problems are in `error.details.problems`.

| method & path | does |
|---|---|
| `GET /workflows` | workflows, templates, fixtures (with release, inputs and expected end), releases, the current release, live adapter status |
| `GET /workflows/registry[?release=]` · `GET /workflows/registry/manifest[?release=]` | handlers, roles, fields, views, and for a native release its `types` and `principals` (`{name: [visibility, …]}`: the observers the Data editor offers under "View as"); the release manifest and digest |
| `GET /workflows/schemas/{name}` | a shipped JSON Schema |
| `GET /workflows/agents/options` | what the Agent stencil may offer: `skills` (reviewed packages), `adapters` (option contracts), `defaultSkill`, `live`, the `default` spec, `handlerPrefix` / `rolePrefix`, `tools`, `notOffered`, `sources`, `maxToolCalls` ([Agents placed in a workflow](#agents-placed-in-a-workflow)) |
| `POST /workflows/validate` | `{definition}`, `{bundle}` or `{text}` → `{errors, warnings}` |
| `POST /workflows/import` · `POST /workflows/templates/{id}` | add a project, bundle, definition or text (or a template) |
| `GET /workflows/{id}[?revision=N]` · `PUT /workflows/{id}` · `DELETE /workflows/{id}` | read, save a revision, delete |
| `PUT /workflows/{id}/layout` · `GET /workflows/{id}/export` | layout; the portable project |
| `GET /workflows/{id}/derived-data[?revision=N]` | a schema-2 graph: its derived data view, computed from the registry's port maps and never stored: `data[]`, one per state field or run input (`id`, `type`, `input`, `visibility`, `producers[]` — one version `<node path>.<port>` per producer port, or `input` — and `readers[]` with `node`, `port`, `via` and `reads`, the versions that may reach that read, `init` for a field's initial value). The canvas folds, expands and moves these nodes; that is `layout.data` (`{folded, x, y}` by field) only. 400 `NOT_SCHEMA2` for a native graph |
| `GET /workflows/{id}/draft` · `PUT /workflows/{id}/draft` · `DELETE /workflows/{id}/draft` | the unpublished working copy of a graph, complete or not: `{definition, layout?, baseRevision?, token?}` → `definition`, `layout`, `baseRevision`, `token`, `valid`, `errors`, `warnings`. It is validated on every read (a missing `revision` is not an error: publishing assigns it) and never runs (`DRAFT_ONLY`). A save names the token it replaces: `DRAFT_CONFLICT` (409) when the draft was saved, published or discarded elsewhere. `PUT /workflows/{id}` with `baseRevision` publishes (`STALE_REVISION`, 409, when the head moved on) and removes the draft, keeping its layout |
| `POST /workflows/{id}/runs[?wait=true]` | `{mode: "fixture", fixture?, autopilot?, inputs?, revision?}` or `{mode: "live", inputs}`. A native workflow takes `{mode: "fixture", revision?, fixture?, inputs?, values?}`: `inputs` are typed run inputs by name, `values` names a stored version (`{input: valueId}`) per run input, and what neither gives comes from the fixture (without `fixture`: the release's default world) |
| `GET /workflows/runs/list?workflow=` · `GET /workflows/runs/{rid}[?as=]` · `GET /workflows/runs/{rid}/traces[?as=]` | runs; a run in full (release, seal, ledger, intents, inbox, world, actions); the roles' private traces (403 `AUDIT_DENIED` when revoked). A schema-2 run `?as=author` is the reduced author view |
| `POST /workflows/events` · `POST /workflows/runs/{rid}/poll` | an authenticated delivery `{type, payload, account?, deliveryId?}`; check the merge now |
| `POST /workflows/runs/{rid}/fixture` | `{action}`: one of the run's `actions` |
| `POST /workflows/tick` · `POST /workflows/recover` | time out waits; resume runs |
| `GET /workflows/runs/{rid}/data[?as=]` | native runs: every data version with its producer, consumers and origin; pins, bindings, invocations with the captured input and loader receipt |
| `GET /workflows/runs/{rid}/artifact?ref=&version=[&as=]` | the bytes of an artifact the run bound, for a principal its readers include (403 otherwise) |
| `GET /workflows/runs/{rid}/replay[?iteration=&loop=&as=]` | native runs: one committed iteration (default: the last): each node's state and route, and per input the version that was read, or `pending` / `skipped`. No newer value is substituted |
| `POST /workflows/{id}/expose` | `{source, field, row, consumer, revision?, dryRun?}`: wire one row of a folded collection to a consumer through a registered projection task and its typed output → a new revision and `added`; with `dryRun` only the graph it would save |
| `GET /workflows/runs/{a}/compare/{b}[?as=]` | changed pins and bindings, each data node, the first differing value, the Agent inputs |
| `GET /workflows/{id}/mapping[?revision=N]` | `consumers[]`, one per port a projection serves: `consumer` (`node.port`), `data`, `type`, `projection`, `handler`, `source`, `sourceType`, `fields[]` (`id`, `type`, `visibility`, `required`, `included`), the selection `requiredIds`, and what the selection chooses from: `collection` (the path of the keyed collection in the source), `key` (its row key) and `candidates` (the row ids the release can select, known without a stored value) |
| `POST /workflows/{id}/preview[?as=]` | `{consumer, requiredIds?, include?, valueId? \| value?, revision?, definition?}` → the projected value or its diagnostics (`ok`, `value`, `diagnostics`, `fieldCount`, `itemCount`, `units`). `revision` is the saved revision to project with, `definition` an unsaved draft instead; a `value` sent as a principal without the restricted visibility has its restricted paths filled in by the server |
| `POST /workflows/{id}/bindings` | Commit binding `{consumer, requiredIds, revision?}` → a new revision, made from `revision`, on the release that projects exactly that (`created: false` when that revision exists; `NO_RELEASE`, `UNCHANGED`, 409 `INCOMPATIBLE_RELEASE` with the affected ports) |
| `GET /workflows/{id}/values[?as=][&revision=N]` | `inputs[]` (`name`, `data`, `type`, `restricted`: the restricted paths of the type) of that revision and the stored `values[]` as the principal may see them |
| `POST /workflows/{id}/values[?as=]` | a new immutable version: `{name, value \| fixture, origin, base?, reason?, sourceRun?, sourceData?, revision?}`. A `simulation` or `correction` names the observed data version (`sourceRun`, `sourceData`), and a `correction` its `reason`; errors `INVALID_VALUE` (with `problems[]`), `NO_SOURCE`, `NO_REASON`, `BAD_SOURCE`, `ACCESS_DENIED` |
| `POST /workflows/{id}/types/preview[?as=]` | `{type, draft, revision?}` → the schema draft's `changes[]`, `compatible`, the `affected[]` ports of that revision, the saved `examples[]` and `adoption` |
| `POST /workflows/{id}/types/save` | `{type, draft, revision?}` → 201 the next revision of that record type in a new release of the family, derived from the revision's release and registered in the component library: `release`, `digest`, `base`, `created` (200 and `false` when that revision was saved before), `typeRevision`, `changes[]`, `compatible` and the `problems[]` an adoption would meet. Nothing is adopted; 400 `NO_CHANGE`, `NOT_RECORD`, `INVALID_DRAFT` |
| `POST /workflows/{id}/types/adopt` | `{release, revision?}` → a new revision bound to that type revision's release (`source: type`); 409 `INCOMPATIBLE_RELEASE` with one problem per affected port when a type the graph uses changes incompatibly (nothing stored; earlier revisions stay pinned); 400 `NO_RELEASE`, `NOT_A_TYPE_REVISION` (the release differs in more than its types) |
| `GET /library[?q=&kind=&release=&accepts=&produces=&status=&archived=&as=]` | the components the principal may see: `items[]` (`kind`, `id`, `title`, `description`, `status`, `types`, and per kind `revisions`, `callers`, `inputs`, `outputs`, `outcomes`, `role`, `skill`, `model`, `tools`, `roles`) |
| `GET /library/skills/{name}[?as=]` | `revisions[]`: `ref`, `digest`, `package`, `files`, `permits` (release, handler, role), `source` (`release` or `published`), `origin`, `archived`, `available`, `status`, `callers`, `historical`, `diagnostics` |
| `POST /library/skills/publish[?as=]` | `{draft, snapshot, requestId?}` → 201 `skill`, `revision`, `digest`, `created`, `release` (`release`, `digest`, `base`, `created`); 403 `source_denied` (nothing written) while the principal's `source` privilege on the workflow the draft was forked from is revoked |
| `POST /library/skills/approve` | `{ref, release, handler}` → the release that is `release` with that handler's role bound to the published `ref` (registered once) |
| `POST /library/skills/archive` | `{ref, archived}` |
| `POST /library/workflows/{id}/fork[?as=]` | `{id, revision?}` → 201 `workflow`, `origin` (`workflow`, `revision`, `definition`, `forkedAt`), `draft`; 409 `ID_TAKEN`, 404 `NO_REVISION` |
| `GET /library/models/{name}[?as=]` | `adapters` (the option contract of each registered adapter) and `revisions[]`: `ref`, `adapter`, `settings`, `capabilities`, `scripted`, `source` (`release` or `created`), `permits`, `callers`, `historical`, `status` |
| `POST /library/models` | `{name, adapter?, settings}` → 201 `ref`, `revision`, `settings`, `created`; 400 `BAD_PROFILE` with `details.problems[]` (`path`, `code`, `message`) |
| `POST /library/models/approve` | `{ref, release, handler}` → the release that is `release` with that handler's role bound to the profile `ref` (registered once); 409 `INCOMPATIBLE_MODEL` when the profile lacks a required capability |
| `POST /library/workflows/{id}/adoptions/preview` | `{sites: [[node path]], skill \| model, revision?}` → `head`, `diff`, `affected`, `otherSites`, `from`, `to`, `diagnostics`, `unchanged`, `runnable`, `token` |
| `POST /library/workflows/{id}/adoptions` · `GET /library/workflows/{id}/adoptions` | `{sites, skill \| model, revision, token, requestId?}` → 201 the receipt (`fromRevision`, `toRevision`, `sites`, `from`, `to`, `diff`, `replayed`); the receipts of a workflow |
| `GET /library/visibility[?as=]` · `POST /library/visibility` | the restricted workflows the principal may see; `{workflow, visibility}` |
| `GET /library/access[?as=]` · `POST /library/access` | the revoked privileges per workflow; `{workflow, principal, privilege: source \| execution \| audit, granted}` → `revoked` |
| `GET /workflows/runs/{rid}/invocations[?as=]` | `root`, `selected` and the invocation `tree` of the run's root (see [Composition](#composition)); `GET /workflows/runs/list?children=true` lists child invocations too |
| `POST /library/workflows/{id}/implementation/preview` | `{site: [node path], workflow: {id, revision}, repair?: {in, out, next, data}, revision?}` → `before`, `after`, `node`, `kept`, `orphaned`, `hierarchy`, `versions`, `grants`, `otherSites`, `diagnostics`, `unchanged`, `runnable`, `token` |
| `POST /library/workflows/{id}/implementation` | `{site, workflow, repair?, revision, token, requestId?, asDraft?}` → 201 the receipt (`fromRevision`, `toRevision`, `replayed`), or with `asDraft` the caller's `draft` and `diagnostics`; 409 `NOT_ADOPTABLE`, `STALE_PREVIEW`, `DRAFT_CONFLICT`, `REQUEST_CONFLICT` |
| `POST /library/workflows/{id}/extract/preview` · `POST /library/workflows/{id}/extract` | `{nodes, id, node?, title?, revision?}` → `boundary`, `interface`, `grants`, `child`, `diagnostics`, `runnable`, `token`; the commit (`revision`, `token`, `requestId?`) → 201 the receipt with `created` |

## Where the code is

`backend/app/workflows/`:

| file | contents |
|---|---|
| `definition.py`, `schema.py`, `schemas/` | the format, validation, schema-1 conversion, the closed JSON Schemas |
| `registry.py`, `fields.py`, `fields4.py` | releases, handlers, roles, typed fields |
| `engine.py` | the executor |
| `isolation.py` | the tool gateway, grants and the audit |
| `adapters.py` | adapter contracts |
| `wiki4.py`, `perf4.py` | the revision-4 handlers and roles |
| `wiki.py`, `perf.py` | the `reference@1` handlers |
| `fixtures4.py`, `fixtures_wiki4.py`, `fixtures_perf4.py`, `fixtures.py` | the synthetic worlds |
| `oracle.py`, `traces/` | the trace oracle and the hand-written traces |
| `live.py` | the live adapters |
| `routes.py`, `views2.py` | the API; the author's reduced view of a schema-2 run |
| `__main__.py` | the CLI |
| `templates/`, `templates/legacy/`, `skills/` | the templates (revision 4; the `reference@1` ones) and the roles' Skills |
| `native/` | schema 3 / 4: `grammar.py`, `runtime.py`, `types.py`, `packages.py`, `registry.py`, `profile.py` (the profile releases, handlers, scripted model and fixtures; the copied fixture files in `profile/`), `service.py` (the Data editor's server side), `calls.py`, `nesting.py`, `dependencies.py`, `composition.py` and `composition/` (composition: the runtime, nested paths, the dependency graph, the fixture project), `inline.py` and `inline/` (Agents placed in a workflow: spec checks, composition with the release, the default Skill) |
| `agents.py`, `library.py`, `bindings.py` | switch / adopt / extract an Agent implementation; the component library; bound Skills |

The UI is `frontend/src/components/Workflows.tsx` (`DataEditor.tsx` for schema 3 / 4). The tests are
`tests/backend/test_workflows*.py`, the `Workflows:` test in `tests/frontend/app.spec.ts` and
`tests/frontend/native.spec.ts`.
