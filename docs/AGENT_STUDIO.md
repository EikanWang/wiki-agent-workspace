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
| `core` | Integer/Text/Boolean records, arithmetic tasks, Ends (among them the projection End `core.project@1`), Approval and Clarification Waits, an isolated local write, the read tools `tool.read-echo@1` and `tool.signed-echo@1`, the expression test provider `provider.expr@1` and the tool-calling test provider `provider.tools@1`. |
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

An Agent may list the provider capabilities it needs (`"needs": ["text"]`); a model may offer a subset of its
provider's capabilities (`"capabilities": ["structured"]`). An Agent whose model does not offer what it needs has
`missing_capability` at `model`.

Presence, null and projections:

- A run input with `"required": false` is optional: a run without it leaves it absent (no version), and only an
  optional Agent port (`{"type": T, "required": false}`) may read it (`optional_input` otherwise).
- A type with `"nullable": true` accepts `null` as a value, so an explicit null is present and distinct from absent.
- The End `core.project@1` has no fixed ports. Each output port returns the input port of the same name unchanged,
  with the type of the data it reads (units and custom types included). A destination of another type is a
  diagnostic at the End (`unit_mismatch`, `type_mismatch`); nothing converts implicitly.

Secrets and tool limits:

- An Agent may name secret references, `"secrets": ["NAME"]` (`A-Z`, `0-9`, `_`), never a value
  (`invalid_secrets`). The host resolves a reference only while a tool call that names it runs. The value is the
  file `<store>.sqlite3.secrets/<NAME>` beside the store (written by the operator; never by a run); no body, preview, run record, event or export holds it, and a
  tool result that echoes it is redacted. A call naming a reference its Agent does not hold is refused
  (`access_denied`, recorded, the tool is not called). An unconfigured reference fails the call.
- An Agent node, or a `workflowAgent` call node, may carry a call-site limit,
  `"limits": {"tools": [actions], "maxToolCalls": n}`. It narrows the Agent's tools at that site (and, on a call, at
  every leaf below it): the host intersects every limit on the call path, and the calls past the smallest
  `maxToolCalls` are refused. A refused call is recorded with its reason and never reaches the tool. An Agent leaf's
  limit may name only the Agent's own tools; anything else is `grant_escalation` at `nodes.<path>.limits.tools`.
- `provider.tools@1` is the expression provider plus tool calls. The Skill front matter lists them under `tools`,
  in order, as `{action, args: {name: expression}, credential?, as?, optional?}`. `as` binds the result for later
  calls and the outputs. A refused or failed `optional` call binds `null` and the Agent goes on.

## Composition

`backend/app/studio/compose.py` (routes in `compose_routes.py`) reuses the composition previews of
`workflows/agents.py` on a Studio body. All paths are under `/api/v1/studio/stores/{store}`; every write takes a
`requestId` (a retry is answered once, another body under the same id is `409 request_conflict`) and runs in one
transaction (a failure stores nothing).

| Request | What it does |
|---|---|
| `POST drafts/{draft}/convert` `{generation, site, body?, layout?, name?}` | The Agent leaf `site` becomes a `workflowAgent` call of a new child workflow (frozen r1, plus an open draft of it). The child's entry is the same node id with the same Agent revision; bound inputs become child inputs, literal inputs stay literals in the child, an absent optional input stays absent and a bound optional one stays optional (`required: false`) in the child; the End passes the outputs through (a fixed End of the same port names, else one whose port types fit, else `core.project@1`). A call-site limit stays on the caller's call node and the child's leaf inherits it; the child holds no Skill, model, tools, policy or secrets of its own. The leaf's one outcome is routed as `completed`. Refused (nothing stored): more than one outcome (`outcome_translation`), an outcome that writes only some outputs (`partial_outputs`), an unrouted outcome (`route_repair`), no pass-through End for the port types (`no_return_handler`). `body` / `layout` are the editor's unsaved state, saved with the conversion. The reply has `before` (the exact prior node), `outcomes`, `ports`, `presence`, `child`. |
| `POST drafts/{draft}/extract` `{nodes, preview?, generation, name?}` | The selected nodes become a child workflow called in their place. The preview gives the boundary, the interface and the authority (`before`); a cut Fork-Join or Branch-Merge is `incomplete_boundary` with `missing`, and its commit is `422 not_extractable`. |
| `POST revisions/{rev}/binding/preview` `{site, target, repair?}` | `site` is `nodes.<path>.workflow`, `nodes.<path>.handler` or an Agent's `model`, `skill`, `policy`, `tools[i]`. Returns `from`, `to`, `head`, `token`, `diagnostics`, `runnable`, and for node sites `node` (before/after), `kept`, `choices` (visible data of each input's type), `otherSites`, `dependencies`, `authority`. `repair` is `{next, in, out, data}` for the new node. Stores nothing. |
| `POST revisions/{rev}/binding` `{site, target, token, repair?, asDraft?, requestId}` | A new revision of the caller that changes only `site`. `409 stale_head` if the caller has a newer revision, `409 stale_preview` if the token does not match, `422 binding_invalid` if the preview has errors; with `asDraft` an invalid result is saved as a draft instead (`activated: false`). Content identical to an earlier revision is that revision (`created: false`, `activated: false`). |
| `POST revisions/{rev}/binding/rollback` `{site, requestId}` | The binding the site had before, as a new revision; every other change is kept. When nothing else changed since, that content is the earlier revision itself: the reply is that revision with `created: false`. |
| `GET revisions/{rev}/binding/history?site=` | Each revision up to `rev` with what the site was bound to. |
| `GET projects/{project}/library?q=&kind=&revision=&site=` | The project's definitions; with `revision` and `site`, each revision has `compatible` and `problems`. |
| `POST projects/{project}/authority` `{body}` | Each Agent a body reaches, with its policy `allow`, tools and sites. |
| `GET projects/{project}/export` | `agent-studio-project@1`: every definition, all revisions (body, layout, note), the Skill blobs and a digest. |
| `POST imports` `{document, name, requestId}` | A new project from an export (object or exported text). Revisions are validated in dependency order; the first invalid one refuses the whole import with paths `definitions[<name>].revisions[<n>].body.<path>` and repairs. A call cycle is `call_cycle` with its path; a key written twice in the text is `duplicate_key`. |

Call paths: `call_cycle` is reported at the call site whose path returns to the draft's own definition (any
revision, any route, also one never taken), with the path in the message; more than `grammar.MAX_DEPTH` (8) nested
calls is `depth_exceeded`. Launch checks both again, so a stored revision that breaks them dispatches nothing.

The UI panels are in `frontend/src/components/studio/StudioComposition.tsx` (`ConvertLeaf`, `ExtractNodes`,
`SiteBinding`, `ProjectTransfer`) over `studio/compositionApi.ts`; the Studio view does not mount them yet.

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
