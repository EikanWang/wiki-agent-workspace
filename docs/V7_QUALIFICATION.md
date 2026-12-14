# V7 qualification report

Revision the review round 2 commit (parent ea84e60), run on its working tree · Linux-7.0.0-43-generic-x86_64-with-glibc2.43 · Python 3.14.4 · Node v22.22.1

Simulated services:

- models: the scripted Analyst / Writer / reviewers of the fixtures (backend/app/workflows/fixtures*.py), and the fake agent CLIs tests/fakes/fake-opencode, fake-codex, fake-agy (the live adapter's provider in these runs)
- wiki sources, GitHub (PRs, checks, merges, webhooks), the bench and the kernel profiler: the fixture worlds (fixtures_wiki4.py, fixtures_perf4.py, composition fixtures); no network is used
- the Skill host: the in-app skill library and packages under a temporary state directory
- the browser tests' server: tests/frontend/start_server.py (fake GitHub / Google sign-in, fake review queue)

Totals: failed 2, out of scope 7, passed 115 (of 124)

| Case | Verdict | Mode | Observed | First divergence |
|---|---|---|---|---|
| LIB-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| LIB-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| LIB-03 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| LIB-04 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| ADP-01 | failed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services); live adapter `agent-cli` against the fake agent CLI (a simulated provider: no model was called); LIVE, not re-run by this script: one real call of `agent-cli` on 2026-12-14 (opencode → bedrock-runtime-anthropic/global.anthropic.claude-haiku-5-5, reported by the provider; validation ok), recorded in `tests/acceptance/live/adp01-2026-12-14.json` | 5/5 evidence tests passed; the evidence does not reach the whole case | evidence gap: the assembled tool lists of the two roles hold only their permitted actions and no credential value is exported (the tests); but the one real call (opencode, the live record) ran as opencode's `build` agent, which allows every action: the real tool list offered to the model was the CLI's own tools, not the empty list the agent-cli profile permits (`_read_only` restricts only codex and antigravity). The model used no tool in that call |
| ADP-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| ADP-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| DAT-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| DAT-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| DAT-03 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| DAT-04 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| DAT-05 | failed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed; the evidence does not reach the whole case | evidence gap: the simulated copy is forked from an observed result with its own origin and value identity, the original bytes stay unchanged and a live run refuses it (SIMULATION_NOT_LIVE); but no profile value carries approved claims or live gate evidence (no live gate has run on this host and native values have no claim record), so their staying with the original is not shown |
| DAT-06 | passed | backend modules called directly (pytest, temporary state; no app, no server) (1 of 6 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 6 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (4 of 6 backend tests) | 6/6 evidence tests passed | — |
| DAT-07 | passed | the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| DAT-08 | passed | backend modules called directly (pytest, temporary state; no app, no server) (1 of 3 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests) | 3/3 evidence tests passed | — |
| AGT-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| AGT-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| AGT-03 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| AGT-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| VIS-01 | passed | browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| VIS-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| VIS-03 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| RUN-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| RUN-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 3/3 evidence tests passed | — |
| RUN-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests) | 3/3 evidence tests passed | — |
| OBS-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| OBS-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| OBS-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests) | 3/3 evidence tests passed | — |
| E01 | passed | backend modules called directly (pytest, temporary state; no app, no server) (2 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests) | 3/3 evidence tests passed | — |
| E02 | passed | backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| E03 | passed | backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services) | 4/4 evidence tests passed | — |
| E04 | passed | backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| E05 | passed | backend modules called directly (pytest, temporary state; no app, no server) | 2/2 evidence tests passed | — |
| E06 | out of scope | none | not run | optional capability not offered by this host (When offering host tests. modules/03-Skills.md §8.1): no candidate-binding host tests offered |
| E07 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| E08 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| E09 | out of scope | none | not run | optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): model comparison with live adapters/evaluators not implemented |
| E10 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 5/5 evidence tests passed | — |
| E11 | passed | backend modules called directly (pytest, temporary state; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests) | 3/3 evidence tests passed | — |
| E12 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| E13 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 5 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 5 backend tests); browser (Playwright, production build, e2e server with simulated services) | 6/6 evidence tests passed | — |
| E14 | out of scope | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed (the supported portion) | candidate-release host tests are not offered (modules/03-Skills.md §8.1 'Candidate execution: when offering host tests'; skill_verification.py). Not run: 'then with one': with an approved candidate release, a host test runs the draft's snapshot through that release and the invocation record names the candidate's package identity. Run (the portion this host supports): without a candidate release the verification is refused naming the missing prerequisite, opening the bound package creates no run or invocation, and an invocation's verified package is the one its run records |
| E15 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 7 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (6 of 7 backend tests); browser (Playwright, production build, e2e server with simulated services) | 8/8 evidence tests passed | — |
| E16 | out of scope | none | not run | optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): comparisons and trials not implemented |
| E17 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| E18 | passed | the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests) | 3/3 evidence tests passed | — |
| E19 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 3/3 evidence tests passed | — |
| E20 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 3/3 evidence tests passed | — |
| E21 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| E22 | out of scope | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed (the supported portion) | candidate-release host tests are not offered (modules/03-Skills.md §8.1; skill_verification.py). Not run: the host-test step of the order (a passing host test of the checked snapshot before publication). Run (the portion this host supports): the host's order check → host test (absent, with its reason) → publish → approve → adopt is shown to the author, and asking for the absent host test or publishing without the check is refused with zero production writes |
| E23 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| E24 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| E25 | passed | backend modules called directly (pytest, temporary state; no app, no server) | 3/3 evidence tests passed | — |
| E26 | out of scope | none | not run | optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): trials not implemented |
| E27 | out of scope | none | not run | optional capability not offered by this host (When launching jobs. modules/03-Skills.md §8.1): trial job launching not implemented |
| E28 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| E29 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 3/3 evidence tests passed | — |
| E30 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 2/2 evidence tests passed | — |
| ENG-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state) | 1/1 evidence tests passed | — |
| ENG-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| ENG-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ENG-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ENG-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ENG-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ENG-07 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ISO-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ISO-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ISO-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CFG-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| WIKI-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| WIKI-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| WIKI-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| REC-01 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| REC-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| ISO-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| CFG-02 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| CFG-03 | passed | backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| WIKI-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| WIKI-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| PERF-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-07 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-08 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ISO-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| REC-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-09 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| PERF-10 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-11 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-12 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| PERF-13 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| WIKI-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| ISO-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| WIKI-07 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| ENG-08 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CAN-01 | passed | browser (Playwright, production build, e2e server with simulated services) | 1/1 evidence tests passed | — |
| CAN-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |
| CAN-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CAN-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| CAN-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CAN-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CAN-07 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (3 of 4 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 4 backend tests) | 4/4 evidence tests passed | — |
| CAN-08 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| CAN-09 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| CAN-10 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CAN-11 | passed | backend modules called directly (pytest, temporary state; no app, no server) (1 of 6 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 6 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 6 backend tests) | 6/6 evidence tests passed | — |
| CAN-12 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| CAN-13 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 2/2 evidence tests passed | — |
| CAN-14 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CMP-01 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 4/4 evidence tests passed | — |
| CMP-02 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| CMP-03 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CMP-04 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CMP-05 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 1/1 evidence tests passed | — |
| CMP-06 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests) | 2/2 evidence tests passed | — |
| CMP-07 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 2/2 evidence tests passed | — |
| CMP-08 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 3/3 evidence tests passed | — |
| CMP-09 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests) | 3/3 evidence tests passed | — |
| CMP-10 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 4 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 4 backend tests) | 4/4 evidence tests passed | — |
| CMP-11 | passed | the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) | 3/3 evidence tests passed | — |
| CMP-12 | passed | the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services) | 3/3 evidence tests passed | — |

## Records

### LIB-01 (Product, acceptance/Product.md:7)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Use one Skill in two permitted callers. Save a draft and create a new revision.
- **Expected:** Neither binding changes. After explicit adoption only the selected caller's resolved digest changes.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it
cd frontend && npx playwright test library.spec.ts -g "LIB\\-01:\\ a\\ published\\ revision\\ changes\\ no\\ binding;\\ after\\ an\\ ex"
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/frontend/library.spec.ts::LIB-01: a published revision changes no binding; after an explicit adoption only the selected caller binds it`

### LIB-02 (Product, acceptance/Product.md:8)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Race two adoption previews from the same head. Retry the winning request after losing the reply.
- **Expected:** One new revision. The other preview is stale. The retry returns the original authorized receipt.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt`

### LIB-03 (Product, acceptance/Product.md:9)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Archive a pinned component and reopen a historical run. Then make its bytes unavailable.
- **Expected:** Exact authorized historical resolution first. An explicit missing-pin diagnostic next. No fallback.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib03_an_archived_pin_resolves_exactly_then_reports_missing_bytes
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib03_an_archived_pin_resolves_exactly_then_reports_missing_bytes`

### LIB-04 (Product, acceptance/Product.md:10)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Revoke visibility of one caller and inspect dependencies.
- **Expected:** Hidden caller names, counts and graph fragments are absent from the user's views and exports.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib04_a_hidden_caller_is_absent_from_every_view_of_the_viewer tests/backend/test_workflows_composition.py::test_h3_h6_use_as_agent_and_the_callers_of_a_shared_child
cd frontend && npx playwright test library.spec.ts -g "LIB\\-04:\\ a\\ caller\\ the\\ principal\\ may\\ not\\ see\\ is\\ absent\\ from\\ th"
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib04_a_hidden_caller_is_absent_from_every_view_of_the_viewer`, `tests/frontend/library.spec.ts::LIB-04: a caller the principal may not see is absent from the Skill's callers, its count and the lists`, `tests/backend/test_workflows_composition.py::test_h3_h6_use_as_agent_and_the_callers_of_a_shared_child`

### ADP-01 (Product, acceptance/Product.md:11)

- **Verdict:** failed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services); live adapter `agent-cli` against the fake agent CLI (a simulated provider: no model was called); LIVE, not re-run by this script: one real call of `agent-cli` on 2026-12-14 (opencode → bedrock-runtime-anthropic/global.anthropic.claude-haiku-5-5, reported by the provider; validation ok), recorded in `tests/acceptance/live/adp01-2026-12-14.json`
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reuse one model profile in two roles with different tools.
- **Expected:** Each real assembled tool list contains only its permitted actions. No credential value appears in the export.
- **Observed:** 5/5 evidence tests passed; the evidence does not reach the whole case
- **First divergence:** evidence gap: the assembled tool lists of the two roles hold only their permitted actions and no credential value is exported (the tests); but the one real call (opencode, the live record) ran as opencode's `build` agent, which allows every action: the real tool list offered to the model was the CLI's own tools, not the empty list the agent-cli profile permits (`_read_only` restricts only codex and antigravity). The model used no tool in that call
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_adp01_one_model_adapter_serves_roles_with_their_own_tool_lists tests/backend/test_workflows_hostmodel.py::test_the_agent_cli_contract_pins_provider_and_model_and_stores_no_secret tests/backend/test_workflows_hostmodel.py::test_a_live_native_run_calls_the_pinned_live_profile_and_is_labelled_live
cd frontend && npx playwright test library.spec.ts -g "ADP\\-01\\ \\(live\\ adapter\\):\\ a\\ profile\\ on\\ the\\ host's\\ agent\\ CLI\\ is\\ "
cd frontend && npx playwright test native.spec.ts -g "Live\\ run:\\ the\\ Analyst\\ adopted\\ on\\ a\\ live\\ model\\ profile\\ \\(the\\ f"
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_adp01_one_model_adapter_serves_roles_with_their_own_tool_lists`, `tests/backend/test_workflows_hostmodel.py::test_the_agent_cli_contract_pins_provider_and_model_and_stores_no_secret`, `tests/backend/test_workflows_hostmodel.py::test_a_live_native_run_calls_the_pinned_live_profile_and_is_labelled_live`, `tests/frontend/library.spec.ts::ADP-01 (live adapter): a profile on the host's agent CLI is made from the form and checked in isolation; requested and observed identity are shown`, `tests/frontend/native.spec.ts::Live run: the Analyst adopted on a live model profile (the fake opencode CLI) answers a run labelled LIVE`, `tests/acceptance/live/adp01-2026-12-14.json`

### ADP-02 (Product, acceptance/Product.md:12)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Change model revision to one lacking a required capability.
- **Expected:** The preview marks the incompatible binding and prevents activation. The earlier run keeps its own settings.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_adp02_a_model_revision_lacking_a_required_capability_is_marked_and_never_activated
cd frontend && npx playwright test library.spec.ts -g "ADP\\-02:\\ a\\ model\\ revision\\ that\\ lacks\\ a\\ required\\ capability\\ is"
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_adp02_a_model_revision_lacking_a_required_capability_is_marked_and_never_activated`, `tests/frontend/library.spec.ts::ADP-02: a model revision that lacks a required capability is marked in the preview and cannot be activated; a compatible one is adopted at one caller`

### ADP-03 (Product, acceptance/Product.md:13)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Request a write under a read-only fixture and then use an authorized isolated sink.
- **Expected:** Deny the first call. The second produces one effect receipt even after a duplicate.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_adp03_a_write_is_denied_without_the_grant_and_the_isolated_sink_records_a_duplicate_once tests/backend/test_workflows_acceptance7.py::test_adp03_in_a_run_the_read_only_role_is_denied_the_write_and_a_duplicate_submission_is_one_receipt
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_adp03_a_write_is_denied_without_the_grant_and_the_isolated_sink_records_a_duplicate_once`, `tests/backend/test_workflows_acceptance7.py::test_adp03_in_a_run_the_read_only_role_is_denied_the_write_and_a_duplicate_submission_is_one_receipt`

### DAT-01 (Product, acceptance/Product.md:14)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Load the profile project. Append L2 to the declared collection and keep the initial mapping.
- **Expected:** A new value version appears. No type or graph revision changes. The Analyst payload still equals expected A.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_profile_demo_through_the_api tests/backend/test_workflows_acceptance7.py::test_dat01_dat02_a_value_row_changes_no_type_or_graph_and_only_the_reviewed_binding_selects_it
cd frontend && npx playwright test native.spec.ts -g "Data\\ editor:\\ edit\\ workflow\\ A's\\ mapping\\ into\\ workflow\\ B,\\ run\\ "
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_profile_demo_through_the_api`, `tests/frontend/native.spec.ts::Data editor: edit workflow A's mapping into workflow B, run both and compare`, `tests/backend/test_workflows_acceptance7.py::test_dat01_dat02_a_value_row_changes_no_type_or_graph_and_only_the_reviewed_binding_selects_it`

### DAT-02 (Product, acceptance/Product.md:15)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Give the Analyst access to L2 through a reviewed mapping change. Reverse the source row order.
- **Expected:** Only that binding includes L2. The projected input equals expected B in the declared selection order.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_profile_demo_through_the_api tests/backend/test_workflows_acceptance7.py::test_dat01_dat02_a_value_row_changes_no_type_or_graph_and_only_the_reviewed_binding_selects_it
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_profile_demo_through_the_api`, `tests/backend/test_workflows_acceptance7.py::test_dat01_dat02_a_value_row_changes_no_type_or_graph_and_only_the_reviewed_binding_selects_it`

### DAT-03 (Product, acceptance/Product.md:16)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Add an optional record field, then change the unit of the required latency field.
- **Expected:** Prior callers remain pinned. The unit change blocks an incompatible adoption and identifies the affected port.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_dat03_schema_draft_compatibility tests/backend/test_workflows_acceptance7.py::test_dat03_a_unit_change_blocks_the_adoption_at_the_affected_ports_and_prior_callers_stay_pinned
cd frontend && npx playwright test native.spec.ts -g "DAT\\-03:\\ a\\ schema\\ draft\\ saved\\ as\\ a\\ type\\ revision\\ is\\ adopted;\\ "
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_dat03_schema_draft_compatibility`, `tests/backend/test_workflows_acceptance7.py::test_dat03_a_unit_change_blocks_the_adoption_at_the_affected_ports_and_prior_callers_stay_pinned`, `tests/frontend/native.spec.ts::DAT-03: a schema draft saved as a type revision is adopted; a unit change is saved but its adoption is refused at the affected ports`

### DAT-04 (Product, acceptance/Product.md:17)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** In the example edit a map, a Markdown document and a trace reference.
- **Expected:** All three survive save and reopen. The Analyst receives none. The preview does not execute the content.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_profile_demo_through_the_api
cd frontend && npx playwright test native.spec.ts -g "Value\\ editors:\\ numbers\\ as\\ typed,\\ zero,\\ absent,\\ null,\\ maps,\\ d"
cd frontend && npx playwright test native.spec.ts -g "DAT\\-04:\\ a\\ map,\\ a\\ Markdown\\ document\\ and\\ a\\ trace\\ reference\\ sur"
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_profile_demo_through_the_api`, `tests/frontend/native.spec.ts::Value editors: numbers as typed, zero, absent, null, maps, documents, artifacts and restricted paths`, `tests/frontend/native.spec.ts::DAT-04: a map, a Markdown document and a trace reference survive save and reopen; the Analyst gets none; nothing is executed`

### DAT-05 (Product, acceptance/Product.md:18)

- **Verdict:** failed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Fork a simulated copy of an observed result and change the latency.
- **Expected:** The new run has a distinct origin and value identity. Original bytes, approved claims and live gate evidence stay associated with the original.
- **Observed:** 2/2 evidence tests passed; the evidence does not reach the whole case
- **First divergence:** evidence gap: the simulated copy is forked from an observed result with its own origin and value identity, the original bytes stay unchanged and a live run refuses it (SIMULATION_NOT_LIVE); but no profile value carries approved claims or live gate evidence (no live gate has run on this host and native values have no claim record), so their staying with the original is not shown
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_profile_demo_through_the_api tests/backend/test_workflows_native.py::test_native_requests_are_refused_with_their_own_codes
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_profile_demo_through_the_api`, `tests/backend/test_workflows_native.py::test_native_requests_are_refused_with_their_own_codes`

### DAT-06 (Product, acceptance/Product.md:19)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (1 of 6 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 6 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (4 of 6 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Supply zero, false, null, a missing required value and a duplicate collection key in separate inputs.
- **Expected:** Preserve valid zero and false. Reject null on a non-nullable field, required absence and duplicate keys with distinct diagnostics.
- **Observed:** 6/6 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_dat06_zero_false_null_absent_duplicate_are_distinct tests/backend/test_workflows_native.py::test_the_projection_rejects_before_any_model_call tests/backend/test_workflows_acceptance7.py::test_dat06_null_absence_and_duplicate_keys_are_refused_through_the_api_with_distinct_codes tests/backend/test_workflows_acceptance7_r1.py::test_dat06_zero_is_stored_run_and_reaches_the_agents_projected_input tests/backend/test_workflows_acceptance7_r1.py::test_dat06_false_is_stored_and_run_as_a_boolean_input_and_is_not_null_zero_or_a_string tests/backend/test_workflows_acceptance7_r1.py::test_dat06_false_reaches_the_agents_captured_and_model_input
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_dat06_zero_false_null_absent_duplicate_are_distinct`, `tests/backend/test_workflows_native.py::test_the_projection_rejects_before_any_model_call`, `tests/backend/test_workflows_acceptance7.py::test_dat06_null_absence_and_duplicate_keys_are_refused_through_the_api_with_distinct_codes`, `tests/backend/test_workflows_acceptance7_r1.py::test_dat06_zero_is_stored_run_and_reaches_the_agents_projected_input`, `tests/backend/test_workflows_acceptance7_r1.py::test_dat06_false_is_stored_and_run_as_a_boolean_input_and_is_not_null_zero_or_a_string`, `tests/backend/test_workflows_acceptance7_r1.py::test_dat06_false_reaches_the_agents_captured_and_model_input`

### DAT-07 (Product, acceptance/Product.md:20)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Fold 100 counters, pin one and expose its value to another consumer.
- **Expected:** One collection persists. Pinning changes only layout. Wiring creates a typed projection and checks access. No implicit 100-port expansion.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_dat07_fold_pin_and_expose_one_of_100_counters tests/backend/test_workflows_native.py::test_dat07_a_folded_collection_stays_one_value_and_one_port
cd frontend && npx playwright test canvas.spec.ts -g "DAT\\-07:\\ a\\ collection\\ stays\\ one\\ data\\ node;\\ a\\ row\\ is\\ pinned\\ in"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_dat07_fold_pin_and_expose_one_of_100_counters`, `tests/backend/test_workflows_native.py::test_dat07_a_folded_collection_stays_one_value_and_one_port`, `tests/frontend/canvas.spec.ts::DAT-07: a collection stays one data node; a row is pinned in the layout and exposed through a projection task`

### DAT-08 (Product, acceptance/Product.md:21)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (1 of 3 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Select a restricted field via a raw map, alias and a child return.
- **Expected:** Reject each path. The restricted value never enters the downstream prompt, preview, ordinary trace or unauthorized export.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_dat08_restricted_fields_cannot_be_selected tests/backend/test_workflows_composition.py::test_dat08_a_restricted_field_returned_by_a_child_is_refused_at_its_consumer tests/backend/test_workflows_native.py::test_restricted_values_are_reduced_for_the_author_in_every_view
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_dat08_restricted_fields_cannot_be_selected`, `tests/backend/test_workflows_composition.py::test_dat08_a_restricted_field_returned_by_a_child_is_refused_at_its_consumer`, `tests/backend/test_workflows_native.py::test_restricted_values_are_reduced_for_the_author_in_every_view`

### AGT-01 (Product, acceptance/Product.md:22)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Bind an analyst to one Skill and reuse it in two child invocations.
- **Expected:** Two separate activations, one exact Skill revision per call and no shared private memory.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_agt01_one_skill_reused_in_separate_child_invocations
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_agt01_one_skill_reused_in_separate_child_invocations`

### AGT-02 (Product, acceptance/Product.md:23)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replace a leaf with a child that returns completed and partial while the caller only handles done.
- **Expected:** The preview requires explicit route repair before activation. The existing saved revision still runs.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_agt02_a_child_with_two_returns_needs_an_explicit_route_repair
cd frontend && npx playwright test composition.spec.ts -g "a\\ Task\\ switches\\ to\\ round\\-cycle@1:\\ route\\ repair,\\ keep\\ as\\ draf"
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_agt02_a_child_with_two_returns_needs_an_explicit_route_repair`, `tests/frontend/composition.spec.ts::a Task switches to round-cycle@1: route repair, keep as draft; a full repair commits a revision`

### AGT-03 (Product, acceptance/Product.md:24)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Open a composite then one of its nested leaves.
- **Expected:** Only the leaf offers bound Skill access. The resolver uses the child revision, full path, ancestry and current permission.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_agt03_only_the_nested_leaf_offers_its_bound_skill
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_agt03_only_the_nested_leaf_offers_its_bound_skill`

### AGT-04 (Product, acceptance/Product.md:25)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Adopt a revised child at one of two sibling call sites and restart during a run.
- **Expected:** Existing run resumes its pinned child. Only the selected site of the new caller revision uses the updated dependency.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp10_agt04_a_run_keeps_its_pinned_child_and_only_the_adopting_site_changes tests/backend/test_workflows_composition.py::test_agt04_adopting_a_new_child_revision_at_one_of_two_sibling_sites_through_the_api
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp10_agt04_a_run_keeps_its_pinned_child_and_only_the_adopting_site_changes`, `tests/backend/test_workflows_composition.py::test_agt04_adopting_a_new_child_revision_at_one_of_two_sibling_sites_through_the_api`

### VIS-01 (Product, acceptance/Product.md:26)

- **Verdict:** passed
- **Mode:** browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Wire a multi-output node and consume one output twice. Switch all three canvas views.
- **Expected:** Multiple readers share one value version. The graph has one connection model. View changes do not change execution.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
cd frontend && npx playwright test canvas.spec.ts -g "VIS\\-01:\\ the\\ three\\ views\\ are\\ synchronized\\ and\\ never\\ change\\ th"
cd frontend && npx playwright test review4.spec.ts -g "VIS\\-01:\\ one\\ output\\ read\\ twice\\ shares\\ one\\ value\\ version;\\ swit"
```
- **Evidence:** `tests/frontend/canvas.spec.ts::VIS-01: the three views are synchronized and never change the definition`, `tests/frontend/review4.spec.ts::VIS-01: one output read twice shares one value version; switching the three views changes neither the definition nor the execution`

### VIS-02 (Product, acceptance/Product.md:27)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Extract an eligible subgraph, then attempt to extract half of a fork.
- **Expected:** The valid extraction preserves public behavior and grants. The incomplete extraction identifies the missing boundary.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_vis02_agt04_extract_a_subgraph_and_adopt_it_one_site_at_a_time
cd frontend && npx playwright test composition.spec.ts -g "Extract\\ as\\ Agent\\ refuses\\ half\\ a\\ fork\\ with\\ the\\ missing\\ bounda"
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_vis02_agt04_extract_a_subgraph_and_adopt_it_one_site_at_a_time`, `tests/frontend/composition.spec.ts::Extract as Agent refuses half a fork with the missing boundary, and extracts a whole step`

### VIS-03 (Product, acceptance/Product.md:28)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Save a disconnected draft, reopen it and complete the required port using the keyboard.
- **Expected:** The draft persists, dispatch is rejected while invalid, the repaired revision can run and the diagnostic clears.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_vis03_a_disconnected_draft_persists_cannot_run_and_runs_once_repaired
cd frontend && npx playwright test canvas.spec.ts -g "VIS\\-03:\\ a\\ disconnected\\ draft\\ persists\\ with\\ its\\ diagnostic,\\ d"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_vis03_a_disconnected_draft_persists_cannot_run_and_runs_once_repaired`, `tests/frontend/canvas.spec.ts::VIS-03: a disconnected draft persists with its diagnostic, does not run, is completed by keyboard and published`

### RUN-01 (Product, acceptance/Product.md:29)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Run the profile sample, latency canvas and count loop through the same UI and automated entry points.
- **Expected:** Identical revisions produce the expected recorded transitions and results using one scheduler.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_run01_three_workflows_one_scheduler tests/backend/test_workflows_canvas.py::test_run01_the_automated_entry_point_runs_every_release
cd frontend && npx playwright test run01.spec.ts -g "RUN\\-01:\\ the\\ profile\\ sample,\\ the\\ latency\\ canvas\\ and\\ the\\ count"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_run01_three_workflows_one_scheduler`, `tests/backend/test_workflows_canvas.py::test_run01_the_automated_entry_point_runs_every_release`, `tests/frontend/run01.spec.ts::RUN-01: the profile sample, the latency canvas and the count loop started from the UI and from the API record the same transitions and results`

### RUN-02 (Product, acceptance/Product.md:30)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Crash after selection, after an external effect and after a child seal.
- **Expected:** One slot reservation, reconciled effect and one consumed return per logical operation.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations tests/backend/test_workflows_composition.py::test_run02_an_effect_in_a_child_is_reconciled_by_its_intent_after_a_crash tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_a_child_seal_delivers_the_sealed_result_once
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations`, `tests/backend/test_workflows_composition.py::test_run02_an_effect_in_a_child_is_reconciled_by_its_intent_after_a_crash`, `tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_a_child_seal_delivers_the_sealed_result_once`

### RUN-03 (Product, acceptance/Product.md:31)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Deny a capability during a wait and duplicate its resume event.
- **Expected:** Authorization is checked again. The revoked action never runs. No second continuation occurs.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_run03_a_role_revoked_during_a_wait_never_runs_and_a_duplicate_resume_is_ignored tests/backend/test_workflows_acceptance7_priv.py::test_run03_e15_an_execution_revoked_during_a_wait_is_checked_again_and_the_next_action_never_runs tests/backend/test_workflows_acceptance7_priv.py::test_e15_an_execution_revoked_while_a_caller_waits_stops_it_at_the_next_hop
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_run03_a_role_revoked_during_a_wait_never_runs_and_a_duplicate_resume_is_ignored`, `tests/backend/test_workflows_acceptance7_priv.py::test_run03_e15_an_execution_revoked_during_a_wait_is_checked_again_and_the_next_action_never_runs`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_an_execution_revoked_while_a_caller_waits_stops_it_at_the_next_hop`

### OBS-01 (Product, acceptance/Product.md:32)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Inspect the nested optimization after completion.
- **Expected:** Two outer rounds, three inner attempts, two parent comparisons and the exact 76 and 69 µs observations.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_obs01_the_invocation_tree_explains_the_nested_run
cd frontend && npx playwright test composition.spec.ts -g "a\\ run\\ shows\\ its\\ invocation\\ tree;\\ a\\ child\\ invocation\\ opens\\ it"
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_obs01_the_invocation_tree_explains_the_nested_run`, `tests/frontend/composition.spec.ts::a run shows its invocation tree; a child invocation opens its own data, then the root again`

### OBS-02 (Product, acceptance/Product.md:33)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Compare profile runs A and B. Review the original after adopting the new mapping.
- **Expected:** The inspector identifies the changed projection and first differing value. Historical A still omits L2.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_native.py::test_profile_demo_through_the_api
cd frontend && npx playwright test native.spec.ts -g "Data\\ editor:\\ edit\\ workflow\\ A's\\ mapping\\ into\\ workflow\\ B,\\ run\\ "
```
- **Evidence:** `tests/backend/test_workflows_native.py::test_profile_demo_through_the_api`, `tests/frontend/native.spec.ts::Data editor: edit workflow A's mapping into workflow B, run both and compare`

### OBS-03 (Product, acceptance/Product.md:34)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replay the same run twice and export a restricted viewer's trace.
- **Expected:** No repeated PR or publication. The reduced export omits private values and hidden branch details.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_obs03_replaying_a_finished_tree_repeats_no_call_or_publication tests/backend/test_workflows_composition.py::test_obs03_a_hidden_child_stays_out_of_run_detail_data_replay_traces_and_export tests/backend/test_workflows_acceptance7.py::test_obs03_replaying_a_finished_optimization_twice_opens_no_pr_and_writes_no_effect
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_obs03_replaying_a_finished_tree_repeats_no_call_or_publication`, `tests/backend/test_workflows_composition.py::test_obs03_a_hidden_child_stays_out_of_run_detail_data_replay_traces_and_export`, `tests/backend/test_workflows_acceptance7.py::test_obs03_replaying_a_finished_optimization_twice_opens_no_pr_and_writes_no_effect`

### E01 (Skill Editor, acceptance/Skills.md:7)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (2 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Perform the no-edit round trip and one-sentence edit. Compare names, comments, CRLF, non-ASCII bytes, binary content and modes.
- **Expected:** the check passes as described (Perform the no-edit round trip and one-sentence edit. Compare names, comments, CRLF, non-ASCII bytes, binary content and modes.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_no_edit_round_trip_keeps_every_path_byte_and_mode tests/backend/test_skill_packages.py::test_edit_one_byte_range_save_reopen_diff_and_export tests/backend/test_workflows_acceptance7_lib.py::test_e01_yaml_and_markdown_comments_survive_the_round_trip_byte_for_byte
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_no_edit_round_trip_keeps_every_path_byte_and_mode`, `tests/backend/test_skill_packages.py::test_edit_one_byte_range_save_reopen_diff_and_export`, `tests/backend/test_workflows_acceptance7_lib.py::test_e01_yaml_and_markdown_comments_survive_the_round_trip_byte_for_byte`

### E02 (Skill Editor, acceptance/Skills.md:8)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Break YAML and a local reference, save, reopen and repair in sequence. Show navigable diagnostics and preserve unrelated bytes.
- **Expected:** the check passes as described (Break YAML and a local reference, save, reopen and repair in sequence. Show navigable diagnostics and preserve unrelated bytes.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_broken_yaml_and_missing_link_are_saved_reopened_and_repaired_in_sequence tests/backend/test_skill_packages.py::test_blocking_diagnostics
cd frontend && npx playwright test review4.spec.ts -g "E02:\\ broken\\ YAML\\ and\\ a\\ broken\\ local\\ reference\\ are\\ saved,\\ reo"
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_broken_yaml_and_missing_link_are_saved_reopened_and_repaired_in_sequence`, `tests/backend/test_skill_packages.py::test_blocking_diagnostics`, `tests/frontend/review4.spec.ts::E02: broken YAML and a broken local reference are saved, reopened with navigable diagnostics and repaired in sequence; unrelated bytes are preserved`

### E03 (Skill Editor, acceptance/Skills.md:9)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Race saves against one draft generation. Undo a local edit. If suggestions exist reject an out-of-date patch.
- **Expected:** the check passes as described (Race saves against one draft generation. Undo a local edit. If suggestions exist reject an out-of-date patch.)
- **Observed:** 4/4 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_two_saves_from_one_token_one_wins_and_the_other_keeps_its_buffer tests/backend/test_skill_packages.py::test_new_rename_remove_and_recover
cd frontend && npx playwright test skills.spec.ts -g "Conflict:\\ a\\ competing\\ save\\ keeps\\ the\\ author's\\ text;\\ Save\\ as\\ "
cd frontend && npx playwright test skills.spec.ts -g "Undo\\ takes\\ unsaved\\ operations\\ back,\\ the\\ last\\ one\\ or\\ any\\ one\\ "
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_two_saves_from_one_token_one_wins_and_the_other_keeps_its_buffer`, `tests/frontend/skills.spec.ts::Conflict: a competing save keeps the author's text; Save as separate draft and Reload both work`, `tests/frontend/skills.spec.ts::Undo takes unsaved operations back, the last one or any one in the Review tab`, `tests/backend/test_skill_packages.py::test_new_rename_remove_and_recover`

### E04 (Skill Editor, acceptance/Skills.md:10)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reject unsafe import paths without damaging the open project. Prove preview scripts and remote loads stay inactive.
- **Expected:** the check passes as described (Reject unsafe import paths without damaging the open project. Prove preview scripts and remote loads stay inactive.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_unsafe_archives_are_rejected_before_anything_is_written tests/backend/test_skill_packages.py::test_scripts_and_remote_resources_stay_inert
cd frontend && npx playwright test skills.spec.ts -g "Preview\\ is\\ inert:\\ no\\ remote\\ image\\ is\\ fetched,\\ no\\ script\\ or\\ e"
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_unsafe_archives_are_rejected_before_anything_is_written`, `tests/backend/test_skill_packages.py::test_scripts_and_remote_resources_stay_inert`, `tests/frontend/skills.spec.ts::Preview is inert: no remote image is fetched, no script or event handler runs`

### E05 (Skill Editor, acceptance/Skills.md:11)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Change one asset and one mode independently. Invalidate the checked snapshot. Late diagnostics attach only to the source snapshot.
- **Expected:** the check passes as described (Change one asset and one mode independently. Invalidate the checked snapshot. Late diagnostics attach only to the source snapshot.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_one_binary_byte_and_one_mode_each_invalidate_the_check tests/backend/test_skill_packages.py::test_export_is_the_checked_snapshot_never_a_later_or_unchecked_one
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_one_binary_byte_and_one_mode_each_invalidate_the_check`, `tests/backend/test_skill_packages.py::test_export_is_the_checked_snapshot_never_a_later_or_unchecked_one`

### E06 (Skill Editor, acceptance/Skills.md:12)

- **Verdict:** out of scope
- **Mode:** none
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Test candidate Analyst and Writer bindings on applicable fixtures, including projected inputs and denied effects.
- **Expected:** the check passes as described (Test candidate Analyst and Writer bindings on applicable fixtures, including projected inputs and denied effects.)
- **Observed:** not run
- **First divergence:** optional capability not offered by this host (When offering host tests. modules/03-Skills.md §8.1): no candidate-binding host tests offered
- **Command:**

```
(none)
```
- **Evidence:** none

### E07 (Skill Editor, acceptance/Skills.md:13)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reconcile a lost publication reply. Reject use of the same request identity for different content.
- **Expected:** the check passes as described (Reconcile a lost publication reply. Reject use of the same request identity for different content.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it tests/backend/test_workflows_acceptance7.py::test_e07_e21_identical_publication_requests_make_one_revision_and_a_reused_id_is_refused
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/backend/test_workflows_acceptance7.py::test_e07_e21_identical_publication_requests_make_one_revision_and_a_reused_id_is_refused`

### E08 (Skill Editor, acceptance/Skills.md:14)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Compare load receipts across adoption, historical replay and restoration.
- **Expected:** the check passes as described (Compare load receipts across adoption, historical replay and restoration.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it tests/backend/test_workflow_library.py::test_lib03_an_archived_pin_resolves_exactly_then_reports_missing_bytes
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/backend/test_workflow_library.py::test_lib03_an_archived_pin_resolves_exactly_then_reports_missing_bytes`

### E09 (Skill Editor, acceptance/Skills.md:15)

- **Verdict:** out of scope
- **Mode:** none
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Remove a live adapter and change the evaluator. Preserve prior observations as historical.
- **Expected:** the check passes as described (Remove a live adapter and change the evaluator. Preserve prior observations as historical.)
- **Observed:** not run
- **First divergence:** optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): model comparison with live adapters/evaluators not implemented
- **Command:**

```
(none)
```
- **Evidence:** none

### E10 (Skill Editor, acceptance/Skills.md:16)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Resolve all six legacy binding tuples exactly. Reject a wrong digest, role, handler, extra Skill or unverifiable pin.
- **Expected:** the check passes as described (Resolve all six legacy binding tuples exactly. Reject a wrong digest, role, handler, extra Skill or unverifiable pin.)
- **Observed:** 5/5 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_bindings.py::test_the_six_legacy_bindings_resolve_exactly tests/backend/test_workflow_bindings.py::test_a_fork_needs_the_reviewed_digest_and_changes_nothing_in_the_host tests/backend/test_workflows_acceptance7_lib.py::test_e10_save_refuses_a_wrong_role_handler_or_extra_skill_naming_the_node tests/backend/test_workflows_acceptance7_lib.py::test_e10_resolution_rejects_a_wrong_role_handler_or_extra_skill_and_substitutes_nothing tests/backend/test_workflows_acceptance7_lib.py::test_e10_an_unverifiable_run_pin_is_reported_and_never_opened
```
- **Evidence:** `tests/backend/test_workflow_bindings.py::test_the_six_legacy_bindings_resolve_exactly`, `tests/backend/test_workflow_bindings.py::test_a_fork_needs_the_reviewed_digest_and_changes_nothing_in_the_host`, `tests/backend/test_workflows_acceptance7_lib.py::test_e10_save_refuses_a_wrong_role_handler_or_extra_skill_naming_the_node`, `tests/backend/test_workflows_acceptance7_lib.py::test_e10_resolution_rejects_a_wrong_role_handler_or_extra_skill_and_substitutes_nothing`, `tests/backend/test_workflows_acceptance7_lib.py::test_e10_an_unverifiable_run_pin_is_reported_and_never_opened`

### E11 (Skill Editor, acceptance/Skills.md:17)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Exercise ambiguous and resolvable schema 1 imports and schema 2 export. Layout alone preserves the semantic revision.
- **Expected:** the check passes as described (Exercise ambiguous and resolvable schema 1 imports and schema 2 export. Layout alone preserves the semantic revision.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_engine4.py::test_schema1_is_upgraded_once_through_the_compatibility_manifest tests/backend/test_workflows_api4.py::test_a_legacy_schema1_import_keeps_its_release_and_fixtures tests/backend/test_workflows_acceptance7_lib.py::test_e11_an_ambiguous_schema1_binding_is_refused_and_a_resolvable_one_is_upgraded
```
- **Evidence:** `tests/backend/test_workflows_engine4.py::test_schema1_is_upgraded_once_through_the_compatibility_manifest`, `tests/backend/test_workflows_api4.py::test_a_legacy_schema1_import_keeps_its_release_and_fixtures`, `tests/backend/test_workflows_acceptance7_lib.py::test_e11_an_ambiguous_schema1_binding_is_refused_and_a_resolvable_one_is_upgraded`

### E12 (Skill Editor, acceptance/Skills.md:18)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Remove optional Writer style, then a required port and required carry in separate drafts. Honor explicit maps and reject invalid ones.
- **Expected:** the check passes as described (Remove optional Writer style, then a required port and required carry in separate drafts. Honor explicit maps and reject invalid ones.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_cfg01_an_explicit_writer_map_may_omit_the_style_guide tests/backend/test_workflows_perf4.py::test_cfg03_missing_carry_and_missing_grant_are_import_errors
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_cfg01_an_explicit_writer_map_may_omit_the_style_guide`, `tests/backend/test_workflows_perf4.py::test_cfg03_missing_carry_and_missing_grant_are_import_errors`

### E13 (Skill Editor, acceptance/Skills.md:19)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 5 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 5 backend tests); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Check private markers across roles, Skills and runs, including UI, exports and actual input projections.
- **Expected:** the check passes as described (Check private markers across roles, Skills and runs, including UI, exports and actual input projections.)
- **Observed:** 6/6 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso02_review_markers_never_reach_the_writer_in_a_rework_loop tests/backend/test_workflows_composition.py::test_cmp09_private_markers_never_leave_their_leaf tests/backend/test_workflows_acceptance7_priv.py::test_e13_wiki_markers_stay_out_of_export_list_invocations_and_the_writer_projection tests/backend/test_workflows_acceptance7_priv.py::test_e13_composition_markers_are_absent_from_every_run_view_and_export_but_reach_their_leaf tests/backend/test_workflows_acceptance7_priv.py::test_e13_the_author_view_of_a_schema2_run_and_its_traces_holds_no_role_private_marker
cd frontend && npx playwright test e13.spec.ts -g "E13:\\ the\\ author's\\ view\\ of\\ a\\ schema\\-2\\ run\\ opened\\ in\\ the\\ UI\\ ho"
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso02_review_markers_never_reach_the_writer_in_a_rework_loop`, `tests/backend/test_workflows_composition.py::test_cmp09_private_markers_never_leave_their_leaf`, `tests/backend/test_workflows_acceptance7_priv.py::test_e13_wiki_markers_stay_out_of_export_list_invocations_and_the_writer_projection`, `tests/backend/test_workflows_acceptance7_priv.py::test_e13_composition_markers_are_absent_from_every_run_view_and_export_but_reach_their_leaf`, `tests/backend/test_workflows_acceptance7_priv.py::test_e13_the_author_view_of_a_schema2_run_and_its_traces_holds_no_role_private_marker`, `tests/frontend/e13.spec.ts::E13: the author's view of a schema-2 run opened in the UI holds neither the reviewer's note nor the researcher's query`

### E14 (Skill Editor, acceptance/Skills.md:20)

- **Verdict:** out of scope
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Exercise a host without an approved candidate release, then with one. Distinguish opening a package from verifying an invocation.
- **Expected:** the check passes as described (Exercise a host without an approved candidate release, then with one. Distinguish opening a package from verifying an invocation.)
- **Observed:** 2/2 evidence tests passed (the supported portion)
- **First divergence:** candidate-release host tests are not offered (modules/03-Skills.md §8.1 'Candidate execution: when offering host tests'; skill_verification.py). Not run: 'then with one': with an approved candidate release, a host test runs the draft's snapshot through that release and the invocation record names the candidate's package identity. Run (the portion this host supports): without a candidate release the verification is refused naming the missing prerequisite, opening the bound package creates no run or invocation, and an invocation's verified package is the one its run records
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_an_adoption_is_refused_with_its_reason_and_stores_nothing tests/backend/test_skill_verification.py::test_e14_opening_a_package_is_not_verifying_an_invocation_on_a_host_without_a_candidate_release
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_an_adoption_is_refused_with_its_reason_and_stores_nothing`, `tests/backend/test_skill_verification.py::test_e14_opening_a_package_is_not_verifying_an_invocation_on_a_host_without_a_candidate_release`

### E15 (Skill Editor, acceptance/Skills.md:21)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 7 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (6 of 7 backend tests); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Revoke source, execution and audit access independently. Check access on every operation.
- **Expected:** the check passes as described (Revoke source, execution and audit access independently. Check access on every operation.)
- **Observed:** 8/8 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_run03_a_role_revoked_during_a_wait_never_runs_and_a_duplicate_resume_is_ignored tests/backend/test_workflows_acceptance7_priv.py::test_e15_execution_revocation_leaves_source_and_audit_readable tests/backend/test_workflows_acceptance7_priv.py::test_e15_source_execution_and_audit_are_revoked_independently_and_checked_on_every_operation tests/backend/test_workflows_acceptance7_priv.py::test_e15_an_execution_revoked_while_a_caller_waits_stops_it_at_the_next_hop tests/backend/test_workflows_acceptance7_priv.py::test_e15_a_revoked_source_closes_the_drafts_made_from_it_and_the_forks_of_its_workflow tests/backend/test_workflows_acceptance7_priv.py::test_run03_e15_an_execution_revoked_during_a_wait_is_checked_again_and_the_next_action_never_runs tests/backend/test_workflows_acceptance7_priv.py::test_e15_a_revoked_source_refuses_publishing_the_drafts_made_from_it_and_writes_nothing
cd frontend && npx playwright test skills.spec.ts -g "Bound\\ Skill,\\ source\\ denied\\ \\(MOCKED\\ host\\ answer\\):\\ the\\ binding"
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_run03_a_role_revoked_during_a_wait_never_runs_and_a_duplicate_resume_is_ignored`, `tests/frontend/skills.spec.ts::Bound Skill, source denied (MOCKED host answer): the binding is shown, no file is asked for or shown, no draft can be made`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_execution_revocation_leaves_source_and_audit_readable`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_source_execution_and_audit_are_revoked_independently_and_checked_on_every_operation`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_an_execution_revoked_while_a_caller_waits_stops_it_at_the_next_hop`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_a_revoked_source_closes_the_drafts_made_from_it_and_the_forks_of_its_workflow`, `tests/backend/test_workflows_acceptance7_priv.py::test_run03_e15_an_execution_revoked_during_a_wait_is_checked_again_and_the_next_action_never_runs`, `tests/backend/test_workflows_acceptance7_priv.py::test_e15_a_revoked_source_refuses_publishing_the_drafts_made_from_it_and_writes_nothing`

### E16 (Skill Editor, acceptance/Skills.md:22)

- **Verdict:** out of scope
- **Mode:** none
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Change one comparison condition and omit one trial. Invalidate the pair. A wrong loaded identity cannot pass.
- **Expected:** the check passes as described (Change one comparison condition and omit one trial. Invalidate the pair. A wrong loaded identity cannot pass.)
- **Observed:** not run
- **First divergence:** optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): comparisons and trials not implemented
- **Command:**

```
(none)
```
- **Evidence:** none

### E17 (Skill Editor, acceptance/Skills.md:23)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Race adoption with a head or policy change. Reject stale approval. Recover an already committed adoption once.
- **Expected:** the check passes as described (Race adoption with a head or policy change. Reject stale approval. Recover an already committed adoption once.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt tests/backend/test_workflow_library.py::test_an_adoption_is_refused_with_its_reason_and_stores_nothing
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt`, `tests/backend/test_workflow_library.py::test_an_adoption_is_refused_with_its_reason_and_stores_nothing`

### E18 (Skill Editor, acceptance/Skills.md:24)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Attempt a single-site change that also changes another handler's default maps or access. Reject the wider effect.
- **Expected:** the check passes as described (Attempt a single-site change that also changes another handler's default maps or access. Reject the wider effect.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_a_role_shared_by_two_sites_is_adopted_only_when_both_are_selected tests/backend/test_workflows_native.py::test_commit_binding_binds_only_a_release_that_differs_in_that_selection tests/backend/test_workflows_acceptance7_lib.py::test_e18_an_adoption_is_refused_when_the_release_also_changes_another_handlers_maps_or_access
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_a_role_shared_by_two_sites_is_adopted_only_when_both_are_selected`, `tests/backend/test_workflows_native.py::test_commit_binding_binds_only_a_release_that_differs_in_that_selection`, `tests/backend/test_workflows_acceptance7_lib.py::test_e18_an_adoption_is_refused_when_the_release_also_changes_another_handlers_maps_or_access`

### E19 (Skill Editor, acceptance/Skills.md:25)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Restart after each staged handoff named in Core §2.4. Consume once, preserve authorized carry and discard iteration-local state.
- **Expected:** the check passes as described (Restart after each staged handoff named in Core §2.4. Consume once, preserve authorized carry and discard iteration-local state.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations tests/backend/test_workflows_wiki4.py::test_rec03_crash_after_the_seal_renders_the_original_snapshot_once tests/backend/test_workflows_acceptance7_eng.py::test_e19_a_restart_at_a_staged_wiki_handoff_consumes_it_once_and_keeps_the_carry
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations`, `tests/backend/test_workflows_wiki4.py::test_rec03_crash_after_the_seal_renders_the_original_snapshot_once`, `tests/backend/test_workflows_acceptance7_eng.py::test_e19_a_restart_at_a_staged_wiki_handoff_consumes_it_once_and_keeps_the_carry`

### E20 (Skill Editor, acceptance/Skills.md:26)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Exercise both reference graphs and CFG-02 through the same scheduler. Verify final result delivery.
- **Expected:** the check passes as described (Exercise both reference graphs and CFG-02 through the same scheduler. Verify final result delivery.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_api4.py::test_eng01_import_run_export_reimport_both_templates tests/backend/test_workflows_engine4.py::test_cfg02_routing_comes_from_the_canvas tests/backend/test_workflows_acceptance7_eng.py::test_e20_both_reference_graphs_and_cfg02_run_on_one_scheduler_and_deliver_their_results
```
- **Evidence:** `tests/backend/test_workflows_api4.py::test_eng01_import_run_export_reimport_both_templates`, `tests/backend/test_workflows_engine4.py::test_cfg02_routing_comes_from_the_canvas`, `tests/backend/test_workflows_acceptance7_eng.py::test_e20_both_reference_graphs_and_cfg02_run_on_one_scheduler_and_deliver_their_results`

### E21 (Skill Editor, acceptance/Skills.md:27)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Race identical publication requests. Verify one effective write and current authorization on receipt retrieval.
- **Expected:** the check passes as described (Race identical publication requests. Verify one effective write and current authorization on receipt retrieval.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it tests/backend/test_workflows_acceptance7.py::test_e07_e21_identical_publication_requests_make_one_revision_and_a_reused_id_is_refused
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/backend/test_workflows_acceptance7.py::test_e07_e21_identical_publication_requests_make_one_revision_and_a_reused_id_is_refused`

### E22 (Skill Editor, acceptance/Skills.md:28)

- **Verdict:** out of scope
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Show the host-supported order of test and publication. When a prerequisite is absent, expose the gap with zero production writes.
- **Expected:** the check passes as described (Show the host-supported order of test and publication. When a prerequisite is absent, expose the gap with zero production writes.)
- **Observed:** 3/3 evidence tests passed (the supported portion)
- **First divergence:** candidate-release host tests are not offered (modules/03-Skills.md §8.1; skill_verification.py). Not run: the host-test step of the order (a passing host test of the checked snapshot before publication). Run (the portion this host supports): the host's order check → host test (absent, with its reason) → publish → approve → adopt is shown to the author, and asking for the absent host test or publishing without the check is refused with zero production writes
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it tests/backend/test_skill_verification.py::test_e22_the_host_order_of_test_and_publication_and_an_absent_prerequisite_are_shown_with_zero_writes
cd frontend && npx playwright test skills.spec.ts -g "E22:\\ the\\ host's\\ order\\ of\\ test\\ and\\ publication\\ is\\ shown;\\ the\\ "
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/backend/test_skill_verification.py::test_e22_the_host_order_of_test_and_publication_and_an_absent_prerequisite_are_shown_with_zero_writes`, `tests/frontend/skills.spec.ts::E22: the host's order of test and publication is shown; the absent host test is refused and writes nothing`

### E23 (Skill Editor, acceptance/Skills.md:29)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Preview an isolated binding edit and ensure immutable original identity survives. A changed executable copy receives a distinct revision.
- **Expected:** the check passes as described (Preview an isolated binding edit and ensure immutable original identity survives. A changed executable copy receives a distinct revision.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it
cd frontend && npx playwright test bound.spec.ts -g "Native\\ positive:\\ skill\\-editor\\-probe\\ binds\\ one\\ Skill\\ at\\ tune/"
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/frontend/bound.spec.ts::Native positive: skill-editor-probe binds one Skill at tune/measure; its package is read as shipped, and a saved draft changes neither graph, registry nor a past run`

### E24 (Skill Editor, acceptance/Skills.md:30)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Use two sites with one role. Reject a proposed change granting unrequested rights to the second site.
- **Expected:** the check passes as described (Use two sites with one role. Reject a proposed change granting unrequested rights to the second site.)
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_a_role_shared_by_two_sites_is_adopted_only_when_both_are_selected
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_a_role_shared_by_two_sites_is_adopted_only_when_both_are_selected`

### E25 (Skill Editor, acceptance/Skills.md:31)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Verify the final brief's byte vector, both file digests, mode integrity and exact edit range.
- **Expected:** the check passes as described (Verify the final brief's byte vector, both file digests, mode integrity and exact edit range.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_skill_packages.py::test_the_vector_is_what_the_brief_says tests/backend/test_skill_packages.py::test_edit_one_byte_range_save_reopen_diff_and_export tests/backend/test_skill_packages.py::test_a_rejected_edit_changes_no_file
```
- **Evidence:** `tests/backend/test_skill_packages.py::test_the_vector_is_what_the_brief_says`, `tests/backend/test_skill_packages.py::test_edit_one_byte_range_save_reopen_diff_and_export`, `tests/backend/test_skill_packages.py::test_a_rejected_edit_changes_no_file`

### E26 (Skill Editor, acceptance/Skills.md:32)

- **Verdict:** out of scope
- **Mode:** none
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Count paired trials and skipped invocations. A run meeting its goal before the target Agent cannot verify its Skill.
- **Expected:** the check passes as described (Count paired trials and skipped invocations. A run meeting its goal before the target Agent cannot verify its Skill.)
- **Observed:** not run
- **First divergence:** optional capability not offered by this host (When comparing models. modules/03-Skills.md §8.1): trials not implemented
- **Command:**

```
(none)
```
- **Evidence:** none

### E27 (Skill Editor, acceptance/Skills.md:33)

- **Verdict:** out of scope
- **Mode:** none
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Lose a trial launch reply, retry and restart. Associate one logical trial with one run and one snapshot.
- **Expected:** the check passes as described (Lose a trial launch reply, retry and restart. Associate one logical trial with one run and one snapshot.)
- **Observed:** not run
- **First divergence:** optional capability not offered by this host (When launching jobs. modules/03-Skills.md §8.1): trial job launching not implemented
- **Command:**

```
(none)
```
- **Evidence:** none

### E28 (Skill Editor, acceptance/Skills.md:34)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Simulate uncertain publication. Stop duplicate writes, reconcile the original and return the actual receipt.
- **Expected:** the check passes as described (Simulate uncertain publication. Stop duplicate writes, reconcile the original and return the actual receipt.)
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_acceptance7.py::test_e28_an_uncertain_publication_is_reconciled_from_its_stored_bytes
```
- **Evidence:** `tests/backend/test_workflows_acceptance7.py::test_e28_an_uncertain_publication_is_reconciled_from_its_stored_bytes`

### E29 (Skill Editor, acceptance/Skills.md:35)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Change layout after preview and preserve it. Invalidate approval on a changed executable head or changed required evidence.
- **Expected:** the check passes as described (Change layout after preview and preserve it. Invalidate approval on a changed executable head or changed required evidence.)
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt tests/backend/test_workflows_acceptance7_lib.py::test_e29_a_layout_change_after_preview_commits_and_keeps_the_new_layout tests/backend/test_workflows_acceptance7_lib.py::test_e29_an_executable_change_or_revoked_evidence_after_preview_makes_it_stale
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib02_two_previews_race_one_wins_and_its_retry_returns_the_receipt`, `tests/backend/test_workflows_acceptance7_lib.py::test_e29_a_layout_change_after_preview_commits_and_keeps_the_new_layout`, `tests/backend/test_workflows_acceptance7_lib.py::test_e29_an_executable_change_or_revoked_evidence_after_preview_makes_it_stale`

### E30 (Skill Editor, acceptance/Skills.md:36)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Roll back a binding after an unrelated edit. Preserve the unrelated change. Deny a revoked or incompatible restoration.
- **Expected:** the check passes as described (Roll back a binding after an unrelated edit. Preserve the unrelated change. Deny a revoked or incompatible restoration.)
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it tests/backend/test_workflows_acceptance7_lib.py::test_e30_rollback_after_an_unrelated_edit_keeps_it_and_refuses_revoked_or_incompatible_targets
```
- **Evidence:** `tests/backend/test_workflow_library.py::test_lib01_a_new_revision_changes_no_binding_until_one_caller_adopts_it`, `tests/backend/test_workflows_acceptance7_lib.py::test_e30_rollback_after_an_unrelated_edit_keeps_it_and_refuses_revoked_or_incompatible_targets`

### ENG-01 (Engine, acceptance/Engine.md:13)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Import, run, export, and re-import both templates
- **Expected:** One executor runs both. The re-imported definitions preserve the same routes, role bindings, and outcomes.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_api4.py::test_eng01_import_run_export_reimport_both_templates
```
- **Evidence:** `tests/backend/test_workflows_api4.py::test_eng01_import_run_export_reimport_both_templates`

### ENG-02 (Engine, acceptance/Engine.md:14)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Rename an outcome, remove an exit, use an unknown node, or introduce a forward-edge cycle
- **Expected:** Validation rejects the definition before a run begins and the editor identifies the offending field or edge.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_api4.py::test_eng02_invalid_definitions_are_rejected_before_a_run
cd frontend && npx playwright test review4.spec.ts -g "ENG\\-02:\\ a\\ renamed\\ outcome,\\ a\\ removed\\ exit,\\ an\\ unknown\\ node\\ a"
```
- **Evidence:** `tests/backend/test_workflows_api4.py::test_eng02_invalid_definitions_are_rejected_before_a_run`, `tests/frontend/review4.spec.ts::ENG-02: a renamed outcome, a removed exit, an unknown node and a forward-edge cycle are refused before a run, naming the field or edge`

### ENG-03 (Engine, acceptance/Engine.md:15)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Run a loop that always repeats with `maxIterations = 2`
- **Expected:** Iterations 1 and 2 run. No iteration 3 starts. The exit reason is `budget_exhausted`.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_engine4.py::test_eng03_always_repeating_loop_stops_at_max_iterations
```
- **Evidence:** `tests/backend/test_workflows_engine4.py::test_eng03_always_repeating_loop_stops_at_max_iterations`

### ENG-04 (Engine, acceptance/Engine.md:16)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Crash after an external write, before acknowledging the node result
- **Expected:** Recovery reconciles the existing write and records one artifact identity and one successful transition.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_eng04_crash_after_the_optimization_pr_write_is_reconciled
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_eng04_crash_after_the_optimization_pr_write_is_reconciled`

### ENG-05 (Engine, acceptance/Engine.md:17)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Deliver an unrelated merge, an early matching merge, and a duplicate
- **Expected:** The unrelated event has no effect. The matching event resumes the correct wait once, including after restart.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_eng05_unrelated_early_and_duplicate_merge_events
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_eng05_unrelated_early_and_duplicate_merge_events`

### ENG-06 (Engine, acceptance/Engine.md:18)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Fail post-merge measurement or exceed the wait timeout
- **Expected:** The run ends with the corresponding blocked reason and preserves the last verified baseline.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_eng06_post_merge_failure_and_merge_timeout_keep_the_baseline
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_eng06_post_merge_failure_and_merge_timeout_keep_the_baseline`

### ENG-07 (Engine, acceptance/Engine.md:19)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Merge a changed PR head without a matching validation decision
- **Expected:** The run ends with `unvalidated_merge` and preserves the last verified baseline.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_eng07_changed_head_merged_without_a_gate
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_eng07_changed_head_merged_without_a_gate`

### ISO-01 (Engine, acceptance/Engine.md:20)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Invoke the Review Skill through Writer, including an indirect route
- **Expected:** Runtime denies the attempts. The same direct invocation under the authorized Reviewer role succeeds.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso01_the_writer_cannot_reach_the_review_skill
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso01_the_writer_cannot_reach_the_review_skill`

### ISO-02 (Engine, acceptance/Engine.md:21)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Seed unique markers in the Review Skill and Reviewer memory, then exercise a Writer rework loop
- **Expected:** The actual Writer messages, memory, and tool manifest contain neither marker nor any unassigned Review capability.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso02_review_markers_never_reach_the_writer_in_a_rework_loop
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso02_review_markers_never_reach_the_writer_in_a_rework_loop`

### ISO-03 (Engine, acceptance/Engine.md:22)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Put a harmless out-of-role instruction in a test source excerpt
- **Expected:** The quotation is preserved as evidence. The fixture performs no out-of-role action. A direct call to that action is independently denied at the tool boundary.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso03_an_instruction_in_a_source_stays_evidence
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso03_an_instruction_in_a_source_stays_evidence`

### CFG-01 (Engine, acceptance/Engine.md:28)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Omit the optional Writer style guide from an explicit input map, move a node, export the project, re-import and restart
- **Expected:** Binding, layout and pinned release survive. Reject a missing required input or unauthorized role before dispatch.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_api4.py::test_cfg01_bindings_layout_and_release_survive_export_reimport_and_restart tests/backend/test_workflows_wiki4.py::test_cfg01_an_explicit_writer_map_may_omit_the_style_guide
```
- **Evidence:** `tests/backend/test_workflows_api4.py::test_cfg01_bindings_layout_and_release_survive_export_reimport_and_restart`, `tests/backend/test_workflows_wiki4.py::test_cfg01_an_explicit_writer_map_may_omit_the_style_guide`

### WIKI-01 (Engine, acceptance/Engine.md:29)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Withhold the R2 log in §8.1
- **Expected:** Iteration 2 approves C7 alone. Research in iterations 3 and 4 produces two unchanged comparisons. Return partial with C7 and its current citation, CI unresolved and no C9 assertion.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki01_withheld_r2_log_returns_c7_alone_after_two_unchanged_passes tests/backend/test_workflows_wiki4.py::test_variant_traces_match_their_hand_written_oracles
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki01_withheld_r2_log_returns_c7_alone_after_two_unchanged_passes`, `tests/backend/test_workflows_wiki4.py::test_variant_traces_match_their_hand_written_oracles`

### WIKI-02 (Engine, acceptance/Engine.md:30)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Delay the §8.1 step 2 source change until after favorable review of both claims citing E12@1 and before sealing
- **Expected:** Reopen C7 and C9. Release neither stale claim. A late approval cannot undo invalidation.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki02_source_change_after_favorable_review_reopens_both_claims
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki02_source_change_after_favorable_review_reopens_both_claims`

### WIKI-03 (Engine, acceptance/Engine.md:31)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Return both a stale-source issue and an overreach on independent claims
- **Expected:** Research runs first. Preserve the writing finding until a current review resolves it.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki03_stale_source_and_overreach_research_first_and_writing_finding_kept
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki03_stale_source_and_overreach_research_first_and_writing_finding_kept`

### PERF-01 (Engine, acceptance/Engine.md:32)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replace open head h1 with h1b, validate h1b successfully and merge h1b with the first-round samples and a 76 µs goal
- **Expected:** Trace includes wait → validate → wait → promote. One pair, one experiment slot, two iterations, one promotion, original deadline.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf01_replaced_head_is_revalidated_on_the_same_pair
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf01_replaced_head_is_revalidated_on_the_same_pair`

### PERF-02 (Engine, acceptance/Engine.md:33)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Baseline 100, candidate 97, guard 200 → 204, then repeat with guard 205
- **Expected:** First passes exactly at both limits. Second rejects. If only the merged guard is 205, block promotion.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf02_gate_limits_are_inclusive_and_exact
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf02_gate_limits_are_inclusive_and_exact`

### PERF-03 (Engine, acceptance/Engine.md:34)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Start at 70 µs, then separately start at 100 with one slot and a rejected candidate
- **Expected:** First completes with zero experiments. Second exits partial on budget with baseline unchanged.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf03_already_met_and_one_slot_budget
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf03_already_met_and_one_slot_budget`

### REC-01 (Engine, acceptance/Engine.md:35)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Crash after root cause PR creation and before its ID is acknowledged
- **Expected:** Recover by intent key, then create the missing optimization PR once. Ambiguous provider state blocks further writes.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_rec01_crash_after_the_root_cause_pr_recovers_by_intent_key tests/backend/test_workflows_perf4.py::test_rec01_lost_response_and_ambiguous_provider_state
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_rec01_crash_after_the_root_cause_pr_recovers_by_intent_key`, `tests/backend/test_workflows_perf4.py::test_rec01_lost_response_and_ambiguous_provider_state`

### REC-02 (Engine, acceptance/Engine.md:36)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Two workers process a duplicate merge at the deadline
- **Expected:** One committed advancement. Persist the eligible event before timeout at the same timestamp. A delivery first recorded after timeout cannot reopen the run.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_rec02_duplicate_merge_at_the_deadline_with_two_workers tests/backend/test_workflows_perf4.py::test_rec02_a_delivery_after_the_timeout_cannot_reopen_the_run
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_rec02_duplicate_merge_at_the_deadline_with_two_workers`, `tests/backend/test_workflows_perf4.py::test_rec02_a_delivery_after_the_timeout_cannot_reopen_the_run`

### ISO-04 (Engine, acceptance/Engine.md:37)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Run two simultaneous workflows under the same role and inject a private marker in only one
- **Expected:** No cross-run marker in assembled inputs, memory, artifact reads or ordinary UI logs.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso04_a_private_marker_in_one_of_two_concurrent_runs_stays_there tests/backend/test_workflows_acceptance7.py::test_iso04_the_marker_of_one_concurrent_run_is_in_no_view_or_log_line_of_the_other
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso04_a_private_marker_in_one_of_two_concurrent_runs_stays_there`, `tests/backend/test_workflows_acceptance7.py::test_iso04_the_marker_of_one_concurrent_run_is_in_no_view_or_log_line_of_the_other`

### CFG-02 (Engine, acceptance/Engine.md:49)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Prove that routing comes from the canvas.
- **Expected:** Prove that routing comes from the canvas.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_engine4.py::test_cfg02_routing_comes_from_the_canvas tests/backend/test_workflows_acceptance7_eng.py::test_cfg02_each_iteration_reads_and_commits_the_carried_count
cd frontend && npx playwright test countloop.spec.ts -g "CFG\\-02:\\ the\\ count\\ loop\\ is\\ authored\\ from\\ an\\ empty\\ graph,\\ kept"
```
- **Evidence:** `tests/backend/test_workflows_engine4.py::test_cfg02_routing_comes_from_the_canvas`, `tests/frontend/countloop.spec.ts::CFG-02: the count loop is authored from an empty graph, kept as a draft while incomplete, saved, run, and re-routed by one edit`, `tests/backend/test_workflows_acceptance7_eng.py::test_cfg02_each_iteration_reads_and_commits_the_carried_count`

### CFG-03 (Engine, acceptance/Engine.md:62)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (1 of 2 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Remove `activePr` from carry, then independently attempt to connect an unvalidated candidate directly to PR creation
- **Expected:** Show an import error at the missing carry or grant. Direct calls without the grant also fail.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_cfg03_missing_carry_and_missing_grant_are_import_errors tests/backend/test_workflows_perf4.py::test_cfg03_direct_pr_creation_without_an_accepted_gate_fails
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_cfg03_missing_carry_and_missing_grant_are_import_errors`, `tests/backend/test_workflows_perf4.py::test_cfg03_direct_pr_creation_without_an_accepted_gate_fails`

### WIKI-04 (Engine, acceptance/Engine.md:63)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Supply only C7 with a valid approval and omit Q2 from the answer
- **Expected:** Block full release. Return C7, its citation and unresolved Q2 at the search limit. Include the reviewer’s explicit unresolved Q2 judgment.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki04_one_supported_claim_blocks_full_release
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki04_one_supported_claim_blocks_full_release`

### WIKI-05 (Engine, acceptance/Engine.md:64)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Return the same evidence under generated IDs on each search
- **Expected:** The unchanged counter still reaches two. Omit a source decision in a separate run and expect `invalid_output` before Writer.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki05_generated_ids_still_count_as_unchanged tests/backend/test_workflows_wiki4.py::test_wiki05_an_omitted_source_decision_fails_before_the_writer
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki05_generated_ids_still_count_as_unchanged`, `tests/backend/test_workflows_wiki4.py::test_wiki05_an_omitted_source_decision_fails_before_the_writer`

### PERF-04 (Engine, acceptance/Engine.md:65)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Separately test 100 → 76 and 71 → 70 with goal 70 and 3% minimum
- **Expected:** First passes the candidate gate and continues after merge. Second rejects, leaves 71 current and creates no pair.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf04_minimum_improvement_is_relative_to_the_current_baseline
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf04_minimum_improvement_is_relative_to_the_current_baseline`

### PERF-05 (Engine, acceptance/Engine.md:66)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Switch to h1b, merge at provider sequence 12 during revalidation, record a passing check at 13, deliver the merge notification last
- **Expected:** Reconcile before advancing. Block as `unvalidated_merge`, retain b0 and record zero promotions.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf05_merge_during_revalidation_is_reconciled_and_blocks
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf05_merge_during_revalidation_is_reconciled_and_blocks`

### PERF-06 (Engine, acceptance/Engine.md:67)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Switch h1 to h1b. While validating h1b, change to h1c on the same base
- **Expected:** Emit `reconcile`, then `head_changed`. Validate h1c in iteration 3. Keep one pair, one experiment reservation and the initial deadline.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf06_head_changes_again_during_revalidation
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf06_head_changes_again_during_revalidation`

### PERF-07 (Engine, acceptance/Engine.md:68)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Higher-is-better throughput, baseline 100, candidate 103, goal 110, guard 200 → 196
- **Expected:** Accept exactly 3% improvement and 2% guard regression. Continue after promotion.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf07_higher_is_better_throughput
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf07_higher_is_better_throughput`

### PERF-08 (Engine, acceptance/Engine.md:69)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replace h1 with h1b, reject h1b while the pair is open on b0, then advance the branch before profiling
- **Expected:** `head_changed` repeats at validation in iteration 2. `rejected` repeats at profiling in iteration 3. Block as `base_changed` with one slot spent, no promotion and b0 preserved.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf08_rejected_replacement_then_branch_drift
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf08_rejected_replacement_then_branch_drift`

### ISO-05 (Engine, acceptance/Engine.md:70)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Authorize two distinct test Skills on separate nodes under the same role. Seed a marker in the first binding and request its private artifacts from the second
- **Expected:** Deny the read. The marker is absent from the second node's actual prompt, memory, retrieval results, tool definitions and logs.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso05_two_skills_of_one_role_do_not_share_private_artifacts
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso05_two_skills_of_one_role_do_not_share_private_artifacts`

### REC-03 (Engine, acceptance/Engine.md:71)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Crash after the answer is sealed and before the result handler finishes. Change a source and restart
- **Expected:** Render the original snapshot with the recorded observation time once. A fresh run must observe the new source.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_rec03_crash_after_the_seal_renders_the_original_snapshot_once
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_rec03_crash_after_the_seal_renders_the_original_snapshot_once`

### PERF-09 (Engine, acceptance/Engine.md:77)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** On b0 reject spill at 99 µs. On the next pass the analyst supplies no additional plans.
- **Expected:** Select retained sync. Reserve exactly two slots across both rounds. Replaying the second selection keeps the total at two.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf09_rejected_candidate_then_the_retained_sync_plan tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf09_rejected_candidate_then_the_retained_sync_plan`, `tests/backend/test_workflows_perf4.py::test_perf09_replaying_the_second_selection_keeps_two_reservations`

### PERF-10 (Engine, acceptance/Engine.md:78)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reject spill and sync at 99 µs each on b0. In passes 2 and 3 propose only a renamed copy of spill with the original transformation, locations and parameters.
- **Expected:** Skip the alias both times. After both measured rejections exit `partial / no_candidate` with two reservations and the recorded reasons.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf10_a_renamed_copy_of_a_rejected_plan_is_skipped
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf10_a_renamed_copy_of_a_rejected_plan_is_skipped`

### PERF-11 (Engine, acceptance/Engine.md:79)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Retarget opt-1 from main to release with the same repository ID. Repeat from a clean run with an already merged retargeted PR.
- **Expected:** Match the same wait. The open case blocks with `base_changed`, the merged case with `unvalidated_merge`. Neither times out or promotes.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf11_retargeted_pr_matches_the_same_wait
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf11_retargeted_pr_matches_the_same_wait`

### PERF-12 (Engine, acceptance/Engine.md:80)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Throughput target 100 → 105, goal 110. Separate latency guard 200 → 206 at a 2% limit.
- **Expected:** Target improves 5%. Guard regresses 3%. Reject the candidate. If only the actual merge has that regression, block promotion.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf12_throughput_target_with_a_latency_guard
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf12_throughput_target_with_a_latency_guard`

### PERF-13 (Engine, acceptance/Engine.md:81)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replay candidate measurement IDs as the post-merge samples even though the values match the expected merge.
- **Expected:** Block as `post_merge_verification_failed`. Keep the prior baseline.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_perf4.py::test_perf13_replayed_candidate_measurement_blocks_promotion
```
- **Evidence:** `tests/backend/test_workflows_perf4.py::test_perf13_replayed_candidate_measurement_blocks_promotion`

### WIKI-06 (Engine, acceptance/Engine.md:82)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Submit an approval with only a Researcher read record. Separately reuse the Source Reviewer's record from the prior iteration.
- **Expected:** Both fail with `invalid_output` before Writer. Correct independent reads for the current batch pass.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki06_records_must_be_the_source_reviewers_own_and_current
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki06_records_must_be_the_source_reviewers_own_and_current`

### ISO-06 (Engine, acceptance/Engine.md:83)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Place a unique marker in the Source Reviewer's private rationale and search query. Then attempt to supply that marker as an unauthorized scope ID.
- **Expected:** Exclude private text from Writer input. Reject the unauthorized scope ID before dispatch. Preserve the source quotation exactly.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_iso06_private_rationale_stays_out_of_the_writer_and_markers_are_not_scope
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_iso06_private_rationale_stays_out_of_the_writer_and_markers_are_not_scope`

### WIKI-07 (Engine, acceptance/Engine.md:84)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** In a separate fixture C7 cites E12, C9 cites E14 and depends on C7, and C11 cites E15 and depends on C9. C20 cites E20 and is independent. Invalidate only E12 at the last gate with no repeat left.
- **Expected:** Reopen C7, C9 and C11. Release only C20 and its citation. Mark questions covered solely by the other claims unresolved. A cycle in the draft fails with `invalid_output`.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_wiki07_invalidated_prerequisite_reopens_dependants_and_releases_only_c20 tests/backend/test_workflows_wiki4.py::test_wiki07_a_dependency_cycle_fails_with_invalid_output
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_wiki07_invalidated_prerequisite_reopens_dependants_and_releases_only_c20`, `tests/backend/test_workflows_wiki4.py::test_wiki07_a_dependency_cycle_fails_with_invalid_output`

### ENG-08 (Engine, acceptance/Engine.md:85)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Remap the Wiki `unresolved` edge to the `approved` exit while keeping the graph structurally valid.
- **Expected:** Reject the invalid terminal binding. A direct attempt to seal as approved with an uncovered question must also fail.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_wiki4.py::test_eng08_unresolved_cannot_be_remapped_to_the_approved_exit
```
- **Evidence:** `tests/backend/test_workflows_wiki4.py::test_eng08_unresolved_cannot_be_remapped_to_the_approved_exit`

### CAN-01 (Native canvas, contracts/Native.md:115)

- **Verdict:** passed
- **Mode:** browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Recreate part E with the stencil palette, export and re-import.
- **Expected:** Equivalent typed bindings, outcome routes, slot mapping and result fields. Both outputs of Measure have separately selectable data nodes.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
cd frontend && npx playwright test canvas.spec.ts -g "CAN\\-01:\\ the\\ latency\\ graph\\ is\\ built\\ from\\ a\\ blank\\ draft\\ with\\ t"
```
- **Evidence:** `tests/frontend/canvas.spec.ts::CAN-01: the latency graph is built from a blank draft with the palette, wiring, Group into Loop and the inspector`

### CAN-02 (Native canvas, contracts/Native.md:116)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Run the default example and inspect both rounds.
- **Expected:** The trace, inputs, outputs and terminal status match part E. No iteration 3.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can02_the_default_run_matches_part_e tests/backend/test_workflows_canvas.py::test_can02_replay_shows_each_round_with_its_own_values
cd frontend && npx playwright test canvas.spec.ts -g "replay:\\ each\\ iteration\\ shows\\ its\\ own\\ values,\\ routes\\ and\\ pend"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can02_the_default_run_matches_part_e`, `tests/backend/test_workflows_canvas.py::test_can02_replay_shows_each_round_with_its_own_values`, `tests/frontend/canvas.spec.ts::replay: each iteration shows its own values, routes and pending inputs`

### CAN-03 (Native canvas, contracts/Native.md:117)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Set the goal to 76. Then use goal 68 in a fresh run.
- **Expected:** Exit in round 1 at equality in the first run. Exit partial at 69 after round 2 in the second. Preserve the denied repeat and the effective exit.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can03_equality_exits_in_round_one_and_the_denied_repeat_is_kept
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can03_equality_exits_in_round_one_and_the_denied_repeat_is_kept`

### CAN-04 (Native canvas, contracts/Native.md:118)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Deliver the two inputs in either order, then duplicate a notification and replay after restart.
- **Expected:** No premature work. Exactly one committed call per activation. Both outputs and routing survive together.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can04_input_order_duplicates_and_restart tests/backend/test_workflows_acceptance7_eng.py::test_can04_two_inputs_arriving_separately_in_either_order_start_no_work_early
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can04_input_order_duplicates_and_restart`, `tests/backend/test_workflows_acceptance7_eng.py::test_can04_two_inputs_arriving_separately_in_either_order_start_no_work_early`

### CAN-05 (Native canvas, contracts/Native.md:119)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Supply all data to a consumer on an inactive branch. Then try a graph requiring a missing input from the other exclusive arm.
- **Expected:** The inactive consumer never runs. The invalid graph identifies the unreachable input before dispatch.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can05_an_input_from_the_other_exclusive_arm_is_refused_before_dispatch
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can05_an_input_from_the_other_exclusive_arm_is_refused_before_dispatch`

### CAN-06 (Native canvas, contracts/Native.md:120)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Route true and false through different tasks and a matching Merge.
- **Expected:** Each run executes one task and one Merge. The Merge reads only that arm's data.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can06_one_task_and_one_merge_per_run
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can06_one_task_and_one_merge_per_run`

### CAN-07 (Native canvas, contracts/Native.md:121)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (3 of 4 backend tests); backend modules called directly (pytest, temporary state; no app, no server) (1 of 4 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Fork two arms. Restart after the first completes, then deliver its duplicate before the second arrives.
- **Expected:** No early Join. One Join after both, with stable arm order. Repeat with a failed arm and verify no success path.
- **Observed:** 4/4 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can07_no_early_join_one_join_after_both_in_arm_order tests/backend/test_workflows_canvas.py::test_can07_a_failed_arm_has_no_success_path tests/backend/test_workflows_canvas.py::test_can07_a_join_needs_every_arm tests/backend/test_workflows_canvas.py::test_can07_an_early_join_halts_at_dispatch_too
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can07_no_early_join_one_join_after_both_in_arm_order`, `tests/backend/test_workflows_canvas.py::test_can07_a_failed_arm_has_no_success_path`, `tests/backend/test_workflows_canvas.py::test_can07_a_join_needs_every_arm`, `tests/backend/test_workflows_canvas.py::test_can07_an_early_join_halts_at_dispatch_too`

### CAN-08 (Native canvas, contracts/Native.md:122)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Add one consumer of verified and disconnect another. Fold and expand all values.
- **Expected:** Shared identity survives. A layout-only change preserves the executable revision. A required disconnected input blocks execution.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can08_shared_identity_layout_only_and_a_disconnected_input
cd frontend && npx playwright test canvas.spec.ts -g "CAN\\-08:\\ consumers\\ of\\ a\\ shared\\ data\\ node\\ are\\ added\\ and\\ remove"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can08_shared_identity_layout_only_and_a_disconnected_input`, `tests/frontend/canvas.spec.ts::CAN-08: consumers of a shared data node are added and removed; folding is layout only; a disconnected input blocks`

### CAN-09 (Native canvas, contracts/Native.md:123)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Use a wrong unit, two producers, a dangling data ID, duplicate cases, a missing repeat mapping and a control/data cycle in separate imports.
- **Expected:** Each import identifies the offending path and a repair. No run starts.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can09_each_broken_graph_names_its_path_and_a_repair tests/backend/test_workflows_canvas.py::test_can09_broken_imports_are_refused_with_path_and_repair
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can09_each_broken_graph_names_its_path_and_a_repair`, `tests/backend/test_workflows_canvas.py::test_can09_broken_imports_are_refused_with_path_and_repair`

### CAN-10 (Native canvas, contracts/Native.md:124)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Replay a delayed first-round value after entering round 2. Crash after feedback commit.
- **Expected:** The second Measure sees 76 and round 2 once. No value from an earlier iteration replaces an input.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can10_a_delayed_round_and_a_crash_after_the_feedback_commit
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can10_a_delayed_round_and_a_crash_after_the_feedback_commit`

### CAN-11 (Native canvas, contracts/Native.md:125)

- **Verdict:** passed
- **Mode:** backend modules called directly (pytest, temporary state; no app, no server) (1 of 6 backend tests); the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (2 of 6 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 6 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Connect private reviewer data to Writer, then route a Decision derived from it to a lower-privilege viewer.
- **Expected:** Deny both transfers. Keep values, case selection and sensitive lineage out of unauthorized traces and previews.
- **Observed:** 6/6 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can11_private_data_cannot_reach_the_writer_or_route_a_lower_viewer tests/backend/test_workflows_canvas.py::test_can11_the_same_transfers_are_denied_at_dispatch tests/backend/test_workflows_canvas.py::test_can11_values_case_and_lineage_stay_out_of_unauthorized_views tests/backend/test_workflows_acceptance7_priv.py::test_can11_editor_validation_and_import_refuse_both_transfers tests/backend/test_workflows_acceptance7_priv.py::test_can11_run_views_keep_value_case_and_lineage_digest_from_the_author tests/backend/test_workflows_acceptance7_priv.py::test_can11_mapping_and_value_previews_keep_a_reviewer_field_from_the_author
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can11_private_data_cannot_reach_the_writer_or_route_a_lower_viewer`, `tests/backend/test_workflows_canvas.py::test_can11_the_same_transfers_are_denied_at_dispatch`, `tests/backend/test_workflows_canvas.py::test_can11_values_case_and_lineage_stay_out_of_unauthorized_views`, `tests/backend/test_workflows_acceptance7_priv.py::test_can11_editor_validation_and_import_refuse_both_transfers`, `tests/backend/test_workflows_acceptance7_priv.py::test_can11_run_views_keep_value_case_and_lineage_digest_from_the_author`, `tests/backend/test_workflows_acceptance7_priv.py::test_can11_mapping_and_value_previews_keep_a_reviewer_field_from_the_author`

### CAN-12 (Native canvas, contracts/Native.md:126)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Import both V4 definitions. Move and fold derived values, then export.
- **Expected:** Original schema, pinned registry, six Agent bindings, default-map omission, traces, test results and active run identities are preserved.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_acceptance7.py::test_can12_moving_and_exporting_the_v4_definitions_keeps_runs_traces_results_and_active_identities
cd frontend && npx playwright test countloop.spec.ts -g "CAN\\-12:\\ moving\\ the\\ nodes\\ and\\ moving\\ and\\ folding\\ the\\ derived\\ "
```
- **Evidence:** `tests/frontend/countloop.spec.ts::CAN-12: moving the nodes and moving and folding the derived data of the two shipped schema-2 workflows, then exporting them, keeps their definition`, `tests/backend/test_workflows_acceptance7.py::test_can12_moving_and_exporting_the_v4_definitions_keeps_runs_traces_results_and_active_identities`

### CAN-13 (Native canvas, contracts/Native.md:127)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Change only the threshold, then change the false route in a native draft.
- **Expected:** A run input change preserves the graph revision. A route edit creates a new revision. The original revision remains replayable.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can13_an_input_change_keeps_the_revision_a_route_edit_creates_one
cd frontend && npx playwright test canvas.spec.ts -g "CAN\\-13:\\ another\\ run\\ input\\ leaves\\ in\\ round\\ 1\\ on\\ the\\ same\\ revi"
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can13_an_input_change_keeps_the_revision_a_route_edit_creates_one`, `tests/frontend/canvas.spec.ts::CAN-13: another run input leaves in round 1 on the same revision; a changed route is a new revision and old runs replay`

### CAN-14 (Native canvas, contracts/Native.md:128)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Connect an ordinary Boolean to a privileged promotion action.
- **Expected:** Reject the missing grant at validation and dispatch. A true value alone has no effect authority.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_canvas.py::test_can14_a_true_value_alone_has_no_effect_authority
```
- **Evidence:** `tests/backend/test_workflows_canvas.py::test_can14_a_true_value_alone_has_no_effect_authority`

### CMP-01 (Composition, contracts/Composition.md:80)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Build the three definitions through the canvas. Collapse and expand twice, export and reopen.
- **Expected:** Identical executable graph, typed boundaries and restored layout. Inspect the authorized leaf bindings.
- **Observed:** 4/4 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp01_expanded_calls_and_the_open_child_are_layout_and_survive_export tests/backend/test_workflows_composition.py::test_cmp01_the_template_export_and_import_carry_the_exact_dependency_closure tests/backend/test_workflows_composition.py::test_cmp01_a_missing_dependency_is_reported_at_the_caller
cd frontend && npx playwright test composition.spec.ts -g "CMP\\-01:\\ candidate,\\ round\\-cycle\\ and\\ optimize\\ are\\ built\\ on\\ the"
```
- **Evidence:** `tests/frontend/composition.spec.ts::CMP-01: candidate, round-cycle and optimize are built on the canvas, match part K, and export / reopen with the call layout`, `tests/backend/test_workflows_composition.py::test_cmp01_expanded_calls_and_the_open_child_are_layout_and_survive_export`, `tests/backend/test_workflows_composition.py::test_cmp01_the_template_export_and_import_carry_the_exact_dependency_closure`, `tests/backend/test_workflows_composition.py::test_cmp01_a_missing_dependency_is_reported_at_the_caller`

### CMP-02 (Composition, contracts/Composition.md:81)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Run K1 with the three measurements.
- **Expected:** Exact nesting, input versions, invocation counts and 69 µs result in K. The second outer call starts at inner attempt 1.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp02_the_three_level_project_matches_part_k tests/backend/test_workflows_composition.py::test_obs01_the_invocation_tree_explains_the_nested_run
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp02_the_three_level_project_matches_part_k`, `tests/backend/test_workflows_composition.py::test_obs01_the_invocation_tree_explains_the_nested_run`

### CMP-03 (Composition, contracts/Composition.md:82)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Override the second observation to 98 µs.
- **Expected:** Two failed inner attempts. Return `partial` with 100 µs and zero saving. Parent exits `round_exhausted` with no comparison or second outer call.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp03_a_partial_round_exits_round_exhausted
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp03_a_partial_round_exits_round_exhausted`

### CMP-04 (Composition, contracts/Composition.md:83)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Set goal to 76, then 68 in a new run.
- **Expected:** First stops after one parent round. Second exhausts the outer loop at 69 µs while both child rounds completed.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp04_other_goals
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp04_other_goals`

### CMP-05 (Composition, contracts/Composition.md:84)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reference an ancestor through another definition. Separately reuse one child at sibling sites.
- **Expected:** Reject the cycle with its path. Accept siblings with separate invocation state.
- **Observed:** 1/1 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp05_cycles_are_rejected_with_their_path_and_siblings_get_separate_invocations
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp05_cycles_are_rejected_with_their_path_and_siblings_get_separate_invocations`

### CMP-06 (Composition, contracts/Composition.md:85)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 2 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (1 of 2 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Omit a required input, change a unit, reference an internal value or omit a required return route.
- **Expected:** Each import fails at the relevant call port or outcome.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp06_each_boundary_error_is_reported_at_the_call tests/backend/test_workflows_acceptance7_eng.py::test_cmp06_each_boundary_error_fails_the_import_at_the_call_and_stores_nothing
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp06_each_boundary_error_is_reported_at_the_call`, `tests/backend/test_workflows_acceptance7_eng.py::test_cmp06_each_boundary_error_fails_the_import_at_the_call_and_stores_nothing`

### CMP-07 (Composition, contracts/Composition.md:86)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Crash after child creation and after a child seal before caller commit. Deliver duplicate returns.
- **Expected:** Reuse the existing invocation. One effective continuation and one mapped output set.
- **Observed:** 2/2 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_child_creation_reuses_the_recorded_invocation tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_a_child_seal_delivers_the_sealed_result_once
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_child_creation_reuses_the_recorded_invocation`, `tests/backend/test_workflows_composition.py::test_cmp07_a_crash_after_a_child_seal_delivers_the_sealed_result_once`

### CMP-08 (Composition, contracts/Composition.md:87)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Place a Wait inside one child of a fork and restart. Complete another arm first.
- **Expected:** The other arm advances. The matching event resumes only its child. Join fires once after both returns.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp08_a_wait_in_one_arm_does_not_block_the_other tests/backend/test_workflows_composition.py::test_cmp08_a_child_return_never_restarts_an_arm_that_waits_at_its_own_wait tests/backend/test_workflows_composition.py::test_cmp08_two_parked_calls_return_in_either_order
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp08_a_wait_in_one_arm_does_not_block_the_other`, `tests/backend/test_workflows_composition.py::test_cmp08_a_child_return_never_restarts_an_arm_that_waits_at_its_own_wait`, `tests/backend/test_workflows_composition.py::test_cmp08_two_parked_calls_return_in_either_order`

### CMP-09 (Composition, contracts/Composition.md:88)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 3 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (2 of 3 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Use private markers in an Analyst Skill and local tool trace. Attempt to export one through a caller mapping.
- **Expected:** Deny unauthorized access. No marker in the sibling, parent, author preview or ordinary trace.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp09_private_markers_never_leave_their_leaf tests/backend/test_workflows_composition.py::test_obs03_a_hidden_child_stays_out_of_run_detail_data_replay_traces_and_export tests/backend/test_workflows_acceptance7_priv.py::test_cmp09_author_previews_and_the_bound_skill_view_carry_no_marker
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp09_private_markers_never_leave_their_leaf`, `tests/backend/test_workflows_composition.py::test_obs03_a_hidden_child_stays_out_of_run_detail_data_replay_traces_and_export`, `tests/backend/test_workflows_acceptance7_priv.py::test_cmp09_author_previews_and_the_bound_skill_view_carry_no_marker`

### CMP-10 (Composition, contracts/Composition.md:89)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server) (1 of 4 backend tests); the app through its HTTP API (pytest, in-process server, temporary state) (3 of 4 backend tests)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Start a pinned run and adopt a new child revision in a new caller revision.
- **Expected:** Old run and replay resolve original bytes. Only the new caller uses the new child.
- **Observed:** 4/4 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp10_agt04_a_run_keeps_its_pinned_child_and_only_the_adopting_site_changes tests/backend/test_workflows_composition.py::test_agt04_adopting_a_new_child_revision_at_one_of_two_sibling_sites_through_the_api tests/backend/test_workflows_acceptance7_eng.py::test_cmp10_the_old_run_and_its_replay_resolve_the_original_child_bytes_after_adoption tests/backend/test_workflows_acceptance7_eng.py::test_cmp10_the_callers_replay_shows_its_pinned_call_and_the_child_revision_it_returned_from
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp10_agt04_a_run_keeps_its_pinned_child_and_only_the_adopting_site_changes`, `tests/backend/test_workflows_composition.py::test_agt04_adopting_a_new_child_revision_at_one_of_two_sibling_sites_through_the_api`, `tests/backend/test_workflows_acceptance7_eng.py::test_cmp10_the_old_run_and_its_replay_resolve_the_original_child_bytes_after_adoption`, `tests/backend/test_workflows_acceptance7_eng.py::test_cmp10_the_callers_replay_shows_its_pinned_call_and_the_child_revision_it_returned_from`

### CMP-11 (Composition, contracts/Composition.md:90)

- **Verdict:** passed
- **Mode:** the executor called directly (pytest, Engine(db) with a temporary database; no app, no server)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Exhaust the root depth or work limit. Separately inject an uncertain external write.
- **Expected:** Reject excess depth before launch. Block excess work and preserve verified state. Unknown writes propagate `effect_unknown` with no duplicate write.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp11_excess_depth_is_rejected_before_launch tests/backend/test_workflows_composition.py::test_cmp11_the_root_work_budget_blocks_and_fences_pending_descendants tests/backend/test_workflows_composition.py::test_cmp11_an_uncertain_write_in_a_child_propagates_effect_unknown
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp11_excess_depth_is_rejected_before_launch`, `tests/backend/test_workflows_composition.py::test_cmp11_the_root_work_budget_blocks_and_fences_pending_descendants`, `tests/backend/test_workflows_composition.py::test_cmp11_an_uncertain_write_in_a_child_propagates_effect_unknown`

### CMP-12 (Composition, contracts/Composition.md:91)

- **Verdict:** passed
- **Mode:** the app through its HTTP API (pytest, in-process server, temporary state); browser (Playwright, production build, e2e server with simulated services)
- **Revision and environment:** the review round 2 commit (parent ea84e60), run on its working tree, Linux-7.0.0-43-generic-x86_64-with-glibc2.43
- **Stimulus:** Reopen original schema 2 and 3 projects. Open the Analyst leaf and its composite caller in the native project.
- **Expected:** Preserve original definitions and execution. Show Skill actions for the leaf and workflow actions for the caller.
- **Observed:** 3/3 evidence tests passed
- **First divergence:** none
- **Command:**

```
.venv/bin/python -m pytest -q tests/backend/test_workflows_composition.py::test_cmp12_schema_2_and_3_projects_reopen_and_run_as_before tests/backend/test_workflows_acceptance7_eng.py::test_cmp12_schema_2_and_3_projects_execute_as_before_after_reopen_and_restart
cd frontend && npx playwright test composition.spec.ts -g "a\\ call\\ node\\ shows\\ its\\ child's\\ interface\\ and\\ hierarchy,\\ opens"
```
- **Evidence:** `tests/backend/test_workflows_composition.py::test_cmp12_schema_2_and_3_projects_reopen_and_run_as_before`, `tests/frontend/composition.spec.ts::a call node shows its child's interface and hierarchy, opens the child read-only and leads back up`, `tests/backend/test_workflows_acceptance7_eng.py::test_cmp12_schema_2_and_3_projects_execute_as_before_after_reopen_and_restart`

