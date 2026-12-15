# From an empty repository to an integrated product

**V13.0 · Engineering baseline · 14 December 2026**

## 1. Contract for the implementing Agent

Start with an empty working tree. Deliver source, schema, tests, fixtures, launch commands and observable acceptance evidence in that tree. Assume zero existing product files, accounts, services, workers, graph loaders, databases, UI components or CI jobs. The word *host* means the application you are building. Every reference to a host capability assigns work to its owning module. It never licenses a skipped check. The earlier Studio, simulated debuggers and recorded databases are optional design examples. The application must work with all of them absent.

**What is supplied.** The handoff includes a source generator, a test for the generator and a runnable M0 diagnostic. Use the extracted ZIP for executable files, fixtures, tests and the English module specifications. Modules 01–11 define the software to build. Complete M1–M6 in the new repository. Never count an increment probe, screenshot, reference query or recorded verdict as evidence of a working workflow.

**Which rule wins.** This chapter owns repository creation, delivery order and local infrastructure. Shared owns common names and versioning. Core, Native and Composition own stored formats. Execution owns scheduling, commit, isolation of attempts and recovery. Workbench owns interaction. Wiki and Performance constrain their domain templates. Use the stricter applicable policy and preserve negative cases. For an unresolved behavioral conflict record both source locations and block only the affected operation. Continue independent work. An old use of “existing” refers to a capability delivered earlier in this plan or an explicitly named test input.

**Keep four numbers separate.** V13.0 identifies the product contract. New authored graphs default to schema 4 with explicit compatibility paths for 1–3. Database versions 001 and 002 belong to M0. M0–M6 are build stages. Historical M1 in the case spreadsheets, M1.txt and numbered architecture scenarios means **Pilot-42**, due at build stage M5. Historical M2 labels in those scenarios mean extended integration, due at M6. P0/P1 labels rank investment within applicable work. Graphs and acceptance IDs retain their original versions.

## 2. First boot, exactly as delivered

Use one local machine, a writable private directory and a Python interpreter with the standard modules listed below. Unzip the package and change into the extracted `V13` folder. Choose a fresh sibling named `agent-app`. An empty Git checkout containing only `.git` also works. Keep the generator outside the target. The generator is [bootstrap.py](bootstrap.py). It needs no sibling resources to generate the 15 application files. Keep the complete handoff available separately for verification and later stages.

### Linux and macOS shell

Run from the handoff folder. The interpreter in this example is named `python3`. If several versions are installed, select `python3.12` explicitly throughout.

```sh
unset STUDIO_DB
python3 --version
python3 bootstrap.py ../agent-app
cd ../agent-app
git init
python3 manage.py doctor
python3 manage.py init
python3 manage.py status
python3 -m unittest discover -s tests -v
python3 manage.py enqueue --key first --value 7
python3 manage.py serve --port 8765
```

### Windows PowerShell

Use the Python launcher with a 3.12 interpreter. With a matching interpreter already on PATH, replace `py -3.12` with `python`.

```powershell
Remove-Item Env:STUDIO_DB -ErrorAction SilentlyContinue
py -3.12 --version
py -3.12 bootstrap.py ..\agent-app
Set-Location ..\agent-app
git init
py -3.12 manage.py doctor
py -3.12 manage.py init
py -3.12 manage.py status
py -3.12 -m unittest discover -s tests -v
py -3.12 manage.py enqueue --key first --value 7
py -3.12 manage.py serve --port 8765
```

Stop at the first failing command. Omit `git init` in an initialized checkout or when running without Git. The generator refuses to overwrite a nonempty tree and refuses a symbolic link as the destination. On interrupted generation inspect the partial files and retry in a fresh directory. After successful generation keep developing that tree. Never regenerate over it.

### Verify the result

1. `doctor` reports the actual Python and SQLite versions, JSON support, absolute DB path, local profile and external effects disabled. It creates no application database. `init` and `status` must agree on `store`, `schema=2`, `ready=true` and `pin=probe.increment@1`. Eight tests must pass on isolated stores. Record the 32-character ID printed by `enqueue`. Before starting the service, `python3 manage.py read ID` shows `queued` when you substitute the actual ID.
2. Leave `serve` running in terminal A. Use its exact printed URL, normally [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Open `/health` on that origin. The installation ID must match. At `/` select **Run probe** with input 7. Look for 8, one queued event and one completed event. The manual button creates a separate request from the CLI example. If the submission reply is lost, use **Retry request** in the same tab to reuse the original key. Acknowledged submissions have a run ID. If polling fails, the log keeps the acknowledged ID visible and **Retry status** reads it without posting a second request. A missing saved run clears the matching browser entry only after rechecking its ID. Reload restores the last acknowledged ID when browser storage is available. Editing the input starts a new request. A reload cannot recover an unacknowledged key.
3. In terminal B from the app root, run the following. The command reuses key `first`. Verify the job created before startup. Poll by ID if the worker is still catching up.

```sh
python3 -c "import json,subprocess,sys; run=lambda *a: json.loads(subprocess.check_output([sys.executable,'manage.py',*a])); i=run('enqueue','--key','first','--value','7')['id']; print(run('read',i))"
```

4. Stop with Ctrl+C. From the same directory run `python3 manage.py init` again, then `python3 manage.py serve --port 8765`. Recheck the first ID. The store, result and two event IDs by sequence must be unchanged. Reusing `first` with 8 must fail with a conflict. No third event may appear. After this check the process may be stopped. Subsequent starts require only `serve` until a migration is added.
5. From the extracted `V13` directory run `python3 -B tools/check_greenfield.py` for the automated path. It starts separate processes on disposable ports and ignores the working database. Compare the [recorded output](../checks/logs/check_greenfield.txt). Run `python3 -B tools/check_foundation16.py`, `python3 -B tools/check_regression17.py`, `python3 -B tools/check_regression18.py`, `python3 -B tools/check_regression19.py` and `python3 -B tools/check_regression20.py` from the same directory to exercise additional fault cases. These handoff checks are separate from the eight generated application tests. The five additional suites contain 9, 11, 13, 14 and 17 tests respectively. The total is 72 checks including the eight generated tests counted once. Six form checks use Node.js when available. The last suite exercises pending migration rollback, backup and cold restore, browser recovery and consistency of the source fixtures and evidence lists. Report any skipped checks separately. Retain the original 001–002 upgrade fixture and add a populated upgrade test for each later migration. Browser behavior is a separate manual or end-to-end test.

On Windows use `py -3.12` in place of `python3` in all follow-up commands. For source control, check `git status --short` and `git check-ignore var/studio.sqlite3` before the first commit. Track the 15 generated source files including the migration scripts. Exclude runtime files. A remote, credential and CI provider are unnecessary for local commits.

## 3. Stack, processes and dependency boundaries

These choices define a reproducible, single-user development baseline. They make local process and transaction boundaries observable. Sensitive data, multiple untrusted users and public deployment require a separately reviewed identity, secret store, sandbox and service configuration. Keep all live capabilities disabled in the local profile.

| Layer | Baseline and configuration | Proof or upgrade condition |
|---|---|---|
| Interpreter | CPython 3.12.x reference. The generator allows 3.12 or newer. Standard library includes sqlite3, json, http.server, threading, pathlib, hashlib, uuid, subprocess and unittest. | Recorded on Linux with 3.12.16. Run doctor and all tests on every other interpreter and OS before claiming support. |
| Store | Embedded SQLite 3.37+ with JSON, STRICT tables, WAL and foreign keys. One private local file. No DB daemon or administrator. | Use the SQLite linked into Python. Run doctor even if a standalone sqlite3 command works. |
| Client | UTF-8 HTML, CSS, JavaScript, same-origin fetch and crypto.randomUUID on loopback. M1 adds native ES modules, SVG connectors and HTML inspectors with keyboard controls. | Use a browser with these APIs. No CDN, framework, bundler, package registry or browser extension is required for M0. |
| HTTP and worker | Single loopback development server, request threads and one worker thread started by serve. Each store operation opens its own connection. SQLite tables provide a durable queue. | No second service, Docker, Redis, external scheduler or separate frontend command. Do not expose this development server on a network. |
| Files and state | DB under var/. M1 adds var/blobs/ for content-addressed immutable bytes, var/drafts/ for editable copies and var/tmp/ for staging. | Keep runtime content out of Git. Restrict each root to the local owner. Never interpret imported content as executable source. |
| Test surface | M0 uses unittest and local HTTP. Node.js 20+ runs optional package-side JavaScript checks. PyMuPDF runs only the optional PDF text check. | The product startup path imports none of the package tools. The handoff review used Node 24.24.0. |
| External systems | Use adapters with recorded raw inputs in the default profile. No key, GPU, Wiki account, hosted project, model runtime or PR service is required. | An enabled live adapter must declare its dependencies, grants, cancellation, limits and credential source. Report an unconfigured live request as unavailable before dispatch. |

**Dependencies by stage.** M0 has zero third-party Python packages and zero npm packages. Do not preinstall infrastructure to satisfy future work. At the start of M1 create a project-local virtual environment and add `requirements.in` with `PyYAML==6.0.2` for front matter. Treat this as the selected baseline pin. Use a safe, bounded loader that rejects duplicate keys, application tags and recursive expansion. Preserve original bytes independently. Render a restricted Markdown subset via DOM text nodes and explicit elements. Keep raw HTML and network resources inert. Add no runtime JS dependency by default.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.in
.venv/bin/python -m pip freeze > requirements.lock
.venv/bin/python -m pip check
.venv/bin/python -m unittest discover -s tests -v
```

Use `.venv\Scripts\python.exe` as the Windows interpreter for all subsequent commands. Create the first lock in a clean environment. Review and commit the exact direct and transitive pins. On subsequent checkouts install from `requirements.lock`. For an offline site provision a compatible wheel directory and add `--no-index --find-links wheelhouse` to pip install. If the wheel is unavailable, retain M0 and report the specific blocked import test. Keep development-only browser harnesses and optional live SDKs in separate pinned manifests. No new mandatory runtime dependencies are planned for M2–M6. Record any change in the README and retest a fresh environment. The future installation commands apply only once the named M1 files are authored.

**Configuration precedence.** Use CLI `--port` for the port and `STUDIO_DB` for the database file. Default port 8765, `0` requests a free port. The DB path defaults to `<app>/var/studio.sqlite3`. An absolute override names a dedicated new file or this application's existing store. A relative override resolves against the process working directory. Set it before invoking the command in every terminal. For example use `export STUDIO_DB="$HOME/agent-dev/studio.sqlite3"` or `$env:STUDIO_DB = "$HOME\agent-dev\studio.sqlite3"`. There is no automatic .env reader. For M1 and later keep runtime file roots beside the selected database under its private parent, scoped by store ID. Never use a sample trace as the working store.


## 4. Repository and ownership

Paths in this chapter are relative to the generated repository unless marked “handoff”. **Generated** means the file exists after bootstrap. **Build** means the assigned stage must add it, including tests. Keep application changes in this tree. Do not import modules from a sibling handoff or depend on its absolute path.

| Path | State | Responsibility |
|---|---|---|
| `manage.py`, `README.md`, `AGENTS.md`, `.gitignore` | Generated | CLI, setup, contributor rules and runtime exclusions. Preserve existing commands when extending the app. |
| `studio/__init__.py`, `studio/store.py` | Generated | Connection factory, checks, transactions, migration ledger and seed validation. |
| `studio/server.py`, `studio/worker.py` | Generated | HTTP origin checks, static routes, job submission and the M0 loop. Refactor behind services at M1. |
| `db/migrations/001_catalog.sql`, `db/migrations/002_probe.sql`, `fixtures/seed.json` | Generated | Install identity, local project, diagnostic pin, queue and history schema. |
| `web/index.html`, `web/app.js`, `web/style.css` | Generated | Single entry document, diagnostic controls and styles. Retain the probe under local diagnostics in the shell. |
| `tests/test_foundation.py` | Generated | Black-box boot and recovery checks plus transactional tests. |
| `studio/domain/{catalog,policy,skills,data,agents,graph}.py` | Build M1 · 01–06, 11 | Pure definitions, permission intersection, package validation, mappings, role bindings and graph validation. |
| `studio/api.py`, `studio/services.py`, `studio/repositories/` | Build M1 · 01, 07, 11 | Decode, authenticate local context, authorize operations, enforce generation and idempotency, coordinate transactions. |
| `studio/adapters/{base,scripted}.py`, `studio/runtime/{compiler,scheduler,commit}.py` | Build M1 · 02, 07 | Capability contracts, scripted external responses, compiled plan, durable jobs and atomic transitions. |
| `web/{canvas,inspector,library,data,skills,agents,client}.js` | Build M1 · 01–06 | Same shell, SVG port wiring, editable inspectors and common transport. Add explicit static allowlist entries and correct MIME types as files are created. |
| `studio/runtime/{calls,loops,joins}.py`, `studio/inspection.py`, `web/history.js` | Build M2 · 05–08 | Isolated activation, child return, nested Round history and trace selection. |
| `studio/runtime/{recovery,debug}.py`, `web/debug.js` | Build M3 · 07–09 | Receipts, safe pause and resume, breakpoints, assertions, replay, fresh branching and restart. |
| `studio/templates/{wiki,performance}.py`, `fixtures/domains/` | Build M4 · 02, 03, 07 | Importable workflows, role-specific grants, scripted services and independently reviewed expected facts. |
| `studio/evaluation/`, `web/evaluation.js`, `tests/acceptance/` | Build M5–M6 · 10, 11 | Comparison, approvals, usage, paired cases, adoption, rollback, evidence and release checks. |
| `tests/{unit,integration,browser}/`, `fixtures/contracts/`, `docs/decisions/` | Build from M1 · all | Add tests with each implementation. Include `__init__.py` for Python test subpackages so discovery recurses. Record implementation decisions and incompatible upgrades. |

Add `__init__.py` in Python packages. Within braces each comma denotes a separate file. Keep trusted configuration and grading data separate from files exposed to Agents. Copy reviewed fixture inputs into the new repository as test data with relative names and SHA-256 manifests. Copy the acceptance documents and case manifest into `docs/acceptance/` and the matching domain rules into `docs/contracts/` for offline use. Regenerate reviewed derived artifacts only in a disposable copy. Preserve original byte sequences, including Skill line endings. Avoid Git text transformations for binary and byte-sensitive fixtures. Never ship the answer keys to the runtime provider.

**Allowed calls.** The browser requests an operation. The API obtains the actor and project from the local session, validates the envelope and calls a service. The service resolves immutable pins and applies policy before any write. Only repositories and the transaction coordinator write application tables. A worker consumes durable jobs through the same service rules. Tool and model adapters return raw observations. The scheduler alone interprets the graph and writes routing decisions. Inspector reads are authorized projections from the stored history. No client-side worker, adapter or Agent may mutate the scheduler cursor or grant itself a Skill.

## 5. Infrastructure and first interfaces

### M0 protocol, implemented

| Request | Input and result |
|---|---|
| `GET /health` | 200 with `ready`, schema, store ID and pin. Worker failure or a store check failure yields 503. |
| `GET /`, `GET /style.css`, `GET /app.js` | Local resources from the static allowlist. The same origin serves all requests. |
| `POST /api/probes` | Content-Type application/json, body at most 1024 bytes. Exactly `{"key":"p1","value":7}` with a key matching `[A-Za-z0-9_-]{1,64}` and integer 0–1000000. Accept with 202 and `{"id":"<32 lowercase hex characters>"}`. |
| `GET /api/probes/{id}` | 200 with id, ref, digest, value, state, result and ordered events. Queued has a null result. Completed has input plus one. Missing or malformed ID returns 404. |

The service pins its startup installation ID and refuses a replacement store. The generated UI reads the ID from `/health` and sends one `X-Studio-Store` header on probe submissions and reads. A stale or duplicate header returns 409 with `store_changed`. Reload and verify the installation before submitting again. Standalone clients may omit the header. An unhealthy installation still fails its availability check.

The fixed project is `local` and the actor is `local-owner`. The key is unique per project and actor. Identical requests return the same ID. Changed value with the same key returns 409. Duplicate JSON keys, wrong fields or a Boolean value return 400. An unhealthy store or stopped worker at submission returns 503. A mismatched Host or browser Origin returns 403. This is a local test boundary. It provides no multi-user authentication.

### Application interfaces to implement from M1

Keep `serve` as a single entry point. Use JSON over the same origin. Translate the logical operations from Shared into these routes. All IDs are opaque. Build a server-owned local session and different role fixtures. Resolve actor, project membership and policy server-side. Test identities must be unavailable outside the fixture profile. A writable body may supply requested bindings but never effective access, an approval verdict from another actor, or an authoritative event sequence.

| Operation | Required request | Success and negative behavior |
|---|---|---|
| `POST /api/v1/drafts`, `PUT /api/v1/drafts/{id}` | kind, content, requestId. Updates require expectedGeneration. | Return draftId, generation and diagnostics. A saved workflow also exposes a server-issued sourceDigest for the selected site when requested with sitePath. A stale update returns 409 with the current authorized generation and preserves local edits. |
| `POST /api/v1/drafts/{id}/validate` and `/freeze` | saved generation, exact registry revision. Freeze also needs requestId. | Return keyed diagnostics or an immutable identity and digest. For validation with sitePath, include the server-issued sourceDigest of the selected site at that generation if authorized and valid. Validation is read-only. Block invalid freeze or launch with 422 and a repair location. |
| `GET /api/v1/revisions/{id}` and `GET /api/v1/components/{id}` | explicit immutable identity, scope resolved by server | Return only the authorized snapshot and ports. Distinguish unavailable pins from a permission failure without leaking package content. |
| `POST /api/v1/drafts/{id}/convert-single` | From M2, requestId, expectedGeneration, sitePath and sourceDigest. The path ID names the parent draft. | Return the draft group, generation, child IDs, first node, origin map and diagnostics from Conversion §5. After current authorization, replay an identical receipt before testing the generation. A stale new write returns 409. |
| `POST /api/v1/drafts/{id}/bindings/preview` and `/commit` | Expected generation and owner head, site path, exact proposed pins and maps. Commit adds requestId, reviewed digest and applicable receipt. | Resolve authorized compatibility and policy deltas without mutating the draft on preview. Revalidate on commit. Return the saved owner revision and receipt as one result. Support initial bindings at M1, the conversion overlay at M2 and reviewed evolution at M5. |
| `POST /api/v1/runs/{id}/waits/{waitId}/decisions` | From M2, requestId, expected wait revision, subject digest and `approve` or `reject`. Resolve actor and deadline on the server. | Register the authenticated decision under T13. Reply 202 with an inbox receipt for a pending decision or 200 with the resolved receipt. Replay an identical authorized command before checking the wait state. A conflicting command or new decision on a closed wait returns 409. Only the scheduler may release work. |
| `POST /api/v1/runs` | requestId, revisionId, inputVersionIds keyed by public input name, mode and optional approved debugPlanId | 202 with runId and pinned snapshot identifier. Unknown handler, invalid input, stale pin or unsupported schema cannot enqueue work. |
| `GET /api/v1/runs/{id}` and `/events?after=0&limit=100` | run and exclusive cursor (initial value `0`), maximum 200 events per page | Include state, observed high-water mark, ordered authorized events and next cursor. Reconnect from last confirmed cursor. History selection additionally fixes the as-of cut. |
| `POST /api/v1/runs/{id}/commands` | requestId, kind, expected state version and selected execution coordinates | From M3, validate exact debug target and legal transition. Return receipt and committed sequence, or stale/unsafe reason. Never infer a cursor from a canvas label. |

Use a stable error envelope with `code`, `message`, `location` and `retryable`. Return 400 malformed, 403 forbidden, 404 absent or concealed, 409 stale or conflicting, 422 domain rejection and 503 temporary infrastructure failure. Every mutation has a unique key scoped by project, actor, operation and requestId and a normalized request digest. Reauthorize before returning any saved receipt. Reuse of the same key with a different digest is a conflict. Retrying a lost response must leave exactly one visible effect. Poll active runs at 500 ms initially. Back off on transport failure and stop on terminal state. No network polling is required for an offline imported history.

**Create run inputs at M1.** Use the same create, save, validate and freeze routes for a draft with `kind=input`. Its content carries an exact `typeRef`, the declared unit when applicable and a value. Use a typed artifact reference for binary data. The frozen result includes `versionId`, the pinned type, content digest and authorized provenance. Write this input version before launch. It has no producer run. Keep its originating draft generation and project, then record each consuming run's binding separately. Use the 003 definitions and 004 value tables together for this path.

1. For an attachment, select an existing authorized artifact or import bytes through an artifact draft with `kind=artifact`, media type and base64-encoded bytes subject to the configured size limit. Decode once in the service. Store the bytes under the private artifact root. Verify the digest and authorized project before freezing the reference. Return `artifactId`, byte length, media type and digest. Clients supply no local storage path. Serve bounded content only on an authorized read.
2. Freeze the typed input at its saved generation. Supply the returned version in the run request, for example `"inputVersionIds":{"baseUs":"v-80"}` for one public input. Include the remaining required ports of the selected graph. Omit absent optional inputs. Supply an explicitly typed, present null only when allowed.
3. Recheck every input name, immutable version, type, unit, classification, artifact permission and required port before the scheduler can enqueue work. Reject stale aliases, unauthorized attachments and mutable draft IDs. Test with two versions of a value and confirm an earlier run still resolves its original version. See [Shared](contracts/Shared.md) and [Data](modules/04-Data.md).

**Prepare conversion at M2.** Save valid local edits to the editable parent draft with its expected generation. Use the new generation and the server's site-specific `sourceDigest` for `convert-single`. With no local edits, validate the selected site at the saved generation to retrieve the digest. On a save conflict or invalid local content, keep the buffer for repair and skip conversion. A rejected conversion leaves the saved edits intact. Reconcile a lost reply using the original conversion request. Undo restores the draft as saved immediately before conversion. See [Conversion §3](contracts/Conversion.md).

**Event paging.** Use [Inspection §4](modules/08-Inspection.md) and the ordered pair `(commit_seq, ordinal)`. The first read fixes an authorized high-water commit. Return an opaque continuation bound to the project, run, principal, current policy, filters, high-water mark and last scanned pair. Resume strictly after that pair, including any remaining events of its commit. Never advance an as-of display on half a commit. If a page ends inside one, buffer that trailing group until the server marks its authorized portion complete. Return a tail cursor at the end of a snapshot for the next live poll. A pinned cursor keeps the old cut. Reject a mismatched cursor, and invalidate cached fragments on access change. Conceal private positions and totals. Test two events at the same commit with page size one, reconnect between pages, then insert a later commit. The original read includes both authorized events once and excludes the later commit.

Keep one workbench throughout. Use a left stencil, central canvas, right-side editor and collapsible bottom history panel. Selecting a nested Agent or a Round changes the selected path within the same workspace. Persist view state separately from execution. Reserve a modal for interactions that cannot fit or need explicit confirmation. Do not make the user navigate to another page to edit a Skill, investigate a fault or compare two runs.


## 6. Initialize and evolve storage

### Version 002, ready to execute

Use `python3 manage.py init` before first service start. To inspect the two phases separately run the following with the service stopped.

```sh
python3 manage.py migrate
python3 manage.py seed
python3 manage.py status
```

1. **Open.** Validate capabilities, create missing parent directories, reject an unrecognized database, an unrelated ledger-only store, a database with no objects but nonzero application_id or user_version, or a migrated store missing required tables, enable WAL and require it to succeed. Every connection enables foreign keys, a 5000 ms busy timeout and synchronous FULL. Use one local file on a filesystem supporting SQLite locking. No database password or server DSN is used.
2. **Migrate.** In a single BEGIN IMMEDIATE transaction create the STRICT ledger `schema_migration(version PRIMARY KEY, name UNIQUE, digest)`. Require an exact ordered prefix of the files in `db/migrations/`, comparing names and SHA-256 of UTF-8 SQL read with normalized line endings. Compare the installed catalog against the DDL of the entire applied prefix, including later additive migrations. Rebuild the expected catalog in memory without replaying data changes. Reject drift even when ledger digests match. Execute missing scripts, record each version and run foreign_key_check before committing. A new store reports version 2 and applied 2. Repeating yields applied 0. A missing number, checksum mismatch or SQL failure aborts migration. Roll back the entire pending group. An upgrade of a seeded M0 installation checks its identity, original queue fields, ordered events and results before and after the pending scripts within this transaction. A changed ID or historical receipt fails the upgrade even if the new values are internally consistent. A migration may use temporary objects only if it removes them before commit. M0 inserts name their columns so adding nullable or defaulted fields preserves existing commands.

   Before committing a pending group that includes migration 003 or later, open a savepoint in the same transaction. For a fresh or unseeded installation require the original M0 tables to remain empty and exercise the normal seed writes. Enqueue two outstanding jobs at inputs 0 and 1,000,000 using the original insert and completion operations. Exercise the worker’s ready-job query, which orders the M0 queue by SQLite rowid. Check both the queued and completed records and require every write to affect one row. On success roll back and release the savepoint, then commit the pending migrations. Any failure rolls back the entire pending group. Synthetic rows, identifiers and results must never become visible to other connections. The real seed still runs separately. These two boundary examples are a smoke test. Test a fresh installation and a populated upgrade for each schema change.
3. **Seed.** In a second transaction insert one stable `installation.store_id`, the `local` project and the pure `probe.increment@1` pin with a canonical payload and SHA-256 verified against `fixtures/seed.json`. A conflicting pin, malformed fixture or partial existing seed fails closed. Repeated seed verifies the complete original installation without replacing missing rows. A crash between transactions leaves a valid migrated store. Repeat init to finish. Never replace a user draft during seed.
4. **Check.** Status verifies the ledger, WAL, pin, local project, 32-hex installation ID, quick_check and foreign_key_check. Check the run, job, ordered events and increment result for consistency in the same snapshot. Serve checks readiness before accepting connections. Missing initialization is an error. Do not silently create an empty project at a different path when reopening.
5. **Exercise.** The first write atomically stores `probe_run`, one `probe_job` and `probe_event(run_id,1)`. A second transaction rechecks the pin, computes one pure local increment, stores the result, appends event 2 and marks the job done. Job identity is run_id. Inject failure between result and event. Reopen to see queued work with no partial value, then complete exactly once. This narrow operation is the only arithmetic performed under the writer lock.

### Migration backlog to implement

Keep old SQL files immutable. Use contiguous names such as `003_definitions.sql`. In the supplied runner use one complete SQL statement per nonempty line with a supported first token, no explicit transaction control, no embedded line breaks and no nontransactional PRAGMAs. Use separate comment lines beginning with two hyphens. Extend the runner under test before introducing multi-statement constructs. The tables below are planned additions. Use the exact semantic fields and uniqueness rules in Execution and Shared. M0 probe tables remain isolated from application records.

| Stage / file | Minimum persistent records | Identity, index and integrity test |
|---|---|---|
| M1 · 003_definitions.sql | grants, draft, component_revision, registry_release, workflow_revision, binding, layout_revision, artifact | Scope all references by project. Compare draft generation on write. Unique immutable revision IDs and exact binding per caller revision and node path. Reopening an old graph resolves identical pins. |
| M1 · 004_runtime.sql | run, command_receipt, invocation, loop_instance, round, round_close, operation, attempt, reservation, value_version, input_binding, event, job, outbox | Unique actor-scoped command key, Round per instance and number, attempt per operation and number, one debit per logical reservation, unique event ID and unique (commit_seq, ordinal) per run. Index due work by state and available time. Store exact inputs and pin set before dispatch. |
| M2 · 005_composition.sql | call_activation, return_seal, return_consumption, fork_activation, join_member, carry_mapping, boundary, wait, inbox, wait_resolution | Unique effective child per scoped call activation, one consumed seal per call, one contribution per activated arm, one durable resolution per wait. Index invocation ancestry, Round and producing event. |
| M3 · 006_debug.sql | debug_plan, breakpoint_hit, assertion_result, pause_gate, effect_intent, effect_receipt, branch_origin, checkpoint | Bind hits to plan, target and phase. Unique effect key and branch request. Guard work with lease generation. Index run, as-of sequence and activation. Reject a stale callback after resume. |
| M4 · 007_domains.sql | source_revision, access_receipt, claim_evidence, review_verdict, plan, patch, measurement, pr_receipt, merge_observation | Bind review to exact revision and digest. Index reverse dependencies. Bind measurements to commit, workload and environment. Reject a stale head or a missing access record. |
| M5 · 008_evaluation.sql | usage, feedback_revision, case_revision, trial, comparison, approval, adoption, verification | Unique charge per reservation and one adoption receipt per scoped intent. Pin expected and actual evidence independently. Stale approval cannot change a head. |
| M6 · validation | No migration solely for a release label. Append a new numbered file if required by an actual schema change. | Upgrade a prior populated store, compare authorized historical values and pins, interrupt a pending migration and verify rollback. |

At M1 record metering observations on individual attempts and the resource ledger. M5 builds reporting and comparisons on those retained facts. M2 must persist a human decision and its original subject before it can unblock work. The M5 approval table is for adoption and promotion, independent of a runtime Wait. M3 adds debugger pauses and effect reconciliation. Preserve the distinction on upgrades.

Keep representations explicit. Store immutable opaque IDs as TEXT, ordinals and event sequence as INTEGER, UTC audit timestamps as ISO 8601 strings and validated JSON in TEXT with a validity check. Use a separate ordered commit sequence for causality. Distinguish absent, null, denied and unavailable. Keep binary or unstructured content as immutable bytes with digest, media type, size and authorization metadata. Stage, verify and atomically rename a blob before the transaction exposes its reference. An orphan can be reclaimed after checking live references and retention leases. A missing referenced blob blocks dependent work.

**Production semantics in the local scheduler.** Claim eligible work and advance its lease token in a short transaction. Perform any model, tool or file operation outside that transaction. On return recheck authorization, operation state, token and exact inputs. Publish the event, value versions, state, job changes, receipts and continuation in one transaction. Deliver side effects through a durable outbox and reconcile a lost reply by stable intent key. Mark unknown external outcomes for reconciliation. Do not repeat an unsafe side effect merely because its lease expired. Use T01–T15 and the failure matrix in Execution for the precise publication sets.

### Back up, restore and diagnose

Stop the server and any writers. Capture code revision, installation ID and migration checksums. In M0 run the following from the app root. Use a new destination on each backup. For M1 onward snapshot the matching private artifact roots and manifest at the same stopped boundary.

```sh
python3 - <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3
from studio.store import DB, status
original = status()
dest = Path("var").resolve() / "backup-001.sqlite3"
dest.parent.mkdir(parents=True, exist_ok=True)
dest.touch(exist_ok=False)
with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as src:
    with closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("Backup integrity check failed")
if status(dest) != original:
    raise RuntimeError("Backup metadata differs from the source")
print("Verified backup", dest, original)
PY
```

On Windows save the Python lines between the delimiters as a temporary script in the app root and run it with the same interpreter. Use only a copy that printed `Verified backup`. If the check fails, keep the failed copy separate for diagnosis and rerun with a new name. Retain the verified backup read-only. Copy it to a fresh private working file, point STUDIO_DB at that copy, restore matching artifacts and start with the corresponding code version. Run status and read the old run before accepting new writes. For an upgrade run migrate, seed and status on the copy, compare old history and switch the configured path only after verification. A rollback restores matching code, database and blobs from the stopped backup. Preserve the failed copy for diagnosis. Never erase the migration ledger, drop a table to pass a test or copy only the live main file while WAL writes are active.

| Symptom | Check and corrective action |
|---|---|
| Python version, JSON or STRICT check fails | Select a compatible Python build. Compare the SQLite version reported by the interpreter. Retest doctor before init. |
| Address in use or HTTP 403 | Use `serve --port 0` and the exact printed 127.0.0.1 origin. Avoid mixing localhost, IPs or ports. |
| Database absent, locked or wrong store | Compare the absolute path and installation ID. Stop duplicate local writers. Check permissions and WAL support. Use a private local path and rerun status. |
| Migration drift, missing seed or failed validation | Restore the original released SQL, inspect the checksum or pin mismatch, correct a new pending step and retry init. Restore a known-good copy for damage. |
| Worker unavailable or lost acknowledgment | Check health and the process log. Read by run ID or reuse the original key with identical inputs. Inspect effect receipts before retrying an external action. |


## 7. Dependency order and exit tests

The handoff includes [Build_Order.json](Build_Order.json) for automatic task selection. Its paths resolve from the handoff root. Module order describes the first integrated contribution within each stage. Later stages extend earlier modules. M6 runs all owners together. Use the following order for merging working capabilities. Individual work cards may start against their double as soon as the shared requests are pinned. A double cannot pass an integration gate. Stage Mx requires all earlier stage exit tests to remain green. Within a stage use the substeps in the order given. Record the build hash, DB version, graph schema, exact commands, input fixture digests, run IDs, expected and actual observations and first mismatch for every exit test.

| Stage | Implement in this order | Demonstrate before promotion |
|---|---|---|
| M0 · Foundation | Generate tree, run doctor, apply 001–002, seed, exercise HTTP, queue, worker and storage. | Cold boot and warm restart retain one request, 7 → 8 and two events. Complete all eight foundation tests. A malformed migration leaves the prior store intact. |
| M1 · First authored run | 11 establishes test harness and IDs. 01 catalog and policy → 04 Data and 02 adapter contracts → 03 Skill packages → 05 leaf Agent → 06 canvas and validator → 07 graph execution with basic 08 events and 10 usage capture. Implement 003–004. | Create a diagram, freeze, run, reload and change a mapping at one site. Demonstrate profile A/B and the arithmetic edit 6 → 7. Reopen arithmetic revision one at 6. Invalid wiring and ungranted Skill access fail before work. |
| M2 · Composition | 05 call bindings → 06 nested editing → 07 Loop, returns, branches, waits, joins and 005 → 08 indexed versions and history. | With goal 70 µs the three-level fixture starts at 100 µs, rejects 99, accepts 76 and completes at 69 in outer Round 2. Isolate sibling bindings. Reject recursion and excess depth. A duplicate child return yields one continuation. |
| M3 · Debug and recover | 07 durable receipts, effect reconciliation and 006 → 08 cursor and lineage → 09 breakpoints, stepping, assertions, replay and forks → 06 in-place controls. | Select outer R6, inner R5, attempt 2 at commit 50. At 76 µs, verify both the accepted 5% gain and the failed 70 µs assertion. Compare with a later carry at 53. Interrupt before and after a transition. Preserve one R7 and no duplicate side effect. |
| M4 · Domain workflows | 02 scripted providers and 03 isolated roles → 07 registry handlers and 007 → 06 importable Wiki and Performance graphs → 08 evidence drill-down. | Run both templates via the same launch API. Revoke one source and invalidate dependent claims. Reject an incorrect patch, require verified merge and reprofile the new baseline before the next selection. |
| M5 · Evaluation and pilot | 10 usage, cases, paired trials, limits and 008 → 11 feedback, approval and release evidence → 01 scoped adoption and rollback → 09 fresh verification. | Complete Pilot-42 plus G1–G6 on one build. Keep two independent clean-store receipts. A failed candidate, stale approval or unknown required result blocks promotion. |
| M6 · Integrated delivery | All owners run the real UI and worker together. Upgrade a populated project. Check historical schema imports, policy changes, recovery, packaging and clean installation. | Cover all 16 conversion cases, 25 integrated cases and applicable inherited suites. Account for all 266 IDs. Keep the three LAB research cases separate. Supply per-case evidence and a verified startup guide for the resulting build. |

### Conversion ownership within the build

Read [Conversion](contracts/Conversion.md). In M1 extend studio/domain/agents.py with the tagged definition, snapshot and public projection. At M2 add one conversion command in studio/services.py, canonical ancestry validation in studio/domain/graph.py, native lowering in studio/runtime/compiler.py and same-canvas interaction in web/agents.js and web/canvas.js. Reuse migrations 003–005 while unreleased. If deployed, append a migration. Add integration, transaction-failure and real editor tests. M3 handles debug target mapping, fences and recovery. M4 and M5 exercise real templates and scoped adoption. M6 requires all conversion checks. Never import the demonstration JSON as a native graph.

### M1 construction details

1. Build the fixture importer and canonical identity resolver first. Load `fixtures/profile/registry-1.json`, `registry-2.json` and the profile-analyst Skill from the handoff. Validate real bytes and record resolved digests. Keep both releases immutable. Add an explicit import action for fixtures. Demo content is never inserted into an author's project by init.
2. Implement shared role and grant evaluation on both load and invocation. A leaf receives one pinned Skill, one approved model profile and only the allowed tools. Authoring access does not imply runtime grants. Add negative tests for copied instructions, injected tool requests, cross-role memory and child delegation. Tool calls must fail outside the effective intersection even if text asks for them. Audit actual bindings and grants. Do not claim to prove the absence of all semantic influence from shared data.
3. Build typed projections for multiple inputs and outputs and an independent Data editor. Save text, records, collections, attachments and optional new fields. A new field remains hidden from an old projection until explicit adoption. Connect Agent outputs through Data nodes. Use separately typed control edges. Preserve named ports, coordinates and layout on reload.
4. Implement schema dispatch and compile to one internal plan. Support the flat schema 4 profile and the schema 2 subset for the author-created CFG-02 count Loop first. Implement its carry, repeat and End rules at M1. Add native typed slots and nested composition at M2. Reject unsupported features with a path and diagnostic until their stage lands. The runtime must interpret validated graph data. Do not key behavior to fixture names, labels or known answers. Carry full commit identities from the first authored run.
5. Follow `fixtures/profile/README.md` to create B through editing A. Compare actual adapter inputs to independently loaded expected files. Exercise CFG-02 with a second graph. A modified repeat edge alone changes 6 to 7. Keep immutable A and B histories. Exercise a failed validation through editor, import and launch. The same defect must report the same stable code.

### M2 through M6 integration details

- **M2.** Load the handoff's `candidate.json`, `round-cycle.json` and `optimize.json` as one dependency graph. Separately add two calls to a shared child and a nested visual Loop. Lower the inner region to a pinned child workflow under Execution §2. Keep the canonical fixture intact. Verify that retries keep the same logical operation and input versions, business repeats create fresh Rounds and a new invocation has its own identities. Test child failure, join completion, denied delegation and a wait that releases the worker.
- **M3.** Build a run that reproduces the nested reference observations using the application scheduler. Verify state, data, computation and control views at the same cut. Cover execution-before and execution-after stops, assertion failure, step into, over and out, Continue and recovery with no extra dispatch. Read-only replay causes zero tool calls. Branch only from a safe cut and record new suffix work. Use the reference database solely as an independent comparison.
- **M4.** Import the two supplied domain graphs. Keep Researcher, Source Reviewer, Writer and Final Reviewer environments separate. For every submitted source capture an independent review of origin, freshness, relevance and contradictions. Require a recorded support decision for every substantive claim. A source defect routes to research and a drafting defect routes to writing. Missing or conflicting evidence blocks release of affected claims and blocks full coverage. On an unresolved exit retain only independently supported claims with valid prerequisites and list the unanswered questions. For performance re-rank bottlenecks after each measured change. Tie root-cause and optimization PRs to exact commits. Use fixture-only PR receipts locally. Enforce correctness, improvement, target and budget termination from the domain contract.
- **M5.** Build the seven-Round fixture through real handlers. Revise one Skill from the R6 observation. Compare control and candidate from the same boundary. Adopt a passing result at one call site after authorized review, verify with a fresh full run and restore it as a new revision while preserving unrelated edits. The 68 µs pilot outcome must have a real invocation trace under the scripted adapter. Isolate the patch-lab simulation.
- **M6.** Test clean checkout and upgrade paths, host restarts, conflicting writes, permission changes after pause, missing pins, rejected schemas, offline dependencies and disabled live integrations. Record the exact scope of each unsupported optional feature. A failed mandatory local test or missing evidence blocks the local release. Separate live-provider verification requires a configured authorized environment and its own evidence.

### Parallel work and evidence

Use the 22 card fixtures for independent contract tests. The following grouping sets the earliest integrated deliverable per card. Revisit each at later cross-module gates. It assigns every card once.

| Stage | Work cards | Integration focus |
|---|---|---|
| M1 | W01–W05, W10, W13, W14 | Canvas, validation, resolution, dispatch, commit, metering, revision and pinned invocation |
| M2 | W06, W07 | Boundary data and authorized history |
| M3 | W08, W09 | Branch planning and isolated workspaces |
| M4 | W15 | Measured external observations |
| M5 | W11, W12, W16–W22 | Feedback, cases, checks, comparison, review, adoption, rollback, verification and release decision |

**Build verification.** From M1 provide a repository-owned `python manage.py verify --stage M1` command with cumulative M0–M6 selection. This is future work. Include unit tests, temporary DB tests and service-level tests, then UI tests in a real browser for interactive gates. Emit a machine-readable report to `var/reports/<build>/<stage>.json`. Include stage, product build, environment, module, case ID, input digests, command, scope, observed result, expected result, evidence location, elapsed time and first divergence. Preserve original receipts. Exit nonzero for a missing, unverified or failed required case. Exercise the same command in CI from a clean checkout. A second job upgrades a populated fixture, then replays under restricted permissions. Disable live credentials in both jobs.

From the handoff directory, `python3 tools/check_pilot.py --template NEW.csv` writes an unfilled pilot template to a new destination. Existing destinations are protected. Record real observations on a separate copy. Use `acceptance/Coverage.csv` to route cases. The categories are 42 pilot, 16 conversion, 25 V11 integration, 180 other inherited and 3 research. The six joint checks are additional. At M5 and M6 fill copies of the evidence templates, retaining original columns and IDs. From `V13`, run `python3 -B tools/check_pilot.py PILOT.csv` on the completed pilot copy and `python3 -B tools/check_conversion.py CONVERSION.csv INTEGRATION.csv` on the two completed M6 copies. Substitute the real paths. The validators check the source scenarios, module ownership and Pilot-42 membership as applicable. Independently examine the linked receipts. Structural validation alone cannot verify the claims. The older V11 integration filename remains stable for existing case tooling.

## 8. Completion contract

Deliver a repository that a new developer can clone and run with only its own README, dependency files, migrations, test inputs and scripts. No sibling handoff or remote Studio is on the product import path. Keep a single start command after setup. Include a database upgrade and recovery demonstration, an editable workflow saved from a blank canvas, an inspectable nested execution, both domain templates, evidence from the required suites and a list of unsupported live integrations. Version document, graph, database and code independently. The supplied foundation has reached only M0. All application stages require implementation and independent verification.

