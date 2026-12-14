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
- [Live call (ADP-01)](#live-call-adp-01): the one real model call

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
synthetic in the app. The one exception is a single real model call made by hand for ADP-01 (see
[Live call](#live-call-adp-01)).

| integration | adapter | live here | in this qualification |
|---|---|---|---|
| models of native Agent leaves | `scripted` (fixture); `agent-cli` (opencode, codex, antigravity CLI) | yes, opt-in (`live_models`) | scripted Analyst; `agent-cli` against the fake opencode CLI; one real call (opencode, Claude Haiku 5.5 on Amazon Bedrock) for ADP-01 |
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

The run of 14 December 2026, on the Stage 4 review round 2 commit (parent `ea84e60`), Linux x86-64, Python 3.14, Node 22, no GPU.
The per-case records are in [V7_QUALIFICATION.md](V7_QUALIFICATION.md). Each record has the case ID, the mode, the
revision and environment, the command, the expected and observed results, the verdict, the first divergence and the
evidence. That file was written by `qualify_v7.py --junit … --playwright-json …` from the runs below.

| run | result |
|---|---|
| `scripts/test.sh` (the whole backend regression suite) | 912 passed, 1 failed: `test_github_hub.py::test_pr_file_content_for_expanding_the_diff`, a known timing-flaky test unrelated to V7. It passes when run again. |
| Playwright, the 10 V7 browser specs (composition, library, native, canvas, bound, countloop, skills, run01, review4, e13) | 55 passed (run on the round 1 commit; round 2 changed no frontend file) |
| `run-fixtures --release all` | 67/67 fixtures as expected |
| `author_demo_v7.py` | 9/9 steps OK |
| `tools/check_bundle.py` (in the package) | Kit OK, 124 case IDs |
| the qualification | **115 passed, 2 failed, 7 out of scope, 0 unavailable** (of 124) |
| one real call of the live `agent-cli` adapter (ADP-01), by hand | the check passed; it showed the tool divergence that fails ADP-01 (see [Live call](#live-call-adp-01)) |

**Simulated services.** Every result above comes from simulated services and is labelled synthetic in the app,
except the one live call below:

- the scripted models of the fixtures and the fake agent CLIs (`tests/fakes/fake-opencode`, `fake-codex`, `fake-agy`).
  The tests of the live `agent-cli` adapter (ADP-01) run against the fake opencode CLI, so no model is called by them.
- the fixture worlds for the wiki sources, GitHub (PRs, checks, merges, webhooks), the bench and the profiler. No
  network was used.
- the principals (`?as=`) and the release approval.
- the browser server's fake sign-in and review queue (`tests/frontend/start_server.py`).

No performance improvement is inferred from any of these runs: every latency in them is a scripted number.

**Failed.**

| case | first divergence |
|---|---|
| ADP-01 | The assembled tool lists of the two roles hold only their permitted actions, and no credential value is exported (the tests). But in the one real call, opencode ran the session as its `build` agent, which allows every action. The real tool list offered to the model was therefore the CLI's own tools, not the empty list an `agent-cli` profile permits. The model used no tool. `_read_only` makes a session read-only only for codex and antigravity (`backend/app/agents/jobs.py`). |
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


<a id="live-call-adp-01"></a>
## Live call (ADP-01)

On 14 December 2026 (main at `0cf389b`) the live `agent-cli` adapter was called once against a real model, with the
user's approval. This was a live call, not a scripted fixture. `qualify_v7.py` does not repeat it, and it reports
the call from its record [`tests/acceptance/live/adp01-2026-12-14.json`](../tests/acceptance/live/adp01-2026-12-14.json).

- **How.** A temporary instance on 127.0.0.1 had its own empty state directory and workspace, and
  `live_models = true` was set in that instance only. One profile, `host-haiku@1` (`agent-cli`, provider
  `opencode`, model `bedrock-runtime-anthropic/global.anthropic.claude-haiku-5-5`), ran one isolated check
  (`POST /api/v1/library/models/host-haiku/check`). The provider was the real opencode CLI v2.5.1 with its own
  Amazon Bedrock login. The deployed service and its library were not touched.
- **Requested and observed.** The model identity was requested as `opencode` /
  `bedrock-runtime-anthropic/global.anthropic.claude-haiku-5-5`. The provider reported the same model as the one
  that answered (variant `default`), which the opencode session export `ses_d89d4dd16ffelyJCrm45vW7Rpx`
  confirms. The provider names no immutable model build, so a later call may answer differently.
- **Result.** The call was one assistant message, with finish reason `end_turn`, 4 input tokens and 29 output
  tokens (plus a 7,797-token prompt-cache write). It took 2.5 s. The reply was exactly the probe's JSON object, and
  validation was ok. opencode reports a cost of 0 for this provider, which means the cost is not reported, not that
  it was zero.
- **No credential.** The stored profile, the check report and the record were compared with the host's Bedrock
  token values, and none was found.
- **Divergence.** opencode ran the session as its `build` agent, whose permissions allow every action
  (`opencode debug agents`). The app restricts a `_read_only` session only for codex and antigravity, so the
  model was offered the CLI's own tools, although the profile's `toolCalls` is fixed `false`. The model used none.
  This is why ADP-01 is recorded as failed.
- **Not covered.** This was one call of one profile, not two roles. The roles' tool lists are checked by the
  tests.
