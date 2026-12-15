# Agent Studio

Agent Studio is a local visual designer, runtime and debugger for typed agent workflows, built into Wiki Agent
Workspace as its own activity ("Agent Studio" in the activity bar). It implements milestone MS1 of the Agent Studio
V15.4 handoff on WAW's own workflow engine (`backend/app/workflows`, the native schema-4 runtime) and canvas
(`NativeCanvas`). How each part reuses WAW is in [studio/ms1/REUSE.md](studio/ms1/REUSE.md); the MS1 evidence is in
[studio/ms1/](studio/ms1/).

Everything is local: no network, model, GPU or external write. Agents run on deterministic local provider
implementations; source collections and run records live in the store file.

## Stores

A store is one SQLite file, `<state_dir>/agent-studio/<store>.sqlite3` (tables: [SCHEMA.md](SCHEMA.md#agent-studio-stores)).
Stores are independent: separate projects, catalogs, principals, runs and evidence. The UI's store picker lists
every store; the default store is `[studio] store` / `WAW_STUDIO_STORE` ([CONFIGURATION.md](CONFIGURATION.md)).
Names match `[a-z0-9][a-z0-9_-]{0,47}`.

A store is created only on request (the UI's **Initialize** button or `init`), and **Reset…** deletes and
re-creates it (it refuses a file that is not a Studio store). Reset is the only delete.

Each store has two built-in principals: `local-owner` (every capability; the signed-in WAW user) and
`local-reviewer` (read, approve, answer). Their tokens are in `<store>.sqlite3.principals.json` (mode 0600); send
one as `X-Studio-Token` (the UI's **token** field) to act as that principal. A wrong token is refused (401).

## Capability packs and source collections

A store's catalog is the set of installed capability packs (`backend/app/studio/catalog/<pack>.json` with their
implementations in `backend/app/studio/impls/<pack>.py`). `init` installs `core`. Further packs are an operator
action:

| Pack | Provides |
|---|---|
| `core` | Integer/Text/Boolean records, arithmetic tasks, Ends, Approval and Clarification Waits, an isolated local write, the expression test provider `provider.expr@1`. |
| `wiki` | Wiki evidence review types, the read-only source tools `wiki.read@1` / `wiki.search@1` (every call audited), the trusted gate tasks Open / Assess / Project / Collect / Decide, the End "Render sealed evidence" and the test provider `provider.wiki-double@1` (its role comes from the pinned Skill's front matter: `role`, `match`, `claims`). |

| `perf` | Performance optimizer capabilities (P01–P03) over the project's observations: Profile, Measure (exact Fraction gate), Rank, Propose / Implement leaves with the test provider `provider.perf-double@1`, Guard, Inspect, the Review Wait (a `studio.reply` from another principal), the Observe Wait (`pull_request.state_changed`, reconciled against the newest `pull_request` observation), Promote (one `merge_receipt` per delivery) and Finish; the timeout End `perf.stop@1`; for nested Round fixtures a sample read `perf.sample@1`, a minimum-gain check `perf.gain@1` and the End `perf.gain-end@1`. Nothing reaches a real repository, device or PR. |

A pack holds no graph: authors draw every workflow by hand from an empty project.

A project's **observations** are what the outside world reports to a pack (`measurement`, `profile`, `branch`,
`pull_request`, `fault`, `sample` rows `{id, kind, body}`). An admin appends them with
`POST /api/v1/studio/stores/{store}/projects/{project}/observations` (`GET` lists them); a row is immutable and the
newest row of a kind is the current state. Runs never write them.

A project can have a read-only **source collection** (versioned documents the source tools read). The operator
appends revisions; runs never write it. A new revision of a path becomes its current revision; a `(path, revision)`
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

In a project, **Create** a component of one of eight kinds: workflow, agent, skill, type, model, tool, policy,
role. Each opens a draft; **Validate** shows typed diagnostics at their location, **Save draft** keeps it (a stale
generation is refused), **Freeze revision** makes an immutable numbered revision, **Dependents** lists who pins a
revision and **Archive** hides a definition from pickers without breaking pins.

- **Workflow**: the Workflows canvas (palette of the project's catalog, inspector, undo/redo, keyboard wiring). Data
  nodes with `input` are run inputs; the End's outputs are the run's result.
- **Agent**: interface (typed inputs, outputs, outcomes), instructions, and pins of a model, a Skill, tools and a
  policy. A tool call the policy's `allow` does not grant fails the run with `access_denied` (recorded).
- **Skill**: a package (`SKILL.md` with front matter plus files) edited as files of the draft.
- **Model**: a provider descriptor and its typed settings. **Tool**: a tool capability and a scope. **Policy**:
  allowed scopes and a budget.

## Running and debugging

**Launch** a frozen workflow revision with JSON values for its run inputs, in `normal` or `debug` mode, optionally
with an activation budget. A debug run takes rules:
`[{"id": "b1", "kind": "break", "site": "Loop/Review", "round": 1}]` (or `"kind": "assert"` with an `expr`). A held
run shows **step / continue / stop**; Waits show **Approve / Refuse** or an answer field. The run view lists events,
values per Round, usage per attempt, and the recorded Round boundaries; a boundary can be forked with overrides
(preview first; the preview lists replayed and skipped effects).

A **fork preview** (`POST runs/{id}/fork/preview`) names `round` and `side` (`before` restarts at that Round's entry;
`after` needs the committed repeat into the next Round, so a terminal Round only offers its own start) or `select`
(`{run}` of a nested invocation: the preview offers the enclosing outer Round and how much work it repeats, and
returns no token). Overrides are typed and bounded: `overrides` (Loop slot values at the boundary), `inputs` (run
inputs from the boundary forward; earlier decisions keep their values) and `observations` (simulated rows only the
branch reads, labelled `simulated`). Anything else (a budget, a Skill) is refused before anything is written, and so
is a boundary whose recorded versions are missing or corrupted (`missing_snapshot`). Confirming (`POST runs/{id}/fork`
with the token and a request id) creates one branch per request id, also when retried after the token expired; a
consumed token conflicts. `GET runs/{id}/fork/lineage` shows a branch's parent, boundary, overrides, the imported
versions with their origin and the inherited prefix apart from its own work; `GET runs/{id}/fork/diff` aligns a
branch with the run it was forked from by Round (inherited Rounds resolved from their owner) and names the missing
steps, the first changed operand and each side's requested and effective exit.

A Wait descriptor may name `deadlineBy`, a Number input carrying an absolute deadline: a Wait reached again (another
Round, another operation) then keeps that original deadline instead of starting a new one.

## Command line

```text
python -m backend.app.studio [--store NAME | --db FILE] COMMAND
  doctor | migrate | seed | init | status | path | reset        store administration (M0)
  enqueue --key K --value N | read ID | serve-probe [--port P]  the M0 diagnostic probe
  stores                                                        every store and its status
  packs | install-pack PACK...                                  capability packs
  projects | sources --project ID [--add FILE]                  projects and source collections
  manifest --out DIR [--dist DIR]                               frozen build and catalog manifests
```

`manifest` writes `build-manifest.json` (every source, migration, lock, harness and fixture file and, with `--dist`,
the UI build: path, size, SHA-256) and `catalog-manifest.json` (packs, implementations, providers, tools, grant
ceilings), and prints `buildSha256` / `catalogSha256`: the SHA-256 of each manifest's exact bytes.

## MS1 candidate

`scripts/studio-candidate.sh` builds the UI into a candidate directory (never the live `frontend/dist`), creates
the stores for the trial, writes the manifests and starts the server on `127.0.0.1` with a separate state
directory. See [studio/ms1/README.md](studio/ms1/README.md) for the exact launch, reset and trial steps.
