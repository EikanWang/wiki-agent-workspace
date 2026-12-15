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
| `wiki` | Wiki evidence review types, the read-only source tools `wiki.read@1` / `wiki.search@1` (every call audited), the trusted gate tasks Open / Assess / Project / Collect / Decide, the End "Render sealed evidence" and the test provider `provider.wiki-double@1` (its role comes from the pinned Skill's front matter: `role`, `match`, `claims`, optionally `depends` {claim: [claims it depends on]} and `overstate` {claim, revision} to aim the `overstate` fault). |

A pack holds no graph: authors draw every workflow by hand from an empty project. A pack is only typed descriptors
and the names of their implementations: installing one that names an implementation this build does not register,
or a write capability that does not write to the isolated sink, is refused whole (nothing of it is installed). An
installed descriptor never changes. A run whose provider's implementation is no longer registered fails
`provider_unavailable` before any answer.

In the wiki review, the Decide gate re-checks every cited source revision: a claim whose source changed reopens
together with every claim that depends on it (a dependency cycle in a draft fails the run `invalid_output`), and a
favourable review that finished before the change cannot release it. Source findings go to research before writing
findings, and a writing finding is kept until a current review clears it. A partial result lists its unresolved
questions and, when the final review judged some not covered, says so ("Final review (round N) judged not covered:
Q2").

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

A Wait whose `timeoutSeconds` (the core Approval and Clarification: 86400) passes takes its `timeout` route: the
server checks every 30 seconds and drives the run on; a reply sent after that is refused (409 `wait_closed`).
Continuing a debug run held at an Approval never approves it.

**Usage** (`GET …/runs/{run}/usage`) gives, per metric, `[subtotal, covered, eligible, total]`: `eligible` attempts
are those whose provider reports per request, `covered` those with a known value (a reported 0 is known), `subtotal`
the sum of the known values and `total` the subtotal only when every eligible attempt is covered; uncovered attempts
are listed under `missing`, and nothing is extrapolated or turned into 0. A repeated or cumulative report is counted
once. A provider that is one opaque host call (`usageScope: host`) leaves the figures and the provider request count
unknown (`requests.providerRequests` null; host calls and durations stay known). Where a provider names a
tokenizer, a separate `estimate` (for example `utf8-bytes-4@1`: one token per four bytes of the visible request and
reply data) says what it covers and omits; it is never added to reported usage and keeps no text. Cached input and
reasoning output are subsets, shown on their own.

A launch may ask for hard `limits`, e.g. `{"tokens": {"max": 1000, "strict": true}}`. No provider of this build can
bound tokens before a request is sent, so such a launch is refused before anything runs (422
`unenforceable_limit` at `limits.tokens`, naming the providers) and the diagnostic offers the activation `budget`
(the bound the engine enforces: node activations of the run, each with a bounded number of attempts). There is no
time bound.

## Export and import

A workflow revision can be copied within its store: `GET /stores/{s}/revisions/{rev}/export` gives a signed
bundle (`studio.workflow-export@1`: name, graph, layout and the exact revisions it pins, with their digests);
`POST /stores/{s}/imports/preview` checks it against a project without writing anything; `POST /stores/{s}/imports`
(`{project, bundle, name | into, requestId}`) creates a draft of a new definition (`name`) or a new draft of an
existing one (`into`). The import is checked as a whole and refused (422 `import_rejected`, every diagnostic listed,
nothing written) when the bundle was altered (`bundle_changed`), a pinned revision is missing or changed
(`missing_pin`, `dependency_changed`), belongs to another project (`foreign_dependency`) or is not readable by the
importer (`unauthorized_dependency`), the name is taken (`name_taken`) or the graph would call itself (`call_cycle`,
with the path, e.g. `B (draft) → A r1 → C r1 → B r1`).

## Command line

```text
python -m backend.app.studio [--store NAME | --db FILE] [--server URL|auto] COMMAND
  doctor | migrate | seed | init | status | path | reset        store administration (M0)
  enqueue --key K --value N | read ID | serve-probe [--port P]  the M0 diagnostic probe
  stores                                                        every store and its status
  packs | install-pack PACK...                                  capability packs
  projects | sources --project ID [--add FILE]                  projects and source collections
  manifest --out DIR [--dist DIR]                               frozen build and catalog manifests
```

With `--server`, `stores`, `status`, `init`, `reset`, `packs`, `install-pack`, `projects` and `sources` are sent to
that running WAW server (`auto`: the configured one), signed in with the configured access token, which is never
printed. Use it whenever the server is running: the server keeps each store's engine open, so a store must not be
reset from a second process.

`manifest` writes `build-manifest.json` (every source, migration, lock, harness and fixture file and, with `--dist`,
the UI build: path, size, SHA-256) and `catalog-manifest.json` (packs, implementations, providers, tools, grant
ceilings), and prints `buildSha256` / `catalogSha256`: the SHA-256 of each manifest's exact bytes.

## MS1 candidate

`scripts/studio-candidate.sh` prepares the installed WAW service for the trials: `stores` creates the stores
`author-wiki`, `author-perf` and `diagnostic`, each with `core` plus every capability pack of the build; `reset STORE`
re-creates one; `status` shows the server and each store's packs and projects; `manifest` writes the frozen
manifests to `<state_dir>/agent-studio/manifests/`. It writes nothing outside `<state_dir>/agent-studio/`, and while
the server runs every store change goes through the server (`python -m backend.app.studio --server auto …`).
`STUDIO_CANDIDATE=DIR` runs the same commands against a sandbox (own config, UI build, state and port, plus
`build` and `start`) for tests. See [studio/ms1/README.md](studio/ms1/README.md) for the exact launch, reset and
trial steps.
