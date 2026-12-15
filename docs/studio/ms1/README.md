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

U01 is submitted as a runnable candidate. **It is not complete.** The handoff's candidate-only check exits
non-zero (`receipts/checker-output.txt`), because not every technical row is `pass`.
U02 and U03 are not started: they need two independent people and the owner's decision.

<!-- STATUS-TABLE -->

The unimplemented parts are listed in `receipts/known-gaps.md`. The main ones:

- the performance pack (P01–P03)
- natural-language intake (N01 panel, N02–N05, RT-01..RT-20)
- the seven-Round diagnostic fixture
- component conversion and adoption
- several debugger panes

## Frozen candidate

<!-- FROZEN -->

`buildSha256` is the SHA-256 of the exact bytes of `receipts/build-manifest.json`.
That manifest lists every tracked backend, frontend-source, lock, script, harness and fixture file, plus the UI
build, each with its path, size and SHA-256. `catalogSha256` is the same for
`receipts/catalog-manifest.json`, which lists the packs, implementations,
providers, tools and grant ceilings. Documentation is not part of the build, so this evidence was committed after
the candidate commit without changing either digest. To recompute them, check out the candidate commit, build
the UI (`scripts/install.sh` or `scripts/setup.sh`) and run `scripts/studio-candidate.sh manifest`.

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
separate the trials; the author chooses which capabilities to use. The manifest of the installed checkout must
match the frozen digests above: the UI build is reproducible, so `frontend/dist` from `scripts/install.sh` gives
the same buildSha256.

Open the service URL, sign in with the access token (`scripts/setup.sh --show-token`) and choose **Agent Studio**
in the activity bar.

For each author trial:

1. The operator runs `scripts/studio-candidate.sh reset STORE` for a fresh store, then
   `scripts/studio-candidate.sh status` to capture the blank state. The project list must be empty.
2. The author selects the store in the Agent Studio store picker and creates a project.
3. For the Wiki trial only, the operator loads the initial sources into that project. The source collection is an
   operator action, not authoring:

   ```bash
   .venv/bin/python -m backend.app.studio --server auto --store author-wiki projects
   .venv/bin/python -m backend.app.studio --server auto --store author-wiki sources --project <id> --add tests/fixtures/studio/wiki-sources-initial.json
   ```

4. At the first final-review stop of the correction scenario, the observer appends
   `tests/fixtures/studio/wiki-sources-correction.json` the same way.

The `diagnostic` store is for the integrator's technical runs only. Never use it for an author trial.

**Sandbox for tests.** `STUDIO_CANDIDATE=DIR` (port `STUDIO_PORT`, default 8790) runs the same commands against a
separate config, UI build, state directory and port, plus `build` and `start`. The integrator's evidence runs use
it; it is not the documented candidate.

## Regenerating the evidence

On a clean tree at the candidate commit, with the candidate built and an unpacked copy of the handoff:

```bash
docs/studio/ms1/tools/run_evidence.sh /path/to/Agent_Studio_V15_4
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
