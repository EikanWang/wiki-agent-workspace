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
- **Model**: a provider descriptor and its typed settings. **Tool**: a tool capability, a scope (`read` or
  `write`; a write-effect capability under `read` is refused) and optionally `permit` (`{argument: [allowed
  values]}`). **Policy**: allowed scopes (`allow`; omitted = the host ceiling, `[]` = nothing) and a budget; any
  other key is `unknown_selector`, a scope outside the host profile `grant_escalation`.

### Access, isolation and private markers

All of it lives in `backend/app/studio/access.py` and is checked against the grants as they are *now*, at
validation, launch, dispatch, every tool call and every later read (a revoked right is never restored from a frozen
Policy, a preview token or an old receipt).

- **Grants.** Principals hold project capabilities (`read edit run debug approve answer admin`, plus `review`: read
  restricted values and private markers). The host ceiling of a project (`read write approve local_write sink_write
  answer`) is revocable per project: `GET/POST /studio/stores/{s}/projects/{p}/host-grants`
  (`POST …/grants` with principal `local-host`). An Agent's effective tools are its pinned tools ∩ its Policy ∩ the
  ceiling; `requiredTools` that are not effective give `missing_grant` (validation) or deny the dispatch.
- **Binding changes.** `POST …/bindings/preview` `{revision, site, policy}` shows a site's manifest before / after,
  what is dropped and what blocks it, with a token; `POST …/bindings/adopt` (admin) with that token writes a new
  Agent revision and a new workflow revision rebinding only that site. A changed grant or head makes the token
  stale (409 `stale_preview`); a blocked change is `missing_grant`.
- **Private markers.** A Skill's front matter `private:` list and the lines (≥ 6 characters) of its `private/`
  files are its markers; they belong to the first Agent that binds the Skill (copies included). Another Agent
  binding such a Skill is `unauthorized_binding` and is refused again at dispatch. Markers never reach another
  binding's assembled input; they are removed from every run read for principals without `review`.
- **Restricted values** (type `visibility: reviewer`, and values derived from them) cannot flow into another Agent,
  a Branch selector or a child return (`restricted_transfer` / `restricted_disclosure`); reads show
  `{"restricted": "reviewer"}` without a digest to principals without `review`. A privileged action input that
  needs a grant (e.g. `core.promote@1`'s `approval`) accepts only a value carrying it (`core.grant-approval@1`).
- **Hiding.** `POST …/projects/{p}/visibility` `{principal, definition, visible}` hides a definition from one
  principal: it leaves catalog, palette, drafts, dependents, exports and runs (also as a called child: invocations,
  events, data, usage, tool log), with no name, id or count; its ids answer 404.
- **Reads.** `GET …/revisions/{rev}/skill?path=C1.A&digest=` resolves the Skill a leaf site binds through the
  pinned child revisions (`digest_mismatch`, `not_a_leaf`); `GET …/runs/{rid}/tools` is the tool audit;
  `GET …/runs/{rid}/export` and `GET …/revisions/{rev}/export` export as the actor may see them now (no prompts,
  memory, credentials or markers). Other exporters filter their documents through `access.filter_export`.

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
