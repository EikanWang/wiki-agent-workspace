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

A pack holds no graph: authors draw every workflow by hand from an empty project.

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

The debugger (`studio/debug.py`, routes in `studio/routes_debug.py` under `/api/v1/studio/stores/<store>`):

- **Rules.** A rule matches a site (`Loop/A`), optionally one call path (`"call": "Loop[2]/A"`), one Round and one
  workflow revision. Before rules see the bound inputs, after rules the committed outputs. A conditional break
  (`expr`) holds only when its condition is true; an unknown operand never holds. Matching rules are evaluated in id
  order, and one gate carries all of them (`reasons`). A retry attempt is held again only by a `perAttempt: true`
  rule. An after-phase verdict or hold commits in the same transaction as the step's outputs.
- **Gates.** A gate is held once per (rule, checkpoint) and labelled with its scope: `arm` (the Fork and arm),
  `invocation` (call path and depth) or `run`. `POST runs/<id>/commands` takes `continue` or `stop` with a `gate`
  and a `requestId`. A replay returns the first answer (`replayed`). A second command for the same gate is
  `gate_consumed`, an unknown gate `stale_command`, an old `head` `stale_head`. A command at or after `expiresAt`
  is `gate_expired`, which fences the gate and cancels the run. `GET runs/<id>/gates` lists the held gates.
- **Step.** `POST runs/<id>/step` with `mode` `into`, `over` or `out` (Out is refused at the root with
  `step_out_at_root`):
  - Into a call stops at the child's first activation, before its dispatch.
  - Into or Over a leaf stops at the successor and shows the leaf's committed result (`stepResult`).
  - Over a call waits for the call's return.
  - Out stops at the parent's successor after it consumed the child's result.
  - Into a Fork holds the first newly enabled arm.

  The step intent is stored with the releasing gate. An earlier rule interrupts and clears it (`interrupted`). A
  Wait suspends it and keeps the Wait's original deadline across restarts. `GET runs/<id>/step` says where the step
  stands: `held`, `interrupted`, `waiting`, `released`, `pending` or `ended` (with the terminal status).
- **Run-wide hold.** `POST runs/<id>/hold` stops new dispatches in the whole run tree and lists the work already in
  flight (`inFlight`). Waits still settle. Continue releases it.
- **Cuts.** `GET runs/<id>/cut?at=` shows the run at one commit: its events, each invocation's position, the data
  versions committed by then and the verdicts.
  - Without `at`, the cut follows the latest commit (`live`).
  - `POST runs/<id>/pin` returns an opaque `cut` token (run, cursor, optional `focus` version) that later reads
    keep exactly. Only `newer` (activity after the cut) changes.
  - `GET runs/<id>/history?at=&direction=prev|next` moves one commit back or forward.
  - `GET runs/<id>/cuts/compare?a=&b=` lists what happened between two cuts.
  - `POST runs/<id>/watch` reads committed values (`pending` when nothing is committed yet).
  - `GET runs/<id>/producer/<version>` traces a value back through copies, parent projections, sealed child
    results and computations, each with its control cause.
  - Event pages never end inside a checkpoint.
- **Back to a draft.** `POST runs/<id>/draft` opens a draft from the run's revision.
- **Compare runs.** `POST /compare` with `a` and `b` takes a run id or `{run, callPath?, loop?, round?}`, so you can
  compare two runs of the store, two invocations or two Rounds of one run. Each side needs read access. The result
  aligns them by stable id:
  - pins and data, with value, unit and type changes (a unit change is never compared as a value; a renamed label
    is the same field)
  - per-Round values and the first differing one
  - added, skipped and rerouted work
  - changed node mappings and handlers (`projections`)
  - the verdicts of each rule by occurrence
  - the final status of each side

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
