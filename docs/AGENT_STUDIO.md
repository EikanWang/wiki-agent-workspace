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

Every kind has its own form (`frontend/src/components/studio/`); no body is written as JSON. The isolated checks
below live in `backend/app/studio/editors.py` and record no run, dispatch or usage.

- **Workflow**: the Designer (`StudioDesigner.tsx`, handoff `Designer.md` §1) shows one workspace per workflow:
  - The design bar, or the run bar when a run is selected (run id, pinned revision, state, verdict, Into / Over /
    Out, Continue, Stop, Follow live).
  - The project's definitions on the left, or the run's invocations.
  - The Workflows canvas (`NativeCanvas`: palette of the project's catalog, inspector, undo/redo, keyboard wiring),
    always mounted. A run is replayed on it through the default-off `replay` / `onReplay` props.
  - A resizable bottom dock with diagnostics, runs and the form of a definition opened from the left.

  Data nodes with `input` are run inputs; the End's outputs are the run's result. The inspector of a placed Agent
  shows the revision and the exact pins it resolves. **Open bound component** opens the Agent's form in the dock, and
  **Pin rN here** re-pins the site. Layout-only changes to a frozen revision are kept per browser in `localStorage`
  (`waw.studio.layout.<store>.<revision>`), because revisions are immutable. Selection, viewport and focus are
  restored on return. Into / Over / Out are enabled only when `GET /studio/health` lists them in
  `debugger.stepModes`; each one posts `{command: "step", gate, mode}` to the run's commands.
- **Agent**: interface (typed inputs, outputs, outcomes; at least one outcome), instructions, and pins of a model, a
  Skill, tools, a policy and optionally a Role. A tool call the policy's `allow` does not grant fails the run with
  `access_denied` (recorded). The Role pin is recorded only; it grants nothing at run time.
- **Skill**: WAW's `SkillPackageEditor`, embedded with `apiBase` on the store's package drafts
  (`/studio/stores/{store}/projects/{project}/skill-packages/drafts…`). A package draft is made from a Studio Skill
  draft (its origin is the draft's base revision), new, or imported (folder or archive, refused before any draft is
  made when unsafe). **Adopt** writes exactly the checked snapshot into the Studio draft. A changed snapshot needs a
  new check, and the verification run is `409 VERIFICATION_UNAVAILABLE`.
- **Model**: a provider descriptor and the settings it declares. An undeclared setting is `unsupported_setting` at
  `settings.<name>`. `models/test` answers one prompt with explicit inputs.
- **Tool**: a registered operation, scope, typed ports, timeout and default arguments. `tools/preview` checks the
  arguments and shows the Policy decision. `tools/execute` runs a read, or a write that lands only in the isolated
  sink. A denied write calls nothing and leaves one audit record.
- **Policy**: allowed scopes and a budget. `policies/preview` lists each rule beside its effective result.
- **Type**: form, table and raw views of one draft. `values/check` checks a sample (raw text included: a key
  written twice is `duplicate_member`).

## Running and debugging

**Launch** a frozen workflow revision with JSON values for its run inputs, in `normal` or `debug` mode, optionally
with an activation budget. A debug run takes rules:
`[{"id": "b1", "kind": "break", "site": "Loop/Review", "round": 1}]` (or `"kind": "assert"` with an `expr`). A held
run shows **step / continue / stop**; Waits show **Approve / Refuse** or an answer field. The run view lists events,
values per Round, usage per attempt, and the recorded Round boundaries; a boundary can be forked with overrides
(preview first; the preview lists replayed and skipped effects).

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
