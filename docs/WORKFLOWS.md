# Workflows: the visual agent workflow engine

**Agent systems → Workflows** is where you edit and run *workflows*: versioned definitions made of agents, tasks,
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

In the app: click **Agent systems** in the activity bar. Under **Workflows**, pick a template, click **+ Add**, then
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
  many tool calls with `tool_limit`.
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
| model | each invocation is a new agent session of the configured provider / model (origin `agentsys`), read-only, in an empty scratch folder under `<state dir>/workflow-sandbox/`. Tools are offered as a JSON protocol and run by the engine through the role's gateway. The gateway's 20-call limit applies |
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
- **ISO-04** is checked on the stored transitions and decisions, not through the UI.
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
# the UI demonstration (edit A's mapping into B, run, compare), against the production build
(cd frontend && npm run build && npx playwright test native.spec.ts)
# check the two supplied graphs against the grammar and the registered releases
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/native/profile/workflow-A.json
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/native/profile/workflow-B.json
```

**The format.**
- Schema 3 has closed objects, a `data` record per data node (`type`, plus `input` or `literal`), `in` / `out` port
  maps, at least one typed output per node, and `{"node": id}` routes.
- Schema 4 is schema 3 plus a required `returns`: a non-empty, unique subset of `completed` / `partial`.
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

**Pins.** A run's `resolved_json` holds these separately:
- `_identity` (product release, graph schema, workflow, revision, registry release);
- `_release` (the digest);
- `_nodes` (with each package digest);
- `_packages`;
- `_bindings` (with the projection config).

Every data version is a `wf_data` row. The checkpoint names the current version of each data node (`docs/SCHEMA.md`).

**Simulated in this host:**
- the observer principals (`?as=author|reviewer`);
- the scripted model;
- the synthetic artifact store (`fixture/trace-7`, `fixture/trace-8`);
- the fixture inputs.

Commit binding does not create new releases. It binds the registered release of the same family whose manifest
equals the current one except that projection's `requiredIds`, and refuses any other selection (`NO_RELEASE`).

| row | revision | input | result |
|---|---|---|---|
| A + initial | 1 (`profile-demo@1`) | `input-initial.json` | `expected-A.json`: the Analyst gets bandwidth only, gap 6 |
| A + expanded | 1 | `input-expanded.json` | the same Agent input; a new data version for `source` |
| B + expanded | 2 (`profile-demo@2`) | `input-expanded.json` | `expected-B.json`: bandwidth, then L2 hit rate |
| B + reordered | 2 | `input-reordered.json` | the same as B (selection order, not row order) |
| B + initial | 2 | `input-initial.json` | `failed` / `invalid_input`, `missing_selected_id` at `source.counters[id=l2_hit]`, zero model calls |

## HTTP API

All endpoints are under `/api/v1` and need the session; mutating ones also need the CSRF header. Errors are
`{"error": {"code", "message", "details"}}`, and definition problems are in `error.details.problems`.

| method & path | does |
|---|---|
| `GET /workflows` | workflows, templates, fixtures (with release, inputs and expected end), releases, the current release, live adapter status |
| `GET /workflows/registry[?release=]` · `GET /workflows/registry/manifest[?release=]` | handlers, roles, fields, views; the release manifest and digest |
| `GET /workflows/schemas/{name}` | a shipped JSON Schema |
| `POST /workflows/validate` | `{definition}`, `{bundle}` or `{text}` → `{errors, warnings}` |
| `POST /workflows/import` · `POST /workflows/templates/{id}` | add a project, bundle, definition or text (or a template) |
| `GET /workflows/{id}[?revision=N]` · `PUT /workflows/{id}` · `DELETE /workflows/{id}` | read, save a revision, delete |
| `PUT /workflows/{id}/layout` · `GET /workflows/{id}/export` | layout; the portable project |
| `POST /workflows/{id}/runs[?wait=true]` | `{mode: "fixture", fixture?, autopilot?, inputs?}` or `{mode: "live", inputs}` |
| `GET /workflows/runs/list?workflow=` · `GET /workflows/runs/{rid}` · `GET /workflows/runs/{rid}/traces` | runs; a run in full (release, seal, ledger, intents, inbox, world, actions); the roles' private traces |
| `POST /workflows/events` · `POST /workflows/runs/{rid}/poll` | an authenticated delivery `{type, payload, account?, deliveryId?}`; check the merge now |
| `POST /workflows/runs/{rid}/fixture` | `{action}`: one of the run's `actions` |
| `POST /workflows/tick` · `POST /workflows/recover` | time out waits; resume runs |
| `GET /workflows/runs/{rid}/data[?as=]` | native runs: every data version with its producer, consumers and origin; pins, bindings, invocations with the captured input and loader receipt |
| `GET /workflows/runs/{rid}/artifact?ref=&version=[&as=]` | the bytes of an artifact the run bound, for a principal its readers include (403 otherwise) |
| `GET /workflows/runs/{a}/compare/{b}[?as=]` | changed pins and bindings, each data node, the first differing value, the Agent inputs |
| `GET /workflows/{id}/mapping` · `POST /workflows/{id}/preview` | each consumer's selection; `{consumer, requiredIds?, include?, valueId? \| value?}` → the projected value or its diagnostics |
| `POST /workflows/{id}/bindings` | Commit binding `{consumer, requiredIds}` → a new revision on the release that projects exactly that |
| `GET /workflows/{id}/values[?as=]` · `POST /workflows/{id}/values` | versioned inputs and examples; `{name, value \| fixture, origin, base?, reason?, sourceRun?, sourceData?}` |
| `POST /workflows/{id}/types/preview` | `{type, draft}` → the schema draft's changes, compatibility, affected ports and examples |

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
| `routes.py` | the API |
| `__main__.py` | the CLI |
| `templates/`, `templates/legacy/`, `skills/` | the templates (revision 4; the `reference@1` ones) and the roles' Skills |
| `native/` | schema 3 / 4: `grammar.py`, `runtime.py`, `types.py`, `packages.py`, `registry.py`, `profile.py` (the profile releases, handlers, scripted model and fixtures; the copied fixture files in `profile/`), `service.py` (the Data editor's server side) |

The UI is `frontend/src/components/Workflows.tsx` (`DataEditor.tsx` for schema 3 / 4). The tests are
`tests/backend/test_workflows*.py`, the `Workflows:` test in `tests/frontend/app.spec.ts` and
`tests/frontend/native.spec.ts`.
