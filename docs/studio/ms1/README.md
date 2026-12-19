# Agent Studio MS1: U01 candidate

The MS1 submission of Agent Studio V15.4 inside Wiki Agent Workspace. This directory holds the evidence for one
frozen candidate:

- the five MS1 registers: `TraceEvidence.csv`, `Evidence.csv`,
  `Acceptance.csv`, `NL_Acceptance.csv` and `Decision.md`
- the receipts they cite, in `receipts/`
- the two author briefs: [brief-wiki.md](brief-wiki.md) and [brief-performance.md](brief-performance.md)
- the reuse map: [REUSE.md](REUSE.md)
- the tools that regenerate the evidence, in [tools/](tools/)

The operator guide for the feature is [../../AGENT_STUDIO.md](../../AGENT_STUDIO.md).

## Status

**MS1 accepted by the owner on 2026-12-16.** The owner confirmed completion of U02 and U03. See
[Decision.md](Decision.md) for the confirmation and evidence available here. MS2 has not been authorized.

## Frozen U01 evidence (before the human trials)

All 228 technical trace rows passed for attempt 3. The candidate-only check exited 0 (`receipts/checker-output.txt`).
The CSVs and tables below preserve the four human rows as `unverified` at submission time.

| Trace rows (228 technical + 4 human) | pass | fail | blocked | unverified |
|---|---|---|---|---|
| Technical (`TraceEvidence.csv`) | 228 | 0 | 0 | 0 |
| Human (NATIVE/AUTHOR, NATIVE/REVIEW, NL/HU-01, NL/HU-02) | 0 | 0 | 0 | 4 (blank, as required at U01) |

| Task | Status | Trace rows (pass / fail / blocked / unverified) |
|---|---|---|
| F01 | pass | 1 / 0 / 0 / 0 |
| F02 | pass | 1 / 0 / 0 / 0 |
| A01 | pass | 1 / 0 / 0 / 0 |
| A02 | pass | 12 / 0 / 0 / 0 |
| A03 | pass | 1 / 0 / 0 / 0 |
| K01 | pass | 9 / 0 / 0 / 0 |
| K02 | pass | 7 / 0 / 0 / 0 |
| T01 | pass | 8 / 0 / 0 / 0 |
| A04 | pass | 4 / 0 / 0 / 0 |
| N01 | pass | 5 / 0 / 0 / 0 |
| C01 | pass | 7 / 0 / 0 / 0 |
| C02 | pass | 16 / 0 / 0 / 0 |
| C03 | pass | 18 / 0 / 0 / 0 |
| N02 | pass | 4 / 0 / 0 / 0 |
| C04 | pass | 18 / 0 / 0 / 0 |
| N03 | pass | 5 / 0 / 0 / 0 |
| D01 | pass | 6 / 0 / 0 / 0 |
| D02 | pass | 25 / 0 / 0 / 0 |
| D03 | pass | 16 / 0 / 0 / 0 |
| H01 | pass | 26 / 0 / 0 / 0 |
| N04 | pass | 6 / 0 / 0 / 0 |
| B01 | pass | 1 / 0 / 0 / 0 |
| W01 | pass | 1 / 0 / 0 / 0 |
| W02 | pass | 2 / 0 / 0 / 0 |
| W03 | pass | 8 / 0 / 0 / 0 |
| P01 | pass | 1 / 0 / 0 / 0 |
| P02 | pass | 1 / 0 / 0 / 0 |
| P03 | pass | 12 / 0 / 0 / 0 |
| N05 | pass | 5 / 0 / 0 / 0 |
| U01 | pass | 1 / 0 / 0 / 0 |
| U02 | unverified | human trial, owner-deferred (2 rows) |
| U03 | unverified | human trial, owner-deferred (2 rows) |

| Acceptance group | Status |
|---|---|
| MS1-A01 (F01 F02) | pass |
| MS1-A02 (A01 A02 A03 A04 N01) | pass |
| MS1-A11 (K01 A02 A03 C01 C02) | pass |
| MS1-A12 (K02 D03 A04) | pass |
| MS1-A13 (T01 A04) | pass |
| MS1-A03 (C01 C02 C03 C04) | pass |
| MS1-A04 (N02 N03 N04) | pass |
| MS1-A05 (D01 D02 D03) | pass |
| MS1-A14 (H01 D03 T01) | pass |
| MS1-A06 (B01 W01 W02 W03) | pass |
| MS1-A07 (B01 P01 P02 P03) | pass |
| MS1-A08 (N05 U01) | pass |
| MS1-A09 (U02) | unverified |
| MS1-A10 (U03) | unverified |

`receipts/known-gaps.md` cites no trace row. It records the residual observations from review round 2: the human
gates, the shared engine's synchronous store work on the event loop, when the store's full integrity scan runs,
the store-wide lookup of artifact references in run inputs, and the limits of the part B changes (stores created
before this build, Model connections and time limits, the Policy budget and rules, browser-local navigation).

## Frozen candidate

| Record | Value |
|---|---|
| Candidate commit (`sourceRevision`, clean tree) | `73e0b0d185577b71171b4a1b8ba0e35223dbfbef` |
| buildSha256 | `3b764da4b537cae3c12a82fe60c6c74a31e153728d129fbef28799ad102d7478` |
| catalogSha256 | `879bf167650524b8712037a7f0d35f800dd4f0ac6f39c91a298a55282235ab5f` |
| Stores (fresh ids, schema 7) | `author-wiki`, `author-perf` and `diagnostic`, each with `core` and every capability pack (`intake`, `perf`, `perftask`, `profile`, `wiki`, `wikitask`) and no projects in the author stores |
| Candidate directory and port | `/tmp/opencode/agent-studio-ms1`, `127.0.0.1:8790` |

The build was rebuilt into a second directory from the same commit and gave the same buildSha256 and
catalogSha256.

`buildSha256` is the SHA-256 of the exact bytes of `receipts/build-manifest.json`.
That manifest lists every tracked backend, frontend-source, lock, script, harness and fixture file, plus the UI
build, each with its path, size and SHA-256. `catalogSha256` is the same for
`receipts/catalog-manifest.json`, which lists the packs, implementations,
providers, tools and grant ceilings. Documentation is not part of the build: this evidence was committed after
the candidate commit and changes no listed file. The build manifest also records the commit it was made at
(`sourceRevision`), so the frozen buildSha256 is reproduced at the candidate commit. To recompute both digests,
check out the candidate commit, build the UI (`scripts/install.sh` or `scripts/setup.sh`) and run
`scripts/studio-candidate.sh manifest`. At a later commit that changes only documentation, the manifest differs
from `receipts/build-manifest.json` in `sourceRevision` alone (compare the two with `diff`), and
`git diff --stat <candidate commit> HEAD` lists only files under `docs/`. catalogSha256 is unchanged.

## Launch, reset and trial

The candidate is the installed WAW service. The owner deploys it with `scripts/install.sh` and
`scripts/service.sh` (see [../../AGENT_DEPLOYMENT.md](../../AGENT_DEPLOYMENT.md)); the install builds the UI into
`frontend/dist` and listens on port 8765 by default; `status` prints its bind address.
Run these from the repository root of the installed checkout:

```bash
scripts/service.sh status                        # the service is running
scripts/studio-candidate.sh stores               # create author-wiki, author-perf and diagnostic if missing
scripts/studio-candidate.sh status               # the server, and each store's schema, packs and projects
scripts/studio-candidate.sh reset author-wiki    # delete and re-create one store with fresh ids
scripts/studio-candidate.sh manifest             # buildSha256 / catalogSha256 of this checkout and its UI build
```

The script uses the service's own configuration (`WAW_CONFIG`, or `~/.config/wiki-agent-workspace/config.toml`).
It writes only under `<state_dir>/agent-studio/`: the stores
(`~/.local/share/wiki-agent-workspace/agent-studio/<store>.sqlite3` by default) and the manifests (`manifests/`).
No other WAW data is read or changed. While the service runs, every store change goes through its routes
(`python -m backend.app.studio --server auto …`), so the server never keeps a deleted store open.

All three stores get the same catalog: `core` plus every capability pack of the build. The store names only
separate the trials; the author chooses which capabilities to use. The installed checkout must be the build frozen above: the UI build is
reproducible, so `frontend/dist` from `scripts/install.sh` gives the same file list, and its manifest matches
`receipts/build-manifest.json` in every file (at the candidate commit, the same buildSha256; at a later docs-only
commit, everything but `sourceRevision`).

Open the service URL, sign in with the access token (`scripts/setup.sh --show-token`) and choose **Agent Studio**
in the activity bar.

For each author trial:

1. The operator runs `scripts/studio-candidate.sh reset STORE` for a fresh store, then
   `scripts/studio-candidate.sh status` to capture the blank state. The project list must be empty.
2. The author selects the store in the Agent Studio workspace picker (shown with more than one workspace) and creates a project.
3. For the Wiki trial only, the operator loads the initial sources into that project. The source collection is an
   operator action, not authoring:

   ```bash
   .venv/bin/python -m backend.app.studio --server auto --store author-wiki projects
   .venv/bin/python -m backend.app.studio --server auto --store author-wiki sources --project <id> --add tests/fixtures/studio/wiki-sources-initial.json
   ```

4. At the first final-review stop of the correction scenario, the observer appends
   `tests/fixtures/studio/wiki-sources-correction.json` the same way.
5. For the performance trial, the operator records the synthetic observations of
   `tests/fixtures/studio/perf-observations.json` and, after each approved promotion, delivers the merge
   notification. Both are admin API calls (`receipts/known-gaps.md`, Human gates).

The `diagnostic` store is for the integrator's technical runs only. Never use it for an author trial.

**Sandbox for tests.** `STUDIO_CANDIDATE=DIR` (port `STUDIO_PORT`, default 8790) runs the same commands against a
separate config, UI build, state directory and port, plus `build` and `start`. The integrator's evidence runs use
it; it is not the documented candidate.

## Regenerating the evidence

On a clean tree at the candidate commit, with the candidate built, use the tracked handoff at
`requirements/20261215/Agent_Studio_V15_4` or pass another handoff directory as the first argument:

```bash
docs/studio/ms1/tools/run_evidence.sh
```

This command:

- copies the manifests
- reproduces M0 in a disposable directory ([tools/m0_reproduce.sh](tools/m0_reproduce.sh))
- records the first run ([tools/first_run.py](tools/first_run.py)). It starts the sandbox candidate if it is not
  running (and stops it again afterwards). Then, over HTTP and in the `diagnostic` store only, it creates two fresh
  blank projects, draws, freezes and runs the evidence review (with a reviewer sign-off of each draft) and the
  performance optimizer on the synthetic fixtures, and answers every Wait as the reviewer. It writes
  `receipts/first-run.txt`: one section per check, each with the expected and the observed oracle, ending
  `[exit 0]` or `[exit 1]`. The author stores stay without projects
- runs the Studio backend tests with JUnit output and the Studio browser tests against the candidate's UI build
- runs [tools/assemble.py](tools/assemble.py)

The assembler applies the hand-written plan in [tools/trace_map.py](tools/trace_map.py) and writes
TraceEvidence.csv, the other registers and `receipts/index.json`. It then runs
`checks/review_evidence.py MS1 --candidate-only` and records the output.

A row is written as `pass` only when it is planned as pass and every cited test passed on this run. If a cited
test fails, the row is downgraded to `fail` and the failure is named. As a separate structural check,
`receipts/structure-check.txt` runs the checker's index and artifact checks on all
228 rows.

## Stack deviation (owner decision)

The handoff's reference stack is a standard-library Python server with a static page. On the owner's decision,
this candidate runs inside WAW instead: FastAPI and uvicorn for the backend, React and Vite for the UI. The
affected rows are in `Decision.md`.

This does not weaken isolation or integrity:

- **Stores.** Each store is its own SQLite file with its own ledger (migrations 001–007, STRICT tables,
  immutable-revision triggers). It is opened only by the Studio layer and never shares WAW's database.
- **Access.** Every Studio route sits behind WAW's sign-in (`require_auth`, and `require_auth_mutating` with CSRF
  and Origin checks). Principal tokens are checked per store.
- **Effects.** The candidate has no network, model or external write. The only write capability is an isolated
  sink table.
- **Bind address (informational).** The installed service listens on `0.0.0.0:8765`, as the owner intends and has
  approved; the sandbox candidate used for the evidence binds `127.0.0.1`.
