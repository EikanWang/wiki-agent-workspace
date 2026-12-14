# V7 qualification: cases, integrations and the author demonstration

This is the delivery record of the requirements package `Agent_System_V7` (stages 1 to 4). It lists how to install
and launch, the exact automated commands, the supported schemas and integrations, the simulated services, and the
verdict of each of the 124 case IDs of the package's `acceptance/Cases.csv`. The behaviour itself is described in
[WORKFLOWS.md](WORKFLOWS.md) and, for the user, in [USER_GUIDE.md](USER_GUIDE.md).

## Contents

- [Install and launch](#install-and-launch)
- [Automated commands](#automated-commands)
- [Supported schemas](#supported-schemas)
- [Integration matrix](#integration-matrix): which service is live on this host, which is simulated
- [Author demonstration](#author-demonstration)
- [Test report](#test-report): the verdict of every case

## Install and launch

Deployment, upgrade and removal are in [DEPLOYMENT.md](DEPLOYMENT.md); the non-interactive steps for an agent are in
[AGENT_DEPLOYMENT.md](AGENT_DEPLOYMENT.md). In short:

```bash
scripts/install.sh --yes --workspace ~/wiki --agents none --with none   # as your own user, never as root
scripts/service.sh status && scripts/doctor.sh                         # both exit 0: deployed
```

For development, from a fresh checkout (Python 3.11+, Node 18+; no credential or GPU is needed):

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock && .venv/bin/python -m pip install -e . --no-deps
(cd frontend && npm ci && npm run build)
```

Then open the app, click **Agent systems** in the activity bar, add a template under **Workflows** and use its
**Runs** tab. Live model calls of native workflows stay off until `live_models = true` is set in `[workflows]` of
`config.toml` (see [Live model profiles](WORKFLOWS.md#live-model-profiles)).

## Automated commands

```bash
# the whole host regression suite (backend; real Git and tmux, fake agent CLIs), then the browser tests
scripts/test.sh
scripts/test.sh --e2e
# every workflow fixture end to end, with the hand-written trace oracle (PASS / FAIL per case)
.venv/bin/python -m backend.app.workflows run-fixtures --release all
# the qualification: runs the evidence tests of every case and writes report.md / report.json
.venv/bin/python tests/acceptance/qualify_v7.py --out /tmp/v7-report
.venv/bin/python tests/acceptance/qualify_v7.py --out /tmp/v7-report --no-e2e     # without the browser
# the author demonstration (offline, simulated services, about half a minute)
.venv/bin/python tests/acceptance/author_demo_v7.py --out /tmp/v7-demo
# the requirements package's own structural check (run inside the package directory)
python3 tools/check_bundle.py
```

The qualification reads the case map [`tests/acceptance/v7_cases.json`](../tests/acceptance/v7_cases.json): for each
case ID, the tests that are its evidence, and the part of the case they do not reach (`gap`), or why the case is
out of scope. It refuses to run when the map and `Cases.csv` name different cases. A case whose evidence test fails
or is missing fails; a case with a gap fails at that gap, even when its tests pass.

## Supported schemas

| schema | what | status |
|---|---|---|
| workflow schema 1 | the first Agent workflows | imported only: upgraded once through the compatibility manifest (`reference@1`) and reported; an ambiguous one is refused |
| workflow schema 2 | the V4 engine graphs (Wiki evidence review, kernel performance optimization), releases `reference@1`, `reference@4` | stored, edited, run and exported as written |
| workflow schema 3 | native canvases (latency canvas, Skill probe) | stored, edited, run and exported as written |
| workflow schema 4 | native data-flow graphs with typed data, mappings and Workflow Agents (profile demo, composition project) | the current format |
| portable project | a workflow with its layout and the exact closure of the child revisions it calls | import and export |
| Skill package | the byte-preserving package format of module 03 (names, comments, CRLF, non-ASCII, binary files, modes) | edit, check, publish |
| database | migrations `0031_native_data` … `0034_workflow_composition` (additive) | applied at start; no stored definition is rewritten |

## Integration matrix

"Live here" means the host has a supported live adapter for it. "In this qualification" says what the evidence used.
No live service was called by the qualification: every result below comes from simulated services and is labelled
synthetic in the app.

| integration | adapter | live here | in this qualification |
|---|---|---|---|
| models of native Agent leaves | `scripted` (fixture); `agent-cli` (opencode, codex, antigravity CLI) | yes, opt-in (`live_models`) | scripted Analyst; `agent-cli` against the fake opencode CLI |
| models of schema-2 roles (Wiki, kernel optimization) | `LiveModel`: a fresh read-only agent CLI session per invocation | yes (`[workflows.model]`) | scripted fixture roles; the session protocol against the fake CLIs |
| wiki sources | Git checkouts (`[workflows.sources]`) | yes | the fixture wiki world (`fixtures_wiki4.py`) |
| GitHub (PRs, checks, merges, events) | `gh` CLI with the host's login; merge poll; webhook relay | yes, not verified against GitHub | the fixture GitHub (`fixtures_perf4.py`, composition fixtures) |
| bench, correctness, profiler, candidate build | trusted shell commands (`[workflows.bench]`) | yes, not verified (no GPU) | the fixture bench; stub commands |
| Skill host (library, packages, releases) | the in-app library under the state directory | yes | the real library on a temporary state directory |
| principals (author, reviewer) | the `?as=` query | simulated | simulated |
| release approval | the host approves its own derived release | simulated | simulated |
| candidate host tests, model comparison, trials, remote trial jobs | none | not offered | out of scope (E06, E09, E14, E16, E22, E26, E27) |

The live integrations that were never run against the real service are listed in
[WORKFLOWS.md](WORKFLOWS.md#not-verified-live).

## Author demonstration

`tests/acceptance/author_demo_v7.py` runs the real app through its HTTP API on a new temporary state directory and
prints what each step observed. Every model, wiki, GitHub and bench in it is simulated, and none of its numbers is
a performance result.

| step | what it shows |
|---|---|
| 1a–1e | a new metric (L2 hit rate) as a new value version that changes neither the graph nor the Analyst's input; an explicit mapping (preview, **Commit binding** → revision 2, `profile-demo@2`) that gives only that call the metric; a server restart; the saved revision 1 reopened, its old run showing its original input, and revision 1 still running with its own pin |
| 2 | a nested retry: `optimize` → `round-cycle` → `candidate`, three child attempts where the first (99 µs) is retried, and only the verified 76 and 69 µs reach the parent |
| 3 | evidence invalidation: the stale release summary `E12@1` invalidates claims C7 and C9, which are rewritten on `E12@2` |
| 4 | recovery without duplicate advancement: the executor restarts while the run waits for a merge; the merge notification delivered twice resumes once and promotes once |
| 5 | migrations: the four additive database migrations and no definition migration; a schema-2 and a schema-3 project are imported, reopened unchanged and run |

## Test report

The run of 14 December 2026, on the Stage 4 review round 1 commit (parent `fdbb102`), Linux x86-64, Python 3.14, Node 22, no GPU.
The per-case records are in [V7_QUALIFICATION.md](V7_QUALIFICATION.md). Each record has the case ID, the mode, the
revision and environment, the command, the expected and observed results, the verdict, the first divergence and the
evidence. That file was written by `qualify_v7.py --junit … --playwright-json …` from the runs below.

| run | result |
|---|---|
| `scripts/test.sh` (the whole backend regression suite) | 910 passed, 2 failed: `test_github_hub.py::test_pr_file_content_for_expanding_the_diff` and `test_bench.py::test_runs_definitions_locks_compare_ab[local]`, known timing-flaky tests unrelated to V7. Both pass when run again. |
| Playwright, the 10 V7 browser specs (composition, library, native, canvas, bound, countloop, skills, run01, review4, e13) | 55 passed |
| `run-fixtures --release all` | 67/67 fixtures as expected |
| `author_demo_v7.py` | 9/9 steps OK |
| `tools/check_bundle.py` (in the package) | Kit OK, 124 case IDs |
| the qualification | **116 passed, 1 failed, 7 out of scope, 0 unavailable** (of 124) |

**Simulated services.** Every result above comes from simulated services and is labelled synthetic in the app:

- the scripted models of the fixtures and the fake agent CLIs (`tests/fakes/fake-opencode`, `fake-codex`, `fake-agy`).
  The live `agent-cli` adapter (ADP-01) was exercised against the fake opencode CLI, so no model was called.
- the fixture worlds for the wiki sources, GitHub (PRs, checks, merges, webhooks), the bench and the profiler. No
  network was used.
- the principals (`?as=`) and the release approval.
- the browser server's fake sign-in and review queue (`tests/frontend/start_server.py`).

No performance improvement is inferred from any of these runs: every latency in them is a scripted number.

**Failed.**

| case | first divergence |
|---|---|
| DAT-05 | The simulated copy is forked with its own origin and value identity, the original bytes stay unchanged, and a live run refuses the copy (`SIMULATION_NOT_LIVE`). But no profile value carries approved claims or live gate evidence, so the case's last clause ("approved claims and live gate evidence stay associated with the original") is not shown. No live gate has run on this host. |

**Out of scope.** E06, E09, E14, E16, E22, E26 and E27 are optional capabilities of modules/03-Skills.md §8.1 that
this host does not offer: candidate host tests, live model comparison and evaluation, and remote trial jobs.
For E14 and E22 the portion this host supports is run, and a failure there would fail the case:

- **E14.** The run part: without a candidate release, verifying a draft is refused and names the missing
  prerequisite. Opening the bound package creates no run or invocation, and the package an invocation loaded is the
  one its run records. Not run: "then with one", a host test through an approved candidate release whose invocation
  names the candidate's package identity.
- **E22.** The run part: the author sees the host's order (check → host test, absent with its reason → publish →
  approve → adopt). Asking for the host test, or publishing before the check, is refused with zero production
  writes. Not run: the host-test step itself, a passing host test of the checked snapshot before publication.

