# Workflows: the visual agent workflow engine

**Agent systems → Workflows** is where you edit and run *workflows*: versioned definitions made of agents, tasks,
waits, bounded loops and an end node, executed by a durable engine. It implements
`Agent_Workflow_Implementation_Requirements.md`. Two templates ship with it, **Wiki evidence review** and
**Kernel performance optimization**, each with seeded fixtures that run with no credentials, no network and no GPU.

> **Synthetic data.** Fixture runs use scripted models, a synthetic versioned source store, a fake benchmark runner,
> a fake GitHub and a clock you control. Every number, source, PR and commit in a fixture run is made up. The UI
> shows these runs with a **FIXTURE · … · synthetic data** badge, and live runs with **LIVE**.

## Contents

- [Quick start](#quick-start): setup, launch, verify
- [The definition format](#the-definition-format)
- [The node registry](#the-node-registry)
- [The executor](#the-executor)
- [Fixtures](#fixtures)
- [Live adapters](#live-adapters)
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

# verify: the engine runs every fixture and checks its outcome (11 fixtures, prints PASS / FAIL per fixture)
.venv/bin/python -m backend.app.workflows run-fixtures
.venv/bin/python -m backend.app.workflows run-fixtures perf wiki --json      # just some, as JSON

# verify: the acceptance tests (§8.1, §8.2, ENG-01..07, ISO-01..03, API, CLI, live adapters)
.venv/bin/python -m pytest -q tests/backend/test_workflows.py
# the browser test of the editor and the run view
(cd frontend && npx playwright test -g "Workflows:")

# check a definition file
.venv/bin/python -m backend.app.workflows validate backend/app/workflows/templates/kernel-performance-optimization.json

# launch: the app server (the workflow engine starts with it and resumes unfinished runs)
scripts/start.sh                  # foreground; or scripts/service.sh install for a background user service
```

`.venv/bin/python -m backend.app.workflows run-fixtures` exits 0 only if every fixture ends with its expected status
and exit reason. It uses a temporary database and leaves no state behind.

In the app: click **Agent systems** in the activity bar. Under **Workflows**, pick a template, click **+ Add**, then
open the **Runs** tab and click a **▶ fixture** button.

## The definition format

A definition is JSON (`schemaVersion` 1). The layout (node positions) is **not** part of it: it is stored apart and
never changes how a run executes.

```json
{"schemaVersion": 1, "id": "kernel-performance-optimization", "revision": 1, "entry": "optimization_loop",
 "nodes": {
   "optimization_loop": {"kind": "loop", "entry": "profile", "maxIterations": 4,
     "carry": ["currentBaseline", "prHistory", "measurements", "hypotheses", "initialBaseline"],
     "nodes": {
       "profile":    {"kind": "task",  "handler": "perf.profile_baseline", "next": {"ready": {"node": "experiment"}, "target_met": {"exit": "target_met"}}},
       "wait_merge": {"kind": "wait",  "handler": "perf.wait_for_merge",
                      "config": {"event": "pull_request.merged", "correlateBy": ["repository", "targetBranch", "optimizationPrId"], "timeoutSeconds": 86400},
                      "next": {"merged": {"node": "verify"}, "unvalidated": {"exit": "unvalidated_merge"}, "timeout": {"exit": "merge_timeout"}}}
     },
     "next": {"target_met": "result", "budget_exhausted": "result", "merge_timeout": "result"}},
   "result": {"kind": "end", "handler": "perf.result"}}}
```

(The listing is shortened; the full templates are in `backend/app/workflows/templates/`.)

| node kind | keys | meaning |
|---|---|---|
| `agent` | `handler`, `next`, `inputs`? | a registered role: its own skill, tools and resources, and one fresh session per invocation |
| `task` | `handler`, `next`, `inputs`? | deterministic code: gates, measurements, PR creation |
| `wait` | `handler`, `next`, `config` {`event`, `correlateBy`, `timeoutSeconds`} | parks the run until a correlated event arrives or the timeout passes (outcome `timeout`) |
| `loop` | `entry`, `maxIterations` (1–50), `carry`, `nodes`, `next` {exit reason: node} | a bounded scope; loops do not nest |
| `end` | `handler` | assembles the output and maps the exit reason to a terminal status |

A route (`next[outcome]`) is exactly one of `{"node": id}` (a forward edge in the same scope),
`{"repeat": id}` (start the next iteration at that node, keeping only the `carry` fields) or `{"exit": reason}`
(leave the loop through its `next[reason]`). A repeat past `maxIterations` leaves through `budget_exhausted`.

Validation refuses unknown keys, unknown handlers, a handler of the wrong kind, an `inputs` mapping to a field of
another type, outcomes without a route, routes for outcomes the handler does not have, unknown targets, loops
without a bound, and cycles of forward edges. Each problem has a `path` (for example
`nodes.optimization_loop.nodes.experiment.next.candidate`) and, for a route, the `edge`. The editor marks the
node and the edge in red and won't save until every problem is fixed.

**Revisions.** Saving a changed definition stores a new revision. Saving the same content again stores nothing.
A run pins the revision it started on, together with the SHA-256 of every role's skill. Editing the workflow, or a
skill, never changes a running or finished run. If a pinned skill changes while a run is still going, the run fails
with `SKILL_REVISION_CHANGED`.

**Import / export.** **Export** downloads `{definition, layout}`. **Import…** accepts that file or a bare definition.

## The node registry

`GET /api/v1/workflows/registry` lists every handler with its kind, typed inputs, writes, outcomes and external
effects, plus the fields and views those inputs can draw on. The inspectors are built from this list.

| handler | kind | outcomes |
|---|---|---|
| `wiki.research` | agent (`wiki.researcher`) | done |
| `wiki.source_review` | agent (`wiki.source_reviewer`) | done |
| `wiki.source_gate` | task | usable, need_evidence, unresolved |
| `wiki.write` | agent (`wiki.writer`) | done |
| `wiki.final_review` | agent (`wiki.final_reviewer`) | done |
| `wiki.review_gate` | task | approved, need_evidence, rewrite, unresolved |
| `wiki.result` | end | approved → completed; unresolved_evidence, budget_exhausted → partial |
| `perf.profile_baseline` | task | ready, target_met |
| `perf.experiment` | agent (`perf.engineer`) | candidate, no_candidate |
| `perf.validate_candidate` | task | accepted, rejected |
| `perf.create_linked_prs` | task | ready |
| `perf.wait_for_merge` | wait | merged, unvalidated, timeout |
| `perf.verify_and_promote` | task | continue, target_met, blocked |
| `perf.result` | end | target_met → completed; no_candidate, budget_exhausted → partial; merge_timeout, unvalidated_merge, post_merge_verification_failed → blocked |

**Isolation.** Each role is given only its own skill (`backend/app/workflows/skills/`), its tools and its input
views. A tool call outside the role is denied and recorded in the invocation. The Writer never sees review markers,
and an instruction found inside a source stays data (ISO-01..03).

## The executor

- **Durable.** Run state, the transition log, operations, artifacts, waits and events are in SQLite (`wf_*` tables,
  [SCHEMA.md](SCHEMA.md)). Each step is a conditional update on the run's `version`. After a restart, runs are
  recovered and continue from their last committed transition.
- **Idempotent side effects.** Each node execution has an operation id `{run}:{loop}:{iteration}:{node}`. An external
  effect (a PR, a published answer) is looked up by its key before it is made again, so a retry opens no second PR.
- **Retries.** An infrastructure error retries the node within the same iteration, up to 2 times, then fails with
  `INFRA_RETRIES_EXHAUSTED`. Output that does not satisfy the handler's contract is retried once, then fails with
  `INVALID_OUTPUT`.
- **Waits and events.** The wait is registered before the run yields. An event that arrived earlier is kept and
  matched. Events are deduplicated per channel, type and correlation fields, and each one is consumed, rejected or
  acknowledged. Timeouts are checked every 30 s, and on demand by `POST /workflows/tick`.
- **Terminal status** (§7.3): the end node maps the exit reason to `completed`, `partial` or `blocked`. Failures are
  `failed` with an error code: `INFRA_RETRIES_EXHAUSTED`, `INVALID_OUTPUT`, `ACCESS_DENIED`, `SKILL_REVISION_CHANGED`
  or `NO_TERMINAL_STATUS`.

**The run view** (Runs tab) shows:

- the status, active node, iteration (of at most N), attempts and retries, the event it waits for and until when,
  the exit reason and the error;
- the canvas with visited, active and waiting nodes;
- the trace per iteration, with each transition's outcome, route and *decision used*: the commit, baseline and
  evidence revisions the decision was based on. Click a row for the full record;
- artifacts, agent invocations (role, pinned skill and hash, tools, denied calls) and events;
- for fixture runs, the synthetic world: fake PRs and the clock.

## Fixtures

Fixture runs rebuild their adapters from the world stored with the run, so they also survive a restart.

| fixture | workflow | expected end |
|---|---|---|
| `wiki` | wiki-evidence-review | completed / approved (§8.1 steps 1–3) |
| `wiki-stale-approval` | wiki-evidence-review | completed / approved; a late approval stays historical (§8.1 step 4) |
| `wiki-unchanged` | wiki-evidence-review | partial / unresolved_evidence |
| `wiki-overreach` | wiki-evidence-review | completed / approved after a rewrite |
| `wiki-injection` | wiki-evidence-review | completed / approved; the injected instruction stays data |
| `perf` | kernel-performance-optimization | completed / target_met in two merged rounds (§8.2) |
| `perf-rejected` | kernel-performance-optimization | completed / target_met after a rejected candidate |
| `perf-post-merge-fail` | kernel-performance-optimization | blocked / post_merge_verification_failed |
| `perf-timeout` | kernel-performance-optimization | blocked / merge_timeout |
| `perf-changed-head` | kernel-performance-optimization | blocked / unvalidated_merge |
| `perf-target-met` | kernel-performance-optimization | completed / target_met with no experiment |

With **autopilot** on (the default), the synthetic world merges PRs and delivers events by itself. With it off, the
run waits, and the run view's controls drive it: **Merge the waiting PR**, **Push a changed head**,
**Advance the clock 1 day**, **Continue**.

## Live adapters

A **▶ Live run…** uses real services. It is configured in `[workflows]` of `config.toml` (keys in
[CONFIGURATION.md](CONFIGURATION.md#workflows--live-adapters-of-the-workflow-engine)). The form is prefilled with
the fixture's inputs; replace them with real ones.

| adapter | live implementation | configuration |
|---|---|---|
| model | each role runs as a new agent session of the configured provider / model (origin `agentsys`), read-only, in an empty scratch folder under `<state dir>/workflow-sandbox/`. Tools are offered as a JSON protocol and run by the engine through the role's gateway; up to 16 tool rounds | `[workflows.model]` `provider`, `model` (default: the app's default) |
| sources | Git checkouts. A file's revision is the short hash of the last commit that changed it; older revisions are read with `git show` | `[workflows.sources]` name = folder (relative to the workspace, or absolute) |
| bench | trusted shell commands you write, each printing one JSON object | `[workflows.bench]` |
| GitHub | the `gh` CLI with the host's login. A PR body carries `<!-- waw-workflow-op: KEY -->`, so a retried operation finds the PR it already opened | `[workflows.github]` `gh`, `poll`, `poll_seconds` |
| publisher | answers are written to `<state dir>/workflow-answers/` | — |

**Bench commands.** The engine fills in `{repository}`, `{commit}`, `{workload}`, `{samples}`, `{params}`,
`{baseline}`, `{hypothesis}` and `{artifact}`, each shell-quoted. Other braces (for example inline JSON) are left
as written. Expected output:

| key | prints |
|---|---|
| `device` | `{"id": "<device id>"}`. It must equal the run's `device.id` input |
| `measure` | `{"samples": [<positive numbers>], "artifact": "..."}`, called once per workload |
| `correctness` | `{"passed": true, ...}` |
| `profile` | the profile of the target workload |
| `experiment` | `{"head": "<commit>", "branch": "...", "diff": "...", ...}` for the hypothesis on the baseline |
| `read_artifact` | an artifact's content (optional) |

A non-zero exit, missing JSON, or a wrong sample count is a measurement error. The node retries, and after its retry
budget the run fails with `INFRA_RETRIES_EXHAUSTED`.

**Merge events.** A live run waiting for a merge asks GitHub every `poll_seconds` (default 120). **Check the merge
on GitHub** asks right away. A webhook relay can also post the event:

```bash
curl -X POST http://127.0.0.1:8765/api/v1/workflows/events -H "X-CSRF-Token: …" --cookie … \
  -H 'Content-Type: application/json' \
  -d '{"type":"pull_request.merged","payload":{"repository":"org/kernels","targetBranch":"main","optimizationPrId":42,"head":"<sha>","mergedCommit":"<sha>"}}'
```

## HTTP API

All endpoints are under `/api/v1` and need the session; mutating ones also need the CSRF header. Errors are
`{"error": {"code", "message", "details"}}`, and definition problems are in `error.details.problems`.

| method & path | does |
|---|---|
| `GET /workflows` | workflows, templates, fixtures (with their inputs), live adapter status |
| `GET /workflows/registry` | handlers, fields, views |
| `POST /workflows/validate` | `{definition}` → `{errors, warnings}` |
| `POST /workflows/import` · `POST /workflows/templates/{id}` | add a definition (or a template) |
| `GET /workflows/{id}[?revision=N]` · `PUT /workflows/{id}` · `DELETE /workflows/{id}` | read, save a revision, delete |
| `PUT /workflows/{id}/layout` · `GET /workflows/{id}/export` | layout; `{definition, layout}` |
| `POST /workflows/{id}/runs[?wait=true]` | `{mode: "fixture", fixture, autopilot}` or `{mode: "live", inputs}` |
| `GET /workflows/runs/list?workflow=` · `GET /workflows/runs/{rid}` · `GET /workflows/runs/{rid}/traces` | runs, a run in full, the roles' private traces |
| `POST /workflows/events` · `POST /workflows/runs/{rid}/poll` | a live event; check the merge now |
| `POST /workflows/runs/{rid}/fixture` | `{action: merge \| push \| advance_clock \| continue, seconds?, sha?}` |
| `POST /workflows/tick` · `POST /workflows/recover` | time out waits; resume runs |

## Where the code is

`backend/app/workflows/`:

| file | contents |
|---|---|
| `definition.py` | format and validation |
| `registry.py`, `fields.py` | handlers and typed fields |
| `engine.py` | the executor |
| `adapters.py` | adapter contracts |
| `isolation.py` | role gateway |
| `wiki.py`, `perf.py` | the two workflows' handlers |
| `fixtures.py` | the synthetic worlds |
| `live.py` | the live adapters |
| `routes.py` | the API |
| `__main__.py` | the CLI |
| `templates/`, `skills/` | the templates and the roles' skills |

The UI is `frontend/src/components/Workflows.tsx`, and the tests are `tests/backend/test_workflows.py` and the
`Workflows:` test in `tests/frontend/app.spec.ts`.
