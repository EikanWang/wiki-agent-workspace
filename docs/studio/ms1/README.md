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
the candidate commit without changing either digest. To recompute them, check out the candidate commit and run
`scripts/studio-candidate.sh build`.

## Launch, reset and trial

Run these from the repository root. Python 3.12+ `.venv` and `frontend/node_modules` must be installed. The
candidate never uses the live `frontend/dist`, the WAW state directory or port 8765.

```bash
scripts/studio-candidate.sh build          # UI into /tmp/opencode/agent-studio-ms1/dist, config.toml, manifests
scripts/studio-candidate.sh stores         # author-wiki (core + wiki), author-perf (core), diagnostic (core + wiki)
scripts/studio-candidate.sh start          # http://127.0.0.1:8790 (foreground; Ctrl-C stops it)
scripts/studio-candidate.sh reset author-wiki   # delete and re-create one store with fresh ids
```

`STUDIO_CANDIDATE=DIR` and `STUDIO_PORT=PORT` move the candidate. The access token is in `DIR/config.toml`
(`[auth] access_token`); open the URL, sign in with it and choose **Agent Studio** in the activity bar.

For each author trial:

1. The operator runs `scripts/studio-candidate.sh reset STORE` for a fresh store, then captures the blank state.
   The project list must be empty.
2. The author selects the store in the Agent Studio store picker and creates a project.
3. For the Wiki trial only, the operator loads the initial sources into that project. The source collection is an
   operator action, not authoring:

   ```bash
   export WAW_CONFIG=/tmp/opencode/agent-studio-ms1/config.toml WAW_STATE_DIR=/tmp/opencode/agent-studio-ms1/state
   .venv/bin/python -m backend.app.studio --store author-wiki projects
   .venv/bin/python -m backend.app.studio --store author-wiki sources --project <id> --add tests/fixtures/studio/wiki-sources-initial.json
   ```

4. At the first final-review stop of the correction scenario, the observer appends
   `tests/fixtures/studio/wiki-sources-correction.json` the same way.

The `diagnostic` store is for the integrator's technical runs only. Never use it for an author trial.

## Regenerating the evidence

On a clean tree at the candidate commit, with the candidate built and an unpacked copy of the handoff:

```bash
docs/studio/ms1/tools/run_evidence.sh /path/to/Agent_Studio_V15_4
```

This command:

- copies the manifests
- reproduces M0 in a disposable directory ([tools/m0_reproduce.sh](tools/m0_reproduce.sh))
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
- **Effects.** The candidate binds to 127.0.0.1 and has no network, model or external write. The only write
  capability is an isolated sink table.
