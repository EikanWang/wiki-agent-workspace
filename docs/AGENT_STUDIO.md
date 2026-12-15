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

| `intake` | Natural-language intake: the `UserMessage` / `Answer` / `MessageHistory` / `IntakeContract` / `TaskProposal` / `TaskSpec` types, the Task Understanding provider `provider.intake-local@1` (a deterministic interpreter: the patterns come from the pinned Skill's front matter `fields`, `units`, `corrections`), the trusted tasks Open / Validate / Seal / Limit / Unavailable / Expire / Append, the Clarification Wait `intake.ask@1` (purpose `clarification`) and the End `intake.end@1`. |
| `wikitask` | The glue between a ready intake result and the `wiki` review: the trusted adapter to a typed `WikiQuestion`, the response formatters and the User Output End. |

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

## Messages and clarification (Run Time)

A workflow whose run input is a `UserMessage` record (`{text, attachmentRefs, contextRefs, locale?}`) can be
started from a message instead of JSON. Every message names its target explicitly: `runtime` runs the selected frozen
revision (never silently the newest); `design` is refused with `design_time_unavailable` and changes nothing. The
text is frozen byte for byte as an input version (origin `message`, or `correction` with `correctionOf`) and the run
is launched with the message's `requestId`: a lost response retried with the same id returns the same run, another
body under the id is `request_conflict`. Attachments are input versions of this project with a document value
(`{mediaType, text}`, at most 128 KiB); URLs and other projects' values are `reference_not_granted`, a context run
the sender may not read is `context_denied`. Nothing in the text is fetched, executed or treated as authority.

A graph may interpret the message: the author draws a Prepare child (its own Loop: Open → Interpret → Validate →
Choose → Seal | Ask → Append | Limit | Unavailable | Expire), whose Interpret site is any Agent or Workflow Agent that
proposes candidate fields with their exact quotes. Validate checks every quote against the message bytes, applies the
contract's aliases, units and corrections, and decides ready / ask / limit / unavailable; the proposal never decides.
`maxReplies` N permits at most N questions and N + 1 interpretations; an unanswered question times out after
`windowSeconds` (`clarification_timeout`); exhausted replies return a partial `clarification_limit` result with the
open fields; a denied local repeat returns `budget_exhausted`. No business node runs before the task is ready.

A question belongs to one Clarification Wait. Exactly one admissible answer is accepted per question (a second
respondent gets `answer_slot_taken`); the answer is frozen as its own input version and continues the same root run.
An approval wait cannot be answered with text, a clarification cannot be answered through the approval/reply route
(`wrong_purpose`), and debug commands never answer anything. Losing `read` or `answer` between admission and
resolution fences the answer and fails the run with `access_denied`.

| Route (`/api/v1/studio/stores/{store}`) | |
|---|---|
| `POST /messages[?wait=true]` | `{target, project, revision, port?, message, requestId, mode?, plan?, budget?, correctionOf?}` → 201 `{run, inputVersion, digest, origin, status}` |
| `GET /runs/{run}/questions` | the open questions: wait, questionId, revision, subjectDigest, deadline, fields, prompt, turnsLeft |
| `POST /runs/{run}/waits/{wait}/answers` | `{requestId, questionId, expectedWaitRevision, subjectDigest, answer: {text, attachmentRefs}}` → 202 receipt |
| `GET /runs/{run}/transcript[?cut=N]` | message, question and answer items at their event cursors and the result with its End operation; reading sends nothing |

The UI component `frontend/src/components/StudioInteractionPanel.tsx` (API: `studioInteractionApi.ts`) renders this
panel. It is not mounted in this candidate. To mount it, render
`<StudioInteractionPanel store={store} project={project} revisions={…} designTimeReason={health?.designTime.reason}
onOpenRun={(run) => …} />` in `AgentStudio.tsx`'s project body, with `revisions` the frozen workflow revisions of the
project (`{revision, label}`). The composer buffer is kept per store tab (session storage), so it survives a project
switch; a denied refresh clears the shown transcript and questions.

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
