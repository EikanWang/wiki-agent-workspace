# Architecture and development guide

For people maintaining or extending the code. The behavioural specification is [DESIGN.md](../DESIGN.md); this
page explains how the implementation is laid out and how the pieces talk to each other.

## Repository map

API routes are mounted under `/api/v1` (left out below); `/dev-editor/<id>/…` and the SPA are served at the root.

```
backend/app/
  main.py          FastAPI app factory: migrate the DB, build AppContext (workspaces, providers, jobs, terminals,
                   machines, dev editor / tasks, gh_limits); lifespan: mark interrupted jobs / dev tasks / machine
                   jobs, follow commands still running on machines, reconcile tmux and benchmarks, detect providers,
                   start watchers, the Insights / Radar schedulers and the search index; /auth, /health, /bootstrap,
                   /events (global SSE), /export; security headers (CSP, framing); SPA serving
  backup.py        the /export archive of state_layout.BACKUP: workspace.sqlite3 by VACUUM INTO through a read-only
                   connection (radar.people.scrub_export, then copied again), each Agent Studio store by SQLite's
                   online backup, the folders read file by file; built in a locked export-… folder of <state_dir>,
                   unlinked before it is streamed (nothing holds up the app's writes). restore (cli `restore`,
                   scripts/restore.sh): the app stopped (flock + /proc), the whole archive checked, then each unit
                   swapped in and what it replaced moved to before-restore-…/; clean_state at startup
  state_layout.py  every path the app makes in <state_dir>, with its kind (data / secret / private / feature / cache /
                   work / runtime): what the backup holds and a restore replaces (test_state_layout.py checks the code)
  cli.py           `setup` / `serve` / `print-config` / `doctor` / `restore` entry points (python -m backend.app.cli …)
  doctor.py        `doctor`: checks an installation feature by feature (ok / warn / fail + the fix); changes nothing
  config.py        TOML + env loading, Settings/ProviderConfig dataclasses ([[workspaces]] list), secret generation,
                   default provider detection (opencode → codex → antigravity)
  db.py            SQLite (WAL) engine, serialized writes (RLock), Alembic runner (FK-safe), WAL checkpoint
  models.py        SQLAlchemy models (schema reference: docs/SCHEMA.md)
  auth.py          token login, HttpOnly cookie, HMAC CSRF token, Origin checks, WebSocket auth, gateway mode
  social_login.py  Continue with GitHub (OAuth app) / Google (OpenID Connect): state cookie, server-side code
                   exchange, allow-list (GitHub logins / verified Google emails), then a normal login session
  deps.py          AppContext + dependencies require_auth / require_auth_mutating, which also *scope* the context
                   to one root folder (see "Multi-root scoping"); refuses PR documents to anyone but the hub owner
  workspaces.py    WorkspaceRegistry: one WorkspaceRuntime (DocumentService + LockService + watcher) per root
                   folder; add/remove/rename folders, named workspaces; /workspaces, /fs/dirs (folder picker)
  errors.py        ApiError and the stable error codes; JSON error shape
  events.py        in-process pub/sub (EventBus) feeding SSE
  idempotency.py   ASGI middleware for Idempotency-Key
  kv.py            kv_settings get/put; extra reference folders (context:repo:<o>/<r>, context:ws:<id>,
                   context:chat:<id>:<path>) added to agent prompts (/agent-context)
  ui_state.py      the UI layout per account (kv ui_state:<identity>): folded panels, sizes, layout preferences;
                   GET /ui-state, PUT /ui-state (merge; null removes a key; allowed keys and size bounded),
                   DELETE /ui-state. frontend/src/uiState.ts loads it before the layout renders and mirrors changes

  documents.py     DocumentService (one per root): safe paths, file tree + kinds + Git status, open (all formats),
                   version snapshots, direct editing (conditional save), reading state, review marks, diff,
                   relink, recent, hide/delete history; routes under /files, /documents, /recent, /raw,
                   /html-view (an HTML file in the sandbox of HTML answers), /office
  textmodel.py     markdown-it-py rendering, text/source → code block, .docx → HTML (mammoth), .pptx → HTML
                   (python-pptx: slide sections, nested bullets, tables, inline images, notes), .vsdx → HTML
                   (pages and shape text in reading order), the deterministic text model (mirrors
                   frontend/src/textmodel.ts)
  sheets.py        .xlsx workbooks as plain tables (values only, standard library)
  office.py        OfficeRenderer: Layout view, LibreOffice headless → PDF, content-addressed cache
                   (<state_dir>/renders), parallel limit, timeout, private profiles; /office/render, /office/pdf
  anchors.py       anchor resolution algorithm (attached/moved/ambiguous/orphaned) + offset validation
  annotations.py   ThreadService: threads, messages, retry, reanchor, context relocation; prompt building;
                   /jobs routes (SSE, cancel, permission decisions)
  message_inputs.py the ordered inputs of a discussion message (`items` on thread / message / dev ask / diff
                   comment: Designer's wire shape, checked by studio/mixed_inputs.py): kept as files with the
                   discussion (i-<message>-<nn>.<ext>, order in i-<message>.json), documents in full in the turn's
                   prompt and pictures attached, both named in order; sent again by a retry; listed as `items` of
                   each message (thread_dict, diff comments). The legacy `images` field stays as it was. Also
                   on the to-do, Repo Insights and AI Radar discussion starts. Files are written before the
                   message is committed (removed if it is not); a retry refuses (INPUT_MISSING) when the order
                   list is missing, damaged or does not match the files, or does not match what the message was
                   sent with (kv `message_inputs:<thread>:<message>`, kept with the message: also when the whole
                   folder is gone). Refused: inputs on a deferred Diff comment or a pending review's comments /
                   submission (INPUTS_NOT_DEFERRED) and pictures for OpenCode server mode (IMAGES_UNSUPPORTED, at
                   the request and again in the job). A queued turn whose attachment is gone fails
                   (ATTACHMENT_MISSING) instead of running without it
  html_answers.py  HTML answers, the form next to Markdown. The form of a turn: the request's (body field
                   answer_format on thread / message / retry / dev ask / Insights and Radar discussions, else the
                   older header X-Answer-Format → AppContext.answer_format), which becomes the conversation's
                   (threads.answer_format); else the conversation's; else the account's default (kv
                   answer_format_default:<identity>; GET / PUT /answer-format). PUT /threads/{id}/answer-format: the
                   composer's switch. with_format adds instructions() to the prompt of a turn — the body of
                   agent_skills/html-answers/SKILL.md up to its "Outside Wiki Agent Workspace" section, read when
                   used (an edit counts at once), between a lead and a trailer of the app (a short Markdown summary,
                   then one closing ```waw-html block with a complete self-contained page; short answers stay
                   text); turns whose answer the app parses (pr_review, chat actions, dev handoff) stay Markdown.
                   trim_prior gives later turns the page's text, not its markup. GET
                   /threads/{id}/messages/{id}/pages/{n}[?format=html] serves the page (of the answer, or of its
                   rewrite) composed with the skill's base.css / base.js under its own CSP, to frames only: see
                   Security boundaries
  renderings.py    the per-answer MD | HTML toggle: GET / POST /threads/{id}/messages/{id}/form shows an answer in
                   a form; the first time in the form it was not written in, a one-shot read-only job (kind render,
                   a fresh session of origin render, the thread's root folder as cwd) rewrites it from the message
                   text (rewrite_prompt; to HTML with html_answers.instructions()). message_renderings keeps the
                   rewrite and which form is shown; thread_dict lists them with each answer (forms_of). The message
                   and the conversation's agent session are untouched
  refs.py          links in agent answers: citation_rules (the prompt part of document discussions and chats asking
                   for absolute path + #heading / #page=N / #L10-L20 links) and POST /refs/resolve (target → the
                   open folder's document, else a server file for Local files, else files of that name: the user
                   picks)
  agent_prefs.py   Agent preferences: authenticated /agent-preferences, feature capabilities and layered resolution
                   (global = kv agent_defaults + agent_prefs, feature, project, an existing session's own agent,
                   session, then the request's action; a missing field inherits, "" clears, a model / level only
                   with its provider). AgentPreferences.tsx supplies the account editor, shared action picker and
                   result display.
  agent_dispatch.py  Applies the resolved configuration when a job is queued (context tags _agent_feature,
                   _agent_action, _agent_project, _agent_new, _agent_effective → context agent_config, or
                   _agent_error: the job fails, never another agent): a single turn gets the provider / model /
                   variant for that turn only (another provider: a fresh conversation, the session unchanged) and
                   the instructions appended to the prompt; a system_id runs the job as a team run (team_spec,
                   team_runner) with the team_provider / team_model / team_variant overrides
  agent_actions.py one-shot actions (commit drafts, edit previews, answer rewrites): plan / fresh_session /
                   on_session resolve the action's choice and tag the job; job_config reads what ran
  review_agents.py the agent of reviews, diff reviews, root-cause analyses, review learning and background
                   (priority) turns: resolve + job_context tags for agent_dispatch
  sessions.py      SessionService: app sessions, create/link provider sessions, model/variant, default agent
                   (kv agent_defaults); /agent-sessions, /providers/{p}/models
  skills.py        skills of the connected folders and projects (SKILL.md under .opencode/.claude/.agents/.codex
                   skills): discovered per turn by JobManager (own_skill_folders: `_skill_folders` of the request,
                   cwd, root, `_ref_folders`; skill_folders: those + open and connected folders), added to OpenCode's
                   config (OPENCODE_CONFIG_CONTENT skills.paths) and listed in every prompt. A chat or page's
                   discussions (ThreadService `_skill_choice`, not PR Development / machine agents) gets its own
                   folders' skills, or those chosen: kv skills:<document id> {paths}, GET/PUT /agent-skills; unticked
                   own skills are denied (OpenCode `skill` deny permission on a `run --standalone`, Codex
                   skills.config enabled=false)
  instructions.py  AGENTS.md files and isolated turns. candidates(): the global file (OpenCode's AGENTS.md, else
                   ~/.claude/CLAUDE.md) and a working folder's project files (native, ticked by default), then those of
                   other folders (unticked). JobManager puts the files of `_instructions` first in the prompt
                   (with_instructions: their text on a session's first turn and when their digest changes, kv
                   agents_md_sent:<session>; their paths otherwise). `_isolate` ("instructions": AGENTS.md only;
                   "full": skills too) becomes TurnContext.isolate: OpenCode CLI runs `run --standalone` with
                   OPENCODE_DISABLE_PROJECT_CONFIG, OPENCODE_DISABLE_CLAUDE_CODE(_PROMPT) and OPENCODE_CONFIG_DIR at
                   isolated_config_dir() (symlinks to the global config folder minus AGENTS.md / CLAUDE.md, and
                   skills/ for full); Codex gets codex_args() (project_doc_max_bytes=0; full: skills.config disabling
                   every SKILL.md it would find but .system). limits() names what cannot be turned off (Codex's own
                   AGENTS.md, Antigravity, OpenCode server mode, SSH hosts), sent as a job notice. A chat's / wiki
                   page's choice: kv agents_md:<document id> {files}, GET/PUT /agents-md (ThreadService.
                   instruction_folders: not for PR Development nor agents on a machine), turns get it through
                   ThreadService._instructions_ctx; GET /agents-md-candidates?folder=… for the designer. files_section()
                   renders chosen AGENTS.md texts for a workflow Agent's system message (studio/agentsmd.py,
                   workflows/native/inline.py: a placed Agent's `agentsMd` and the graph's shared files)
  locks.py         LockService (one per root): read-only locks on files/folders; /locks
  previews.py      preview-before-apply in an isolated workspace copy; SHA-checked, lock-checked apply
  diffs.py         DiffService: file/folder diffs vs refs (untracked included), line/range comments → threads,
                   Viewed marks (file_reviews); /diff, /diff/comments, /diff/viewed, /refs
  reviews.py       ReviewService: stash comments, submit once, one triage job (address/reply/skip) → threads; /reviews
  commits.py       CommitService: git status, agent-drafted message, selective commit, push, gh pull request; /git
  gitinfo.py       read-only git helpers (status/branch/commit/show, raw git runner, ref validation)
  blame.py         git blame of one line where the file is (development.targets: this server or a machine), the
                   editor's unsaved text on stdin (`--contents -`); in a Git repository? (rev-parse); for Local files
                   (/local/git, /local/blame) and the PR Development web editor (.../fs/git, .../fs/blame)
  watcher.py       child-process filesystem watcher (one per root) → global events, version recording
  search.py        folder search: /search/names (path words or a glob), /search/content (NDJSON stream of matching
                   lines); Word / PowerPoint / Visio / PDF text cached in TextIndex (<state_dir>/search/index.sqlite3
                   + one text file per file version), filled in the background after startup
  search_extract.py  the extraction worker process (`python -m backend.app.search_extract`, JSON lines on
                   stdin/stdout; pages / slides separated by form feeds)
  uploads.py       uploads from the browser into a folder of the wiki tree, of Local files (server or machine) or of
                   a PR Development worktree: PUT /uploads/file (raw body, temp file then move), POST /uploads/check
                   (which names exist: replace / keep both / skip)

  chats.py         folder chats: the hidden read-only document .waw-chat/<slug>-<id>.md of a folder (stub in
                   snapshots/chats/<folder id>/, never in the wiki) reusing threads, sessions and streaming;
                   /chats list/create/archive/star/rename (documents.hidden; kv chat_about / chat_starred);
                   build_chat_prompt (the conversation so far, locks, reference folders) and the distill (target page
                   .md or .html checked against locks / the folder) and update actions (MessageIn.chat_action); edits
                   are reviewed in the Diff view. A distill into another open wiki folder (MessageIn.target_workspace)
                   runs in a new session of that folder (same provider / model, the whole conversation in the prompt;
                   its locks; the thread keeps the chat's session). The retry of a failed action is that action
                   again (the job's context `_chat_action`), not its message as a question. A chat with scope control_center (kv chat_scope / chat_control) gets read-only
                   app evidence each turn (control_center.py; GET /chats/context)
  control_center.py  that evidence: the live Reviews queue (owner's GitHub sign-in only), recent Repo Insights
                   summaries / reports, the folder's recent agent jobs; framed as untrusted data in the prompt; the
                   chat needs its own app-created session, never shared with another conversation
  local_chat.py    Local chats: a folder chat about a Local files folder / file (kv chat_local:<ws>:<path> = {path,
                   kind, cwd, machine?, wiki?}); the agent works in cwd, on a machine through its own agent CLI over
                   ssh (wiki as a read-only snapshot there); /local/chats
  machine_chat.py  Machine chats (Machines view): a local chat record with {drive: machine, mode: server|machine}
                   listed in kv machine_chats; server mode runs the agent here in <state_dir>/machines/chat/<name>
                   with generated helpers bin/{on,put,get}-<name> (the app's ssh argv, conn.ssh_argv; first on PATH,
                   Codex sandbox gets the network), machine mode reuses local_chat's remote turn; a mode switch starts
                   a new agent session (annotations._session_where); /machines/{name}/chats
  localfs.py       Local files: browse / edit any absolute path of the server user (kv local_roots), or
                   `<machine>:/path` through remotefs; conditional writes (409 FILE_CHANGED), atomic, mode kept;
                   /local/… (/local/html-view: an .html file for the editor's sandboxed Preview)
  remotefs.py      the same operations on a machine: one `sh -c <script> _ <args…>` per command over the shared
                   ssh connection (POSIX tools, GNU find)
  monitor.py       Agents monitor: OpenCode / Codex / Claude Code sessions read from the providers' own stores
                   (opencode export, Codex rollouts, Claude projects/*.jsonl), derived state (needs_input / working /
                   error / stalled / idle), discovery by folder, send (provider CLI on the session), open in
                   terminal, star / label / delete; kv monitor_folders / monitor_sessions / monitor_auto /
                   monitor_labels / monitor_starred; /monitor/…
  monitor_items.py  POST /monitor/session/{provider}/{sid}/send accepts text, ordered items or both. Each item is
                   {name, mediaType, text} or {name, mediaType, data_url}, validated by studio.mixed_inputs.
                   The monitor lists items in order and transfers pictures and oversized documents as files to the
                   session host. MESSAGE_TOO_LONG means the text still exceeds the CLI argument budget.
  monitor_context.py  Agents dashboard: cached local transcript summaries, catch-up since the last visit and UTC
                   daily activity; per-session organization, notes and visit cursors in monitor_meta / monitor_notes /
                   monitor_seen (kv). The monitor uses the same summaries for local and remote sessions.
  monitor_remote.py  the same for folders `<machine>:<path>`: the machine's opencode CLI, and a small Python helper
                   on stdin listing changed Codex / Claude transcripts (one ssh call per machine and refresh)
  dashboard.py     status / health of app sessions (jobs) of chosen folders — /agent-dashboard
  conversations.py every recent agent conversation of the window (discussions, chats, side questions of all parts;
                   no subagents, PR auto-reviews only on request) with its context; rename / pin / archive (kv marks) and
                   delete — /conversations
  workflows/       the workflow engine (docs/WORKFLOWS.md): definition.py (format + validation with field paths),
                   registry.py / fields.py (typed handlers: agent / task / wait / end), engine.py (durable executor:
                   wf_* tables, conditional updates on version, op ids run:loop:iteration:node, retries, waits / events
                   with dedupe, recovery), isolation.py (per-role tool gateway and views), wiki.py / perf.py (the two
                   templates' handlers), fixtures.py (synthetic worlds), live.py (live adapters from [workflows]),
                   routes.py (/workflows API; lifespan start / stop, 30 s tick, merge polling), __main__.py (CLI)
  studio/          Agent Studio (docs/AGENT_STUDIO.md; reuse map docs/studio/ms1/REUSE.md): a thin V15.4 layer over
                   workflows/. store.py (one SQLite file per store, <state>/agent-studio/<store>.sqlite3: WAW's Alembic
                   schema for the reused engine plus the Studio ledger migrations/001-013, STRICT, digest-pinned; status,
                   reset), service.py (principals and grants, request receipts, projects, drafts with generations,
                   immutable revisions and their pins, frozen inputs, capability packs, source collections),
                   mixed_inputs.py (shared image and document validation), message_items.py (freeze ordered
                   MixedMessage items and resolve pictures for live calls in the owning project and run),
                   discussion.py (the Designer's agent discussion: threads whose discuss / propose turns are jobs of
                   the app's agent runner, each with the agent / model / reasoning level chosen for it
                   (SessionService.session_for_model), in the thread's empty scratch folder (the CLI's own
                   behaviour, hostcli.behaviour), a
                   design realised and validated in a rolled-back savepoint and repaired from its diagnostics, Apply
                   against the working copy's digest and the Agent identities the preview saw, replayable),
                   planner.py (New Project / Agent: workspace-level threads with the host's agent CLI, clarifying
                   questions with choices, a plan of a whole project (its workflows and Agents) previewed in a
                   rolled-back savepoint and repaired like Discussion proposals, created as one project with frozen Agents
                   and workflow drafts, replayable),
                   quickagent.py (the Designer's ＋ New Agent and its inspector's Apply: a project Agent, its
                   generated Skill and the shared local Model, or the live host-cli Model the author chose, frozen
                   in one request; marked revision notes, so an author's edits and drafts are never overwritten), machine.py (a workflow's machine assignment, frozen into a run at launch; machine.Remote runs a task's commands on it over development/targets after its env script and records each in machine_call, blocked when it is missing or unreachable; impls/hostcli runs a live turn with the machine's CLI), release.py (a frozen workflow revision and its pinned components → a NativeRegistry release
                   `studio-<sha12>@1`; agent leaves, tool grants, the local artifact resolver; a Wait descriptor's
                   `deadlineBy` names the Number input (or record field) whose absolute deadline native/runtime.register_wait keeps
                   across Rounds), host.py (one
                   workflows.engine.Engine per store: the local model adapter with dispatch/usage records, the audited
                   Toolbox an Agent's provider calls its granted tools through, narrowed by call-site limits, with
                   secret references resolved only at use, IsolatedSink, Artifacts; test faults act only on a provider
                   that is a test double, `impls.is_double`), sources.py (Source components: the folders, local or
                   `<machine>:/path` over ssh, that the core source tools list / read / search live, and which
                   Sources a call sees), agentsmd.py (AGENTS.md components: an Agent's ordered choice of them,
                   the project-wide ones it inherits pinned at freeze as agentsMd.inherited, the preview and the
                   isolation warnings; release.py hands their texts to NativeRole.agents_md, runtime.build_request
                   puts them in the system message and HostAgentModel turns the CLI's own discovery off through
                   `_isolate`), ledger.py (`World.ledger`: the typed read view of the
                   core ledger — launcher, launch inputs, input versions, Wait admissions, an artifact's operation —
                   so a pack never queries core tables), access.py
                   (current-permission checks: host grants and viewers, private Skill markers and their owner,
                   restricted values, hidden definitions and runs, the access side of a binding preview, tool
                   denials at dispatch and per call, the assembled-input record, export filtering), runs.py
                   (launch, events, values, Rounds, Waits and replies, debug plans, boundaries and historical
                   fork; tick() drives runs whose Waits expired; deliver(): the project's admin-only fake-provider
                   inbox, one declared external event per deliveryId through Engine.deliver_event, with the rows it
                   reports added by observations.add_observations in the admitting transaction; a reply never
                   resolves an external-event Wait), debug.py (the debugger: gates via Engine.hold,
                   after-phase rules and crash faults via Engine.on_commit, step into / over / out intents, the
                   run-wide hold, gate commands with receipts and expiry, commit cuts, pins, history, watches,
                   producer chains, selection navigation with a back stack, back to a draft, run comparison over
                   native/service.compare_runs with verdicts and the Round alignment the fork diff reuses),
                   routes_debug.py (its routes, mounted on routes.py), interaction.py + interaction_routes.py (Run Time
                   messages frozen as UserMessage input versions and launched, clarification questions, one admitted
                   answer per question resolved through deliver_event and fenced on revocation / cancel, the
                   transcript at an event cut), usage.py (the per-metric
                   usage projection, visible-text estimates, the launch check of hard limits),
                   compose.py + compose_routes.py (Agent leaf → child workflow,
                   extraction, per-site binding preview / adoption / rollback, call-cycle and depth checks also at
                   launch, library compatibility, export of a project or one revision with its pins, import as a new
                   project or as a draft of a same-store project, import preview; over workflows/agents.py previews),
                   forks.py (historical fork: before / after / inner selection, typed slot / input /
                   simulated observation / one call-site revision overrides, snapshot checks, per-entry blockers,
                   restored flat caller frames, declared dependency versions, one branch per request id, lineage,
                   the not_a_fork check of the branch diff), checks.py (assertion semantics: severity, threshold /
                   evidence / recurrence checks, typed units, skipped sites, operand refs, problems, the summary),
                   observations.py (a project's append-only external observations; a branch's
                   simulated rows), impls/ + catalog/ (capability packs: core, wiki, perf, intake, wikitask, perftask — typed descriptors and
                   their implementations; no graph; impls/hostcli.py is the opt-in live provider provider.host-cli@1,
                   bridged from the engine's worker thread to workflows/native/hostmodel.py on the app loop and
                   refused unless [workflows] live_models and the provider are enabled, at Apply, launch and call; perf reads observations and writes merge_receipt), manifest.py
                   (frozen build / catalog manifests), routes.py
                   (/studio API), data.py (value versions of run inputs, attachments, projection previews, a type's
                   impact and its adoption refused at the port, one collection row exposed through a projection
                   task), catalogview.py (the component library over the store: callers, archive, hidden callers
                   left out; a run's pins resolved exactly or missing_pin, no fallback; the launch check),
                   categories.py (the category each definition is filed under in its project's Library,
                   definition_category; organisation only, no draft or revision written),
                   modelspec.py (a provider's declared model capabilities and a Model's pinned fields: model
                   identifier, modalities, structured output, tool support, limits, connection),
                   editors.py (isolated component checks: Model prompt test, Tool preview / execute
                   into the isolated sink, Policy preview, typed value check; the Skill package drafts of a project
                   on skill_packages.DraftStore and their adoption into a Studio Skill draft), __main__.py (CLI: M0
                   probe, stores, packs, sources, manifest), remote.py (the CLI's
                   --server mode: store administration through the running server's routes).
                   Task Forces: force_routes.py (project endpoints), force_catalog.py (templates, pools, pins),
                   force_resources.py (role defaults, template and slot overrides), force_resource_context.py
                   (resource descriptions for planning, machine choice and scoped Source text for a run),
                   force_ideas.py (versioned conversations, saved task graphs and atomic launch),
                   force_idea_agent.py (discussion via the Project Agent CLI outside the store write lock,
                   bounded reply repair and scheduler validation),
                   force_starter.py (example components), force_flow.py (team stages and plan validation),
                   force_stage.py (stage gates and rework), force_schedule.py (task graph and assignments),
                   force_manager.py (planning, updates and worker input), force_runtime.py (mission transactions,
                   independent drivers and restart reconciliation), force_runner.py (workspace and normal Studio
                   launches), force_insights.py (history and project guidance). An assignment is linked to its run
                   in the run_meta transaction. A mission stores a snapshot independent of the editable catalog.
  improve.py       Validate & Improve (/improve): improve_targets.py connects project workflows, Task Forces and
                   versioned workflows to the same case library and improvement loop. improve_store.py persists
                   discussions, cases, sessions, results and candidate definitions. improve_agent.py builds the CLI
                   requests; improve_eval.py checks acceptance criteria. improve_sessions.py drives baseline runs,
                   improvement rounds, final checks and scheduling. Applying a candidate is a separate user action.
  engineering.py   Engineering (/engineering, the GitHub owner only): repositories, their synced GitHub backlog and
                   your own tasks, run by Agent Force teams up to a merged pull request. engineering_queue.py keeps
                   the queue (engineering_repos / engineering_items), the scheduler pass (sync, mission inspection,
                   PR checks, mode-gated automation, dependency / conflict-aware dispatch) and restart recovery;
                   engineering_force.py (missions on a Task Force, ENGINEERING_TEAMS.md) and engineering_github.py
                   (issues, publication, checks and merge through gh, ENGINEERING_GITHUB.md) are its adapters;
                   engineering_triage.py suggests priority, duplicates and dependencies for selected items, and
                   engineering_usage.py measures a mission's tokens (ENGINEERING_USAGE.md). The design is
                   ENGINEERING.md. See ENGINEERING_QUEUE.md
  agent_systems.py Agent systems: teams of agents designed in the UI (roles, instructions, provider / model, skills,
                   machine, web search / read only / approval) linked by delegate / handoff / review; a node can be a
                   module (type "module", system_id of another saved system, optional max_turns) that works as one
                   agent — validate() refuses modules containing each other and nesting over MAX_DEPTH (6), delete
                   refuses a system used as a module; kv agent_systems, agent_system_runs, agent_system_run:<id>. A
                   run snapshots the module tree (each module node gets "system") and is an asyncio task
                   (Orchestrator): a Scope per level (path `build/test`), enter() sends a module's work to its
                   system's entry, whose links include the module box's (outer targets named `../id`); one hidden
                   session per agent per module instance (keyed by path, origin agentsys), one run-wide turn budget
                   plus per-module caps, parallel delegations stop their siblings when one fails, approval gates per
                   step (run.waitings), a `must_delegate` agent's final answer given without delegating sent back once
                   (NUDGE, step kind nudge); in a discussion's run an agent that may delegate gets TEAM_TAIL with the
                   question (written for one agent answering alone), and in the run of a chat's side question
                   (run.discussion.side) the agent given the question gets SIDE_TEAM_TAIL and delegates before it
                   answers like a `must_delegate` agent; turns via JobManager (kind agentsys, `_cwd` the run's shared folder,
                   `_skill_list` = only the agent's skills), routes read from a ```waw-route block and checked
                   against the links; an agent on an SSH machine works as a server-mode machine chat (on-<name>
                   helpers); runs alive at a restart show as interrupted — /agent-systems, /agent-runs.
                   A discussion answered by a system (model_choice.agent_system; wiki discussions, folder chats and
                   Local / machine chats, annotations._check_system_here — in a Local / machine chat every agent must
                   work on the chat's machine): answer() starts a run whose task is the discussion's prompt
                   (run.discussion, title, attachments; DISCUSSION_TAIL tells whoever gives the final answer to follow
                   the request's form) under a relay job (JobManager.enqueue_external, kind agentsys-answer: no CLI,
                   no session lock) that emits `agent_system` {system_id, name, run_id}, the run's progress as a
                   replaced delta after each change (_LISTENERS) and the result as its text; cancelling the job
                   cancels the run. kv agent_system_thread:<thread> {system_id, run_id}: the discussion's next question
                   goes to that system, in a run resumed from the last one (its folder and the sessions whose agent
                   CLI still matches); another agent answering removes it. A discussion's run has `workdir`
                   {path, machine, remote, wiki} (annotations._chat_workdir; None for a Control Center chat): its
                   agents' `_cwd` is the wiki (`wiki`: a wiki discussion or folder chat; an agent on a machine keeps
                   the run folder there) or the Local / machine chat's folder (a machine agent's drive cwd too), with
                   the run folder in `_writable`, and that folder's AGENTS.md files are an agent's default ones
                   (Orchestrator.agents_md); when the chat's agent runs on the machine (remote), the agents keep the
                   run folder and are told the folder there, reached through their helpers. A resumed run whose
                   folder on this server differs from the earlier run's starts new agent sessions.
                   Designer helpers: PUT /agent-systems/<id>/name (rename only, from the side list's ✎); the skills
                   offered (/agent-systems-options: the app's own skills in <state>/agent-systems/skills/<name>/
                   SKILL.md, flagged own; also open_folders (suggested as skill folders), ticked (the skills ticked in
                   the saved systems, named wherever they come from) and isolation (instructions.limits per CLI));
                   POST /agent-system-skills makes one
                   (name a-z0-9-, one-line description, file 0600; refused if the name is taken), GET/PUT
                   /agent-system-skills/file reads / saves an offered SKILL.md only over the sha256 it was read as
                   (skills.write_skill_file, shared with review_skills), or a skill of a saved agent's reference
                   folder, of a saved agent's skill folder, or ticked for a saved agent. An agent's `skill_folders`
                   (absolute folders on this server, checked like references, or on a machine) are listed with the same route and their
                   skills ticked by the UI when added. Its `agents_md` (absolute paths of existing .md files,
                   instructions.check_files; null: Orchestrator.agents_md defaults to the global file and, in a chat
                   folder's run, that folder's project files) goes to each turn as `_instructions`, with
                   `_isolate: "full"`. An agent's `references` (absolute folders, checked in validate: existing ones for an agent
                   on this server, a machine agent's are on that machine) are named in its brief as read-only
                   background (REFERENCE FOLDERS) and given to its turns as `_ref_folders`; their skills
                   (reference_skills: SKILL_DIRS at any depth, the folder's own SKILL.md and those of its
                   sub-folders) are listed by GET /agent-systems-reference-skills?folder=… for that agent's skills list
                   only, unticked. Only `_skill_list` (the ticked skills) reaches an agent: JobManager._with_skills
                   adds no skills of its own to a turn that has it, reference folders or not.
                   Files on a machine (remote_files.py): skill folders, `skills` and `agents_md` entries may be
                   `<machine>:/path` (checked for their form only; a reference folder is always on the agent's
                   machine). The designer's browser (FolderPicker with a machine switch and a file mode; /fs/dirs and
                   /machines/<name>/fs/dirs with files=true) picks them; /agent-systems-reference-skills,
                   /agents-md-candidates and GET /agent-systems-skill-files (one SKILL.md's name and description) read
                   them over ssh, one sh script per machine. A run starts with Orchestrator._copy_remote: one tar per
                   machine (Target.spawn_argv, raw bytes, capped) of the files given, then each skill's folder, extracted
                   with tarfile's "data" filter into <run folder>/.remote/<machine>/<path>; Orchestrator.copies maps
                   each entry to its copy (agents_md(), _skills() — the brief names "this run's copy of …"), and what
                   could not be copied goes to run.notices while the run goes on

  gh_limits.py     every GitHub API call (REST, GraphQL, `gh pr …`) goes through run_gh: per-resource buckets from
                   GitHub's headers, shared with other processes of the same login (locked JSON file), priorities
                   (critical / interactive / background), throttling, retries, GH_RATE_LIMITED; see
                   GITHUB_RATE_LIMITS.md
  gh_queue.py      durable queue of long GitHub work (kv github_pending_ops): resumers registered per kind, resumed
                   after a restart (at most MAX_RESUMES times)
  github_hub.py    PR Review hub. Owner gate (GitHub sign-in = the server's gh account). Review queue: paginated
                   GraphQL searches (40 PRs/page; smaller on GitHub 502), partial results (SAML-protected PRs),
                   stale-while-revalidate (last list kept in kv github_review_queue:<owner>), plus watched repos'
                   open PRs and codeowned PRs; /github/hub, /github/reviews
                   · a PR (/github/pr/{owner}/{repo}/{n}: GraphQL details + REST files, 60 s in-process cache) is
                   written as a Markdown copy to snapshots/github/ and discussed as the hidden read-only document
                   .waw-github/<owner>/<repo>/<n>.md of the repo's wiki (github_repo_wikis)
                   · review comments: GET pulls/{n}/comments, drafts in github_pr_drafts, one POST pulls/{n}/reviews
                   (with commit_id of the diff shown) on Finish review, replies via comments/{id}/replies
                   · the Overview (GitHub's Conversation tab): GET .../comments runs PrThreads (all review threads)
                   and PrConversation — one query: timelineItems(first: 30) + timelineItems(last: 60) of the shown
                   item types (comments, reviews with their line comments, commits, pushes, labels, requests,
                   references, …; not Mentioned / Subscribed), assignees, milestone, closingIssuesReferences,
                   participants, your pending review (cost 1 point also on big PyTorch PRs). timeline_item /
                   group_timeline normalise it (consecutive commits = "added N commits"; one person's label /
                   request / assignment changes within 10 min = one line); a {kind: "more"} item carries the
                   cursors of the hidden middle, read 60 at a time by GET .../timeline?after=&before= (Load
                   more…). `conversation` (reviews and comments only) is kept for older readers
                   (discussion_markdown, participants). PR details add avatars, mergeStateStatus, the commit count
                   and the checks' counts by state (merge box)
                   · preferences (kv github_hub_prefs: hidden / watched repos, priority requesters, deferred and
                   hidden PRs, codeowned …), the requester of each review request (timeline
                   REVIEW_REQUESTED_EVENT; Meta by profile company)
                   · approval news: each queue PR carries your reviews (reviews(author: me)), headRefOid and recent
                   reviews, comments and review-request events; an APPROVED verdict with the same head commit and
                   no later human (non-bot, not you) review/comment or re-request is left out (prefs.show_approved
                   lists it)
                   · where you stand (todo / news / quiet): after your latest review or comment, new commits or a
                   re-request are news at once; people's later reviews / comments are news only when they address
                   you — a follow-up GraphQL query (AddressedToYou, batches of 10 PRs, only for those PRs) reads
                   their text for replies in your review threads, @mentions and quotes of your text; answers kept in
                   kv github:addressed:<owner> while the PR is unchanged; unreadable = news
                   · Copilot: each queue PR counts Copilot's reviews (reviews(author: copilot-pull-request-reviewer[bot])
                   { totalCount }); for those it reviewed a follow-up query (CopilotThreads, batches of 10) reads the
                   first comment of each review thread: an unresolved one (outdated too) by Copilot starting with
                   [P0] / [P1] or containing "Must fix:" makes the PR copilot_blocked (kv github:copilot:<owner>, reused
                   while the PR is unchanged, a blocked one re-read after 30 min; the PR tab's threads update it; unreadable =
                   not blocked); the UI keeps those PRs apart ("Waiting for the author (Copilot)") and out of the badge
                   · /contributors: PR author + commit authors / co-authors (GraphQL, no email scope) with a
                   guessed affiliation; details=true adds REST /users/{login} (public email), cached 1 h
                   · /mentions: PR participants (kept per PR in memory), then GraphQL mentionableUsers(query)
                   (cached 10 min); /reviewer-candidates (suggestedReviewers + assignableUsers(query)), /reviewers
                   (REST POST / DELETE pulls/{n}/requested_reviewers); /ci-failures: check-runs of the head commit,
                   failing GitHub Actions jobs' logs saved to snapshots/github/<o>/<r>/<n>.ci/ (excerpt = output
                   before the ##[error] marks); /definition (code_nav.py); /cache (github_cache.py)
                   · GET /github/search (the search box of Reviews and PR Development): one GraphQL search of pull
                   requests and issues (kind=all|pr|issue, state=open|closed|all; is:pr / is:issue in the text
                   decides); a PR as in the queue (with its level), an issue as issue_watch.classify gives it
                   (any_issue: also one that is not listed), without a level
                   · agent review: a thread created with pr_review=true gets numbered diffs and the ```waw-review
                   contract in its prompt (annotations.build_pr_prompt); the run is recorded in kv
                   agent_review:<repo>#<n> and, once its message completes, GET .../comments turns the block into
                   github_pr_drafts (origin=agent, decision=proposed; lines checked against the diff, else file
                   comments) and replaces the JSON in the message by a note; Finish review publishes only
                   decision=accepted drafts and deletes discarded ones
  github_cache.py  PR Review's local cache (<state_dir>/github-cache or ⚙ → Cache; kv github_cache_settings): parts
                   pr / comments / people per PR, issue per issue (atomic JSON, 0700/0600) and files by commit. Only
                   a tab's first load (cached=true) reads it; the same fetch runs right after in the background and
                   a `github_cache` event (opaque token) tells the tab when it changed; never loaded into _pr_cache
                   (actions use in-process data); actions mark it stale; each part is saved with the version of its
                   shape (VERSIONS, meta.json "versions"): a copy of another version is not used (fetched again);
                   prefetch from the review list (≥1000 calls left), off in tests unless gh_cache_prefetch
  gh_monitors.py   Reviews → Monitors: saved GitHub search rules per repository (kv github_monitors), new / updated
                   since last seen; independent of the review queue; /github/monitors…
  codeowned.py     open PRs touching files you own in CODEOWNERS (last matching rule wins; teams not expanded), for
                   the repos of your review list whose CODEOWNERS names you; incremental background scans, progress
                   saved per page, full rescan on CODEOWNERS / login change and weekly (kv codeowned:<repo>,
                   codeowned_repos)
  maintainers.py   who maintains a repository (PyTorch persons_of_interest.md, CODEOWNERS, your "core
                   maintainers"), refreshed daily in the background (kv review_maintainers); used by review priority
  review_priority.py  PR Review priority: levels (with descriptions), hard rules, set-by-hand levels, migration of
                   the older ★ / Meta / people settings; final level = hand, else the more urgent of hard rules
                   and agent, else default. The agent: queue of new / changed PRs (fingerprint), ≤2 at a time,
                   small diff (≤12k chars) read in full, else per-file summaries (≤25k chars per turn, parts,
                   60 files, cache by patch hash in kv pr_file_summaries) then a decision turn; results in kv
                   pr_priority_results; read-only turns in <state_dir>/priority-work, sessions origin "priority"
  batch_review.py  agent review of several PRs at once: POST /github/batch-review {prs:[{repo,number}], question?,
                   workspace_id?} queues them in memory (duplicates, PRs already queued or with a running agent
                   review are skipped and reported); CONCURRENCY=2 workers each load the PR like its tab
                   (get_pull_request, cached=true), set the repository's wiki to the request's (X-Workspace) when it
                   has none, open .waw-github/<o>/<r>/<n>.md there and create the whole-document pr_review thread
                   (ThreadService.create_thread → register_agent_review), then keep the slot until the job ends
                   (≤ JOB_SLOT_SECONDS). POST /github/batch-review/cancel drops PRs not started; GET /github/reviews
                   reports batch_review {queued, running, failed, auto}; automatic reviews (auto_review.py) use the same
                   queue and workers (their GitHub calls at background priority)
  auto_review.py   automatic agent reviews (prefs.auto_review; on by default; with a fake GitHub only when
                   ctx.extra["gh_auto_review"] says so): after each refresh of the review queue (github_hub._fetch; also when
                   the setting is saved) PRs of the list you have not reviewed and the agent never did, and PRs with new
                   commits since your review at a head the agent has not reviewed, go to batch_review's queue (drafts,
                   Copilot-blocked PRs per settings; closed, busy, your own PRs skipped; at most per_hour per hour; the wiki
                   of the repository, else the one most repositories use); kv github_auto_review:<owner> (heads queued, the
                   hour's starts, the latest pass, a log); GET /github/reviews reports auto_review
  issue_watch.py   Reviews → Issues (prefs.issue_watch): open issues of the configured repositories found by GraphQL
                   searches (XPU labels, XPU repositories, XPU keywords in title/body, RFCs, mentions, assignee) run in a
                   background task at BACKGROUND priority (≤ every REFRESH_SECONDS, started by github_hub._fetch /
                   GET /github/reviews / a settings change); classify() keeps XPU issues and XPU-related RFCs / issues of
                   yours, matching the body after strip_noise() (collect_env output); kv github_issue_watch:<owner>;
                   levels via github_hub.with_level with a per-tier default. Root-cause analyses go through
                   batch_review's queue (kind "issue": fetch_issue, a read-only discussion of .waw-github/<o>/<r>/issue-<n>.md,
                   annotations.build_issue_prompt); kv github_issue_analysis (latest per issue) and github_issue_auto:<owner>
                   (automatic ones, per_hour). POST /github/issue/{o}/{r}/{n}/analyze; GET /github/reviews reports issues.
                   With a fake GitHub: searches only with ctx.extra["gh_issue_watch"], automatic analyses only with
                   ctx.extra["gh_issue_analysis"]
  review_learning.py  the agent's PR reviews improve from what you do with them; /review-learning/…
                   Capture (review_cases): Finish review records each decided agent suggestion (applied / edited —
                   the agent's text kept in github_pr_drafts.original_body — / discarded with discard_reason) and
                   your own comments on a PR the agent reviewed (missed, unless within 3 lines of a suggestion);
                   deleting a suggestion is discarding it; GET .../comments records threads other reviewers started
                   after the run where the agent said nothing (once per comment, ≤20 per PR, no bots).
                   Distil: after a published review (or Learn now) one read-only turn per repository — the app's
                   agent (review_priority.run_turn) or the Repo Insights endpoint (insights.llm.complete) — answers
                   {"changes": [add | revise | confirm | contradict | classify]} (prompt WAW-REVIEW-LEARNING); new lessons and
                   revisions are proposed, contradicted active ones flagged; a lesson with the same text as a
                   rejected one is dropped (the prompt lists the rejected ones). Each repository is distilled on its
                   own (a bad answer keeps its cases, reported in review_learning_state.errors); cases recorded
                   during a run get another pass when it ends; "running" is an in-process lock, never stored.
                   Learning steps inside core requests (publish, comments, delete) go through safely(): logged,
                   never an error.
                   Enforcement: the owner approves a classification (prompt, lint, test or CI). For an active,
                   repository-specific automation candidate a read-only model turn drafts a check and examples.
                   Deployment happens outside the learning service. The owner records evidence of warning mode
                   before blocking; reporting false positives returns a blocking lesson to warning mode.
                   Inject: review_context() skips blocking lessons and puts the active lessons of the repository and of "*" whose path globs
                   match the PR's changed files, examples of what you did (discarded with reason, edited, your own
                   missed points, applied — never other reviewers' text: that only reaches the distiller) and the
                   track record per severity (from min_cases on) into the agent review's prompt
                   (<<<REVIEW_LEARNING>>>); the run records the lessons it used.
                   Teach: a lesson from one comment, active at once (WAW-REVIEW-TEACH words it).
                   Settings in kv review_learning, last run in review_learning_state
  review_skills.py  the skills an agent PR review of a repository gets (jobs.skill_folders of its wiki root and
                   connected checkout; GET /github/review-skills, review-related flagged, git-tracked noted) and
                   editing one (GET/PUT /github/review-skills/file: only SKILL.md files some review gets, a PUT
                   names the sha256 it replaces and keeps the frontmatter, skills.write_skill_file; answers with
                   the list again)
  evidence.py      evidence-linked findings: validation of the structured review (`waw-review` object) and the
                   implementation handoff (`waw-handoff`), review rounds keyed by stable finding ids (new / resolved
                   / changed / outstanding), handoff storage and binding to commits, the prompt parts for both entry
                   points, source at a cited commit (local checkout → file cache → GitHub contents API), comment
                   styles (kv comment_styles, comment_style_default). Decisions: docs/EVIDENCE_DECISIONS.md
  local_repos.py   a repository ↔ local git checkout (kv local_repo:<repo>): PR head fetched as refs/waw/pr/<n>
                   (git fetch <remote|URL> pull/<n>/head, never checked out), optional base update (fetch to
                   refs/waw/base/<b>; ff-only merge when on <b> and clean); its prompt text goes first in the PR's
                   reference context (kv.extra_context); change summaries: rolling day/week/month/quarter/year
                   windows of the default branch's git log (subjects, per-area file counts) → a folder chat in the
                   repo's wiki (/github/repo-summary, ThreadCreateIn.chat_brief)
  code_nav.py      go to definition in a PR's diff: git grep with per-language definition patterns in the connected
                   checkout at refs/waw/pr/<n>, else only the PR's changed files; ranked (same file, nearby, tests
                   last)

  agent_skills/evidence-handoff/SKILL.md  the shared skill of the review and implementation agents (inlined into
                   their prompts)
  agent_skills/html-answers/  the skill of HTML answers (SKILL.md, inlined into HTML-mode prompts) with base.css /
                   base.js, the stylesheet and helpers every page gets (html_answers.py); copied into an agent's
                   skills folder it works outside the app (pages as files)

  agents/
    base.py        adapter contract (AgentAdapter: capabilities / list_sessions / create_session / resume_turn /
                   list_models / variants / default_model / session_exists; TurnHandle: events / cancel /
                   respond_permission), event types, SubprocessTurn, agent env (env_script), API key pool (key_files
                   + key_switch_command, with app additions and removals in kv agent_key_files, or env_script as a list:
                   is_key_failure / switch_key / find_working_key / key_status, used by jobs.py on a failed turn and by
                   /agent-keys, /agent-keys/use|add|pool|remove|check|reset|auto-switch; kv agent_key_auto_switch
                   persists the preference, last switch results and provider rejections stay in memory)
    opencode.py    OpenCode CLI adapter (JSON lines; v1 / v2 argv by `opencode --version`; prompt on argv, stdin
                   when long) and server adapter (HTTP + SSE); --model provider/model#variant
    codex.py       Codex `exec --json` adapter (new + resume, prompt on stdin), session listing from $CODEX_HOME;
                   -m / effort
    antigravity.py Google Antigravity `agy` print mode (stream-json in/out, prompt on stdin, --conversation to
                   resume, --mode plan for read-only turns); sessions from $ANTIGRAVITY_HOME
                   conversation_summaries.db
    registry.py    ProviderRegistry: builds adapters from config, caches capabilities, default provider / model
    jobs.py        JobManager: per-session serialization, event persistence (seq), SSE replay, cancel,
                   permission relay, lock-aware turns (per session's root; read-only: Codex sandbox, Antigravity
                   plan mode), skills, turns on machines, interrupted-on-restart/shutdown; external jobs
                   (enqueue_external: work done elsewhere — an agent system's run answering a discussion — reported
                   through emit(), stopped through its cancel callback, no session lock)
  terminal/
    tmux.py        app-owned tmux server (socket name kept in <state_dir>/tmux-socket, generated tmux.conf)
    pty.py         PTY wrapper around `tmux attach` with asyncio reader/writer, resize
    manager.py     terminal tabs CRUD, reconcile on startup, history snapshot, WebSocket relay; machine terminals
                   through machines/rtmux.py
  development/     PR Development (DESIGN: agent-native development workspaces)
    targets.py     where a workspace runs: LocalTarget, SshTarget (machines.conn argv + `sh -c '<shlex-quoted
                   script>'`, <work_dir>/bin first on PATH, optional env file), RemoteExec (agent CLI turns on the
                   host: SubprocessTurn wraps the argv)
    service.py     DevService: worktrees (new branch: `worktree add -b`; PR: fetch `pull/<n>/head` → refs/waw/pr/<n>,
                   branch waw/pr-<n>, push target = the PR head branch / fork), detected C++/Python settings, git
                   status / diff / commit / push (refs/waw/pushed/<branch>), `gh pr create`, `gh pr checks`;
                   clone_url: cloned once into <state_dir>/dev/src or <work_dir>/src (per-destination lock, fetched
                   on reuse)
    editor.py      EditorManager: one code-server per workspace on a 0600 Unix socket (`--auth none`, own config,
                   user-data, extensions and shared-data dirs), generated .code-workspace (worktree + read-only wiki,
                   clangd / Python settings, build/test tasks, debug configs), the integration extension packaged as
                   a .vsix from vscode-extension/waw-dev, Open VSX language extensions; SSH: `-L` editor socket,
                   `-R` app socket for the extension
    proxy.py       /dev-editor/<id>/… HTTP + WebSocket relay to the socket (login cookie required and stripped,
                   same-origin Origin for writes/WebSockets, X-Frame-Options SAMEORIGIN, own CSP kept)
    agent.py       prompts grounded in the whole reference wiki (local folder or read-only snapshot on the host),
                   editor context (file, selection, diagnostics, unsaved buffers, failed task output), task kinds
    tasks.py       TaskRunner: build / test / custom runs (`sh -c` in the worktree), log files, cancel. On a machine
                   with tmux: a `wawrun-<id8>` session there writing <work_dir>/runs/<id>/{log,pid,rc}; followed over
                   ssh into the local log (again after a dropped connection, resumed after a restart), cancel kills
                   the process group. Else `ssh -tt` (interrupted on restart)
    files.py       the web editor's file access on the host: list, read, conditional write (sha256), create, rename,
                   delete, stat (follow agent edits), search (git grep / grep); wiki root read-only; no `..`, no
                   .git, no writes through symlinks leaving the worktree
    lsp.py         /dev/workspaces/<id>/lsp/<lang> WebSocket ↔ a language server on the host (clangd; basedpyright /
                   pyright / pylsp) in the worktree; one WS message = one LSP message (Content-Length framing added)
    nav.py         go to definition / find references without a language server (git grep + per-language patterns,
                   Bazel labels, relative paths); a language server's answers win; .../nav/definition|references
    uml.py         UML class diagram of a class (members, bases, derived classes, users) from git grep + a brace /
                   indentation scanner; .../uml
    graphs.py      the other diagrams (calls, deps, op: PyTorch-style operator path, impact of the changes), same
                   approach and node / edge shape; .../graph
    completion.py  AI inline completion via an OpenAI-compatible /chat/completions endpoint (cached, cleaned)
    routes.py      /dev/… API (also: code-anchored discussions → thread target_json {kind: "code"}, skills, worktree
                   terminals: tmux sessions, in the host's own app tmux on SSH hosts, ids in kv dev_terminals:<id>);
                   /dev/ext/<id>/… for the extension (Bearer token handed to its editor process)
  machines/        Machines: SSH hosts worked on like the server itself, and the bastions they are reached through
    conn.py        ssh argv per host: allowlisted options, ControlMaster per hop (<state_dir>/ssh/cm, short-path
                   fallback in the temp dir; ControlPath=none for -L/-R/-D/-W), bastion chains as nested app-built
                   ProxyCommand `ssh … -W %h:%p` (% escaped per level), strict host keys from
                   <state_dir>/ssh/known_hosts
    registry.py    MachineRegistry: `machines` table (config hosts mirrored, `ui` ones defined there) →
                   DevSettings.ui_hosts (DevSettings.host() merges both, config wins), validation, in-use checks,
                   machine_changed events
    health.py      hop-by-hop check (each bastion, then the machine through them), ssh errors classified
    hostkeys.py    `ssh -G` resolve, ssh-keyscan (from the last bastion when behind one), SHA256 fingerprints, trust
                   into the app's known_hosts of the keys the user was shown (kept 10 min, else scanned again); only
                   ed25519/ecdsa/rsa are scanned — few unauthenticated connections (OpenSSH PerSourcePenalties)
    probe.py       one sh script on stdin: OS, CPU, memory, disk, sudo, package manager, tools, GPUs (nvidia-smi,
                   xpu-smi, rocm-smi, lspci)
    keys.py        ~/.ssh keys (list, ed25519 generation), ssh-copy-id in an app terminal (password typed there only)
    envfwd.py      what a machine gets from this server (opt-in: env_script variables, proxy, CA bundle): a 0600
                   <work_dir>/run/env-*.sh written over stdin, sourced and deleted by the command (never on argv);
                   masking of forwarded values in logs (held back at a chunk end that may start one)
    jobs.py        MachineJobs: one app-driven job per machine (`machine_jobs`, log in <state_dir>/machines/logs),
                   cancel, interrupted at restart, machine_job events
    bootstrap.py   Set up: probe, system packages (password-less sudo), tools from GitHub releases (or
                   [development] release_base) into <work_dir>/tools + bin (fallback: this server downloads into
                   <state_dir>/cache/tools and streams over ssh), opencode settings without secrets →
                   <work_dir>/opencode
    recipes.py     setup recipes (`machine_recipes`, per machine `machine_recipe_state`): run in order by a `setup`
                   job (check → skip, first failure stops), scripts in <work_dir>/recipes; env_out sourced between
                   two `env -0` dumps, the difference → export lines → <work_dir>/env.sh, which targets.path_prefix
                   sources for every command there; import from *.sh header comments; outdated = version_ok ≠
                   content hash
    bench.py       benchmarks: definitions (`.waw/bench.toml` in the worktree wins by name over `bench_defs`), a run
                   = a dev task of kind `bench` running a generated script (setup cached per commit + changes in the
                   worktree's git dir, warmups, repeats; A/B: two worktrees, A B / B A alternating) whose output
                   parts are marked `@@waw-bench begin|end`; TaskRunner.finish_hooks parse the log into `bench_runs`
                   (samples, median/mean/stdev). Locks in memory (whole machine, or GPUs), restored at startup;
                   builds/tests refuse while a benchmark holds the machine. Compare: change % vs max(threshold,
                   2·stdev)
    bench_routes.py  /dev/workspaces/{id}/bench/{defs,run,ab}, /bench/defs…, /bench/runs… (export csv|json,
                   cancel, explain → an agent turn of kind `perf`), /bench/compare?b=&a=
    routes.py      /machines…, /ssh-keys, /recipes…; POST /machines/{m}/setup (tools + recipes), GET
                   /machines/{m}/fs/dirs (folder picker over ssh); terminals on a machine (also POST /terminals
                   {machine}); this server's last probe in kv machine_local
    rtmux.py       RemoteTmux: the app's own tmux server on a machine (`-L <socket>-r`, config under work_dir,
                   adapted to its tmux version, 2.1+); terminals attach with `ssh -tt … tmux attach`; no tmux → ssh
                   login in this server's tmux
  insights/        Repo Insights (/insights/…): summaries of GitHub repositories' issues / PRs per day, commits, RFCs,
                   XPU highlights and reports of any period; files under settings data_dir (default
                   <state_dir>/insights; layout in insights/__init__.py)
    settings.py    kv insights_settings; secrets (API key, mail lists) in <state_dir>/insights-secrets.json (0600)
    github.py      issues / PRs active in a period, kept as local copies (items/…; a past day is never refetched)
    commits.py     a period's commit history: the connected checkout or an app-owned blobless clone
    llm.py         model requests: an OpenAI-compatible endpoint (default DeepSeek) or the app's agents, per task;
                   long material split into parts, answers kept until whole
    agents.py      who answers a task on the app's agent: agent preferences "analysis" (started by hand, may be a
                   team) or "background" (the schedule, one agent) under the task's and the run's own choice; an
                   endpoint task keeps its endpoint; records each task's configuration (j["agent_configs"])
    prompts.py     the prompts (wording of the existing summaries kept; "🆕" marks what is new)
    registry.py    the term registry of a repository and the model check of what is new (repeat, duplicate,
                   extension, new)
    pipeline.py    the work as jobs with progress: daily summaries, highlights, reports (weekly blocks, commits,
                   RFCs); durable through gh_queue
    store.py       summary / highlight / report files, indexed by their first line
    scheduler.py   daily runs and scheduled reports per repository (off by default), missed days caught up,
                   retries (kv insights_runs, insights_report_runs, insights_failed_runs)
    chat.py        trend chats: folder chats of the primary wiki folder marked with a repository (kv chat_trend:…,
                   insights_chats:<repo>, insights_disc…); the agent works in data_dir
    routes.py      /insights/…
  radar/           AI Radar (/radar/…): papers, models, datasets, tools, blogs and community items, a daily digest
                   of what is new, reports of any period, topic trends, chats; files under settings data_dir
                   (default <state_dir>/radar; layout in radar/__init__.py)
    settings.py    kv radar_settings (sources, interests, schedule); model endpoint and key are Repo Insights'
    sources.py     fetching each source (httpx for the web, the app's gh GraphQL for GitHub)
    store.py       items per day, seen ids, digests; your marks (kv radar_marks, radar_source_state)
    digest.py      fetch all sources, write the day's digest (judged against every earlier day), topic trends
    news.py        what is new, judged as Repo Insights does (term registry, "🆕" / "➕" marks)
    reports.py     reports of a week / month / quarter / year or any dates (kv radar_read_new)
    reader.py      items opened in the reader: a copy in snapshots/radar/ as the read-only document .waw-radar/<name>
    scheduler.py   daily fetch + digest and scheduled reports (off by default; kv radar_runs)
    chat.py        radar chats (kv chat_radar:…, radar_chats); the agent works in data_dir
    people.py      People: the owner's private monitoring of people — GitHub activity (gh GraphQL), feeds and pages
                   of their other profiles; kv radar_people, radar_people_state, radar_people_marks; items in
                   <state_dir>/radar-people/<id>.json (outside data_dir and snapshots); private discussion chats
                   (kv chat_private:…, read only by their owner via chats.can_read_chat; answered by a single agent,
                   SINGLE_AGENT); private_files / scrub_export keep it all out of the backup
    routes.py      /radar/… (/radar/people… behind github_hub.require_owner, like PR Review)
  todos.py         the to-do list (/todos/…): new things of Repo Insights / AI Radar (or your own) to follow up
                   (table todos); its discussions (kv insights_disc:@todos:todo:<id>); GitHub issues (one at a
                   time per to-do: a claim in issue_claim; an outcome GitHub did not make clear — GH_UNCERTAIN, a lost
                   answer, a stale claim — keeps issue_attempt: "uncertain" until the user links a candidate
                   (/issue-check), explicitly retries, or forgets the attempt) and
                   assignee suggestions behind github_hub.require_owner;
                   /todos/summary for the overdue badge
backend/migrations/   Alembic env + versions 0001 … 0027 (one hand-written file per schema change)
vscode-extension/waw-dev/  the editor's integration extension (plain JS, no build step): Agent commands, quick fix,
                   inline completion provider, status bar; talks to /dev/ext/<id>/… with its token
frontend/src/
  main.tsx         entry point
  App.tsx          state container: auth, active folder, document, threads, sessions, terminals, jobs, prefs, Recent,
                   the activity views
  api.ts           fetch wrapper (CSRF + X-Workspace headers, error shape), types,
                   SSE subscriptions (an EventSource gets only the types it listens to: GLOBAL_TYPES / JOB_TYPES,
                   kept equal to what the server sends by tests/backend/test_event_contract.py)
  markdown.ts      markdown-it + DOMPurify, GitHub slugs, link rewriting (#frag, page.md#frag, images → /raw)
  textmodel.ts     DOM text model, selection → anchor, offsets ↔ DOM Range, client-side resolution
  answerFormat.ts  the form of answers (markdown | html): the account's default (useAccountAnswerFormat, the
                   account menu) and useConversationFormat (a thread's form, changed on the server at once; a new
                   conversation's, sent as answer_format with its first message)
  persist.ts       small UI state kept in localStorage (`waw.keep.*`)
  uiState.ts       the layout keys (`waw.pane.*`, `waw.prefs`, fold / size `waw.keep.*`, list folds) kept for the
                   account on the server: loaded before App renders (main.tsx; again after a sign-in), written
                   through uiSet (localStorage + a debounced PUT /ui-state, sent with keepalive on pagehide)
  clipboard.ts, diffCopy.tsx, findText.ts, search.ts, linkHighlight.ts, viewSync.ts, localPath.ts, upload.ts,
  ghRefresh.ts, insightsUnread.ts, sounds.ts, time.ts   clipboard writes, copying diff lines, find in document,
                   search helpers, link highlight, Office Layout ↔ Text position, `<machine>:/path` paths, uploads,
                   GitHub auto-refresh intervals, Insights badges, attention sounds, UTC+8 times
  components/
    shell          Layout (prefs `waw.prefs`, resizer, appearance), Split, ActivityOrder, AccountMenu,
                   WorkspaceMenu (named workspaces), Login, Confirm, Icons, FileIcon, RefreshButton, TabCloseMenu,
                   ImageLightbox, CopyLink, keys.ts (composer keys)
    wiki           FileTree (multi-root), AddFolderDialog, FolderPicker, FolderSearch, DocTabs (open documents),
                   RecentList, ContextFolders, SkillsChip, UploadButton / UploadHost
    reading        Reader (render/highlights/selection popover/reading position/fragments/Read-Discuss), PdfView
                   (PDF.js: PDFs and Office Layout view — text layer, page/area asks), OfficeView, SheetView,
                   MarkdownView, MermaidBlocks, FindBar, Editor (in-browser editing), PreviewDialog, Refs
    discussions    DiscussionPanel (Individual/Flat + useJobStream), MentionTextarea, Pictures, SelectionAsk,
                   HtmlAnswer (AgentAnswer: an answer as Markdown + its pages in sandboxed frames;
                   HtmlFileView: an .html file of the wiki in the same frame; AnswerFormatSwitch: a composer's
                   conversation form); MessageView's per-answer MD | HTML toggle
                   (useAnswerForms: a rewrite streamed while it runs), SessionPicker, SessionOptions, ModelPicker, ModelChoice,
                   AgentDefaultsDialog, ChatsPage, ChatView, WikiFolderPicker (the
                   folder of a distilled page, in any open wiki folder)
    diff / git     DiffReview (unified/split, ranges, inline threads, review tray), DiffView, CommitPanel
    PR Review      ReviewsPanel, PrView, PrConversation (the Overview as GitHub's Conversation tab: timeline,
                   merge box, comment box, side column; Octicons), PrDiff, DefinitionPeek, AgentFindings, DeferMenu,
                   MonitorsPanel, ReviewPriority, ReviewLearning, ReviewSkills, CommentStyles, LocalRepo, GhUser
                   (+ GhAvatar), GithubRate, GithubSearch (GET /github/search: pull requests and issues; the box
                   of ReviewsPanel and of DevPanel, each giving its own row for a pull request)
    PR Development DevPanel, MyPrs, DevSetupDialog, DevView, DevTabs, DevAgentPanel, DevChanges, DevTerminal,
                   DevPrState, DevBench; webide/ (the web editor: WebIde workbench — explorer, search, problems,
                   tabs, quick open, status bar — around a trimmed Monaco build (monaco.ts), languages.ts, lsp.ts:
                   LSP client → Monaco providers, blame.ts: Git: Blame Current Line (also used by LocalEditor),
                   FileViewer, MarkdownPreview, UmlDiagram, GraphView,
                   SequenceView; lazy-loaded)
    Local files    LocalPanel, LocalEditor, LocalChat
    agent studio   AgentStudio's section picker separates Projects from four shared sections.
                   SharedResources hosts WorkflowsList/WorkflowView, SkillPackagesList/SkillPackageEditor and
                   LibraryView on their default host APIs. Studio handles package links while active; the workflow
                   list handles composition links even when folded. WorkflowLeave consults the mounted editor
                   before replacing a workflow. Package guards and unsaved
                   operations are keyed by API base to isolate project and host edits.
                   Teams mounts AgentSystemsPanel and AgentSystemView, including Runs, outside the project/store
                   boundary. Teams uses /agent-systems and /agent-runs. Studio keeps a selected run ID
                   across workspace switches; remounting reads the live run and its system snapshot. Discussion
                   links open the exact team run in Studio. Run submission drains pending edits, blocks on
                   rejected saves and queues one launch while the request is pending. App's
                   TeamSession orders writes and waits before reopening; editor cleanup queues pending changes
                   and rejected edits stay in memory for correction in the same tab. Projects and the open shared
                   workflow stay mounted across switches; hidden canvases receive shown=false.
                   Projects (store/project picker and Settings independent of the sidebar,
                   Designer and Library workspaces kept mounted; Library's Components editor and Catalog work even
                   without a workflow), agentStudioApi (store-scoped /studio calls,
                   `X-Studio-Token`, request ids); the workflow canvas is NativeCanvas through the CanvasApi context
                   (canvasApi.ts: the Workflows API by default, the Studio store's drafts and palette here, the palette
                   with the Agent revisions the graph pins, `registry(release, pins)`; its
                   optional openSkill opens Open bound Skill's Skill in the Studio side panel, and a source without the
                   library and without openSkill offers no Open bound Skill);
                   studio/: StudioDesigner (the workflow workspace: design / run bars, definitions, the canvas kept
                   mounted, and a resizable side panel beside it with tabs for the canvas's inspector (NativeCanvas's
                   `side` prop portals it there), Diagnostics, Runs & history, Interact, Discussion (StudioDiscussion:
                   DiscussionPanel's MessageView, ModelChoice, useJobStream),
                   StudioDebugPanes for a selected run and contextual component editors; Edit child / Open child
                   open a child workflow's own Designer in a tab of the root Designer; every tab stays mounted,
                   shares the root's side panel state, and draws the tab strip and its caller bar at the top
                   of its canvas column),
                   StudioProjectAgent (New Project / Agent, with AgentCliChoice for the planning CLI),
                   StudioDefinitions (the Library's project definitions by kind or category, a category
                   filter and filing a definition under a category),
                   StudioEditors (one form per component kind; ModelChoice / ModelPicker through their `source` prop),
                   TypeEditor, StudioData (the data inspector: DataEditor's ValueEditor on value versions, attachments,
                   projection preview, type impact, row exposure), StudioCatalog (Library.tsx's LibraryView through
                   its apiBase / headers / features / onOpenCaller props in Library; RunPins in run details),
                   SkillEditor (SkillPackageEditor with apiBase on the store's package drafts), StudioRuns (launch,
                   history, current run, event log, waits and forks), common,
                   StudioComposition + compositionApi (convert, extract, per-site binding and project transfer,
                   mounted by StudioDesigner's inspector and AgentStudio's component list)
                   StudioInteractionPanel + studioInteractionApi (the Run Time message composer, transcript and
                   clarification answers over /studio/.../messages, questions, answers, transcript; the Interact tab
                   of StudioDesigner's side panel)
    other views    Machines, TerminalPanel (xterm.js), TerminalsPanel, AgentMonitor, Insights,
                   InsightsDiscussions, TrendChat, Radar; AgentDashboard (not imported by any view at present)
tests/backend/     pytest: real Git + tmux, fake providers and tools (tests/fakes/: fake-opencode, fake-codex,
                   fake-agy, fake-claude, fake-code-server, fake-lsp, fake-ssh, fake-ssh-copy-id, fake-ssh-keyscan,
                   nonet)
tests/frontend/    Playwright specs + start_server.py (spawns a backend with a temp workspace and fake agents)
tests/acceptance/  scripted / real-agent acceptance runs
scripts/           install.sh, setup.sh, start.sh, service.sh, doctor.sh, test.sh, agent-worktree.sh (+ agent-env.sh)
docs/              USER_GUIDE, DEPLOYMENT, AGENT_DEPLOYMENT, CONFIGURATION, OPERATIONS, GITHUB_RATE_LIMITS,
                   EVIDENCE_DECISIONS, SCHEMA, ARCHITECTURE (this file)
```

### GitHub access

Every GitHub API call goes through `backend/app/gh_limits.py` (rate limits, retries, shared quota, status); long GitHub work is kept in `backend/app/gh_queue.py` and resumed after restarts. See [GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md).

## Runtime picture

```
Browser (React, xterm.js) ──HTTP/JSON──► FastAPI (uvicorn, one process, asyncio)
   │  SSE /events, /jobs/{id}/events     │   ├─ SQLite (WAL) via SQLAlchemy, writes serialized
   │  WebSocket /terminals/{id}/ws       │   ├─ EventBus → SSE subscribers
   │  X-Workspace: <root id>             │   ├─ WorkspaceRegistry → per root: DocumentService, LockService, watcher process
   └─────────────────────────────────────┘   ├─ JobManager → adapter subprocess (opencode/codex/agy) in the session's root,
                                             │               over ssh on a machine, or HTTP to opencode serve
                                             ├─ PTY → `tmux -L <socket> attach` → user's shell/agents (survive the server)
                                             ├─ git / gh subprocesses (diff, commit, push, pull request; gh via gh_limits)
                                             ├─ ssh (machines: ControlMaster per hop), code-server per dev workspace
                                             └─ LibreOffice (Layout view), search_extract workers
```

### Multi-root scoping

The window can hold several root folders. `WorkspaceRegistry` keeps one `WorkspaceRuntime` per open folder
(`DocumentService`, `LockService`, `WorkspaceWatcher`) and the `workspaces` table records every folder ever opened.
Every per-wiki row (documents, sessions, locks, reviews, file_reviews) carries `workspace_id`.

Named workspaces (`named_workspaces`, VS Code-style) are named sets of folders; one is current and decides which
runtimes the registry holds. `WorkspaceRegistry.switch()` keeps the runtimes of folders both workspaces share (no
watcher re-registration for big trees), stops the others, starts the new ones, saves the folder list, rewires the
process-wide defaults (`on_switch`: primary folder for jobs and terminals) and publishes `named_workspace_changed`;
browsers reload. Terminal tabs carry `named_workspace_id` and are listed per workspace (`NULL` = Default). Document
tabs live in the browser per workspace (`localStorage` `waw.docTabs.<id>`).

Each `WorkspaceWatcher` runs `watchfiles` in a spawned child process and streams batches over a pipe. The server reads
the raw descriptor itself (`_FrameReader` decodes the `multiprocessing` wire format), because uvloop (uvicorn's
default loop) makes the descriptor non-blocking and `Connection.recv()` would fail on a partly arrived batch. If the
child dies or the pipe breaks, the watcher restarts it with backoff (2, 4, 8… s, at most 5 times in a row) and, once
it is ready, publishes `tree_changed` so clients pick up what changed in the gap. A child that reports its own error
(e.g. inotify watch limit) is not restarted; its message is shown instead.

`tree_changed` from the watcher carries `dirs`: the folders whose listing changed (omitted above 200 → reload all).
The FileTree requests only *visible* folders (root and every parent expanded and listed), parents before children,
at most 4 at a time with a 20 s timeout. Refreshes never overlap: requests made during one are merged into the next,
and watcher events are folded for 1 s, then only the changed folders and their parents are reloaded. Expanded
folders are remembered in `localStorage`; ones that vanished are forgotten when their parent is listed or on 404.

`require_auth` / `require_auth_mutating` return a *scoped copy* of `AppContext` (`deps.scoped`) whose `documents`,
`locks`, `watcher`, `workspace_id` and `workspace_root` belong to one root. The root is chosen as:

1. the root of the object the URL addresses (`doc_id`, `thread_id`, `preview_id`, `review_id`, `comment_id`,
   `session_id`) — so a document can never be read through another root's path;
2. otherwise the `X-Workspace` header (sent by `api.ts` on every call) or `?workspace=` (images, PDFs);
3. otherwise the primary root (`[workspace] root`).

`DocumentService.current_content` additionally refuses (`WRONG_WORKSPACE`) to read a document of another root, and
`JobManager` runs each turn in the root of its session's workspace with that root's locks. Route code keeps using
`ctx.documents` / `ctx.locks` unchanged — scoping is entirely in the dependency.

### A discussion turn, end to end

1. Reader builds the text model from the sanitized DOM, converts the selection to `{quote, prefix, suffix, start,
   end, heading}` and `POST /documents/{id}/threads` with the document's `version_sha256`.
2. `ThreadService.create_thread` re-reads the file, rejects on hash mismatch (409 `DOCUMENT_VERSION_CONFLICT`),
   validates the anchor against the server-side text model (400 `INVALID_ANCHOR`), picks the session
   (explicit → document default → new default via `default_provider`), writes thread + user message + empty agent
   message, and enqueues a job with the built prompt. When the message's own agent choice, or (for a new session) the
   feature's / project's preference, names an agent or model, the session is one running the effective
   configuration (`_agent_session`: the base session when it already matches, else a new one); the thread keeps it,
   so follow-ups continue with that choice. The job is tagged with the agent preferences of its feature and the
   request's own choice; `agent_dispatch.prepare` resolves them once, at queue time (`agent_prefs.resolve`), into the
   job's `agent_config`. A choice naming another provider than the session's runs that turn only, in a fresh
   conversation of that provider; a team (`system_id`) answers through a team run instead (annotations.py with
   `team_spec`), with the team overrides applied to its agents.
3. `JobManager._run` waits for the session lock (a team job and a job whose preferences failed to resolve skip it: a
   team runs its own sessions), emits `queued/waiting/running`, calls
   `adapter.resume_turn()`, and translates adapter events into persisted `job_events` (`started` binds the native
   session id; `delta`; `tool_activity`; `permission_request`; final `completed|failed|cancelled`). The agent
   message content/status is updated at the end (`_finish`).
4. The browser subscribes to `GET /jobs/{id}/events?after=N`; stored events are replayed, then live ones are
   streamed; a reconnect resumes from the last `seq`.
   In HTML mode the answer ends with a ```` ```waw-html ```` block. It is stored as written; `HtmlAnswer.tsx`
   (`AgentAnswer`, used by `MessageView`) shows the text before it as Markdown, "Writing the page…" while it
   streams, and, once the message is completed, the page in a sandboxed frame on the page route. Switching an
   answer's own MD | HTML toggle to the other form starts a `render` job (renderings.py) whose events stream the
   same way; its result is kept in `message_renderings`, never in the message.
5. If the agent edited the file, the watcher records a new `document_versions` row, publishes `file_changed`, and
   the UI shows the banner / diff; anchors are re-resolved on the next `GET /documents/{id}/threads`.

Folder chats, Local chats, PR discussions (`.waw-github/…`), PR Development (`.waw-dev/…`) and radar items
(`.waw-radar/…`) use the same path: each is a (hidden) document with threads, messages and jobs.

### Text model and anchors

Both sides implement the same rules (DESIGN §10): concatenate text nodes; one `\n` between block elements; `<br>`
= one `\n` (not doubled with a following serialized newline); CRLF→LF; whitespace-only text nodes directly inside
block containers are ignored. Offsets are UTF-16 code units. `backend/app/textmodel.py` renders with
markdown-it-py (`commonmark` + table + strikethrough, `html: false`), the browser with markdown-it with identical
options; `tests/backend/test_anchors.py` and the Playwright suite exercise cross-block selections. Heading ids use
GitHub's slug algorithm on both sides so wiki links resolve.

### Terminals

One tmux session per tab on the app's own socket. Each browser connection spawns `tmux attach` in a PTY; input
is base64 raw bytes (`onData` UTF-8, `onBinary` low-8-bit), output is raw bytes written to xterm.js. Closing the
socket terminates only the attach client. `TerminalManager.reconcile()` re-matches DB tabs with live tmux
sessions at startup. `window-size latest` makes the most recently active client control the size. A tab on a
machine (`terminals.machine`) lives in that machine's own app tmux and is attached with `ssh -tt … tmux attach`.

Copy: tmux owns the mouse, so a drag selects in tmux copy mode; on release tmux emits OSC 52 (`set-clipboard on`),
which TerminalPanel's `registerOscHandler(52)` decodes and writes to the clipboard (`frontend/src/clipboard.ts`:
Clipboard API in secure contexts, `execCommand("copy")` otherwise). Shift+drag forces an xterm.js selection,
copied on release or with Ctrl+Shift+C. OSC 52 queries are ignored, so programs can never read the clipboard.

### Security boundaries

- Auth: `require_auth` (reads) and `require_auth_mutating` (Origin + CSRF) dependencies; WebSocket requires the
  cookie, `waw-csrf.<token>` subprotocol and Origin. Gateway mode only trusts `trusted_proxies`. PR documents and
  discussions, and the Reviews source of Control Center chats, are refused to any login but the hub owner's
  GitHub sign-in.
- Logins: there is one principal, the server's Linux account. Every login (the access token, each allowed GitHub or
  Google account) has its full rights through terminals, Local files and the agents, so the per-login checks
  (`_guard_pull_requests` / `require_owner` for pull requests and Reviews, `guard_chat_request` for Control Center
  chats and People discussions, `is_hub_owner` for AI Radar's People) filter what the app shows to a login; they are
  not a boundary between logins. The docs tell owners to allow only accounts they would give a shell.
- Paths: `DocumentService.resolve()` normalizes, rejects `..`, and refuses symlinks escaping the root; writes go
  through `write_atomic` (temp file + rename, mode preserved). Local files deliberately reach any path the server
  user can (the same rights as its terminal).
- Rendering: DOMPurify profile forbids scripts/styles/forms/svg/math/event handlers; links limited to
  http(s)/mailto/relative; images served through `/raw` with sniffing disabled. Pages other than `/api/` get the
  app CSP (`script-src 'self'`, `frame-ancestors 'none'`); only `/raw` and `/office/pdf` may be framed (same origin).
- Processes: argument arrays only; prompts via argv (OpenCode; stdin when long) or stdin (Codex, Antigravity), never
  a shell string. On a machine each command is one app-built `sh -c` script with quoted arguments; forwarded
  secrets go through a 0600 file written over stdin, never argv.
- HTML answers: a page an agent wrote is untrusted (the agent may have read hostile text) and never enters the
  app's DOM. It is served by its own route with `Content-Security-Policy: sandbox allow-scripts allow-forms;
  default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; …; form-action
  'none'; frame-ancestors 'self'` and shown in an `<iframe sandbox>` with the same list. Without
  `allow-same-origin` the page has an opaque origin: no cookie, no storage, no access to the app's window, no API.
  The rule is that the page can make no request to a URL it chooses, since that would be a way to send out what
  it holds: `default-src 'none'` covers what it loads (images, fonts, scripts, fetch) and `form-action` its forms;
  no `allow-popups` / `allow-downloads` / `allow-top-navigation` covers windows, downloads and the app's own
  window; the app's `frame-src 'self'` covers the frame navigating itself. For that last reason the route answers
  403 `PAGE_NOT_FRAMED` when `Sec-Fetch-Dest` says the request is not for a frame (a tab of its own has no
  `frame-src` over it), and the app offers Expand (an overlay) instead of "open in a new tab". The frame talks to
  the app with `postMessage` only, accepted from the card's own frame windows: `height` (clamped), `open` (a file
  link, passed to the same resolver as a Markdown link), `link` (a web link: the app shows its URL, the user opens
  it), `prompt` (a text put in the reply box; the user sends it, never the page) and `select` (the text the user
  selected and its box; the card re-sends it as the DOM event `waw-page-select`, which `SelectionAsk` turns into
  "Ask about this" like a selection in a Markdown answer). `srcdoc` / blob URLs are not
  used: they inherit the app's CSP, which forbids inline scripts. A downloaded page is an ordinary file outside
  this boundary (it carries the loading rules as a `<meta>` CSP). A page of an answer's rewrite in the other form
  (`?format=html`, renderings.py) is served by the same route under the same rules. Pinned by
  `tests/backend/test_html_answers.py`, `tests/backend/test_renderings.py` and `tests/frontend/html_answers.spec.ts`.
  An `.html` / `.htm` file of a wiki folder (e.g. a chat distilled into an HTML page) is shown the same way in the
  reader's Rendered view (`HtmlFileView`): `GET /html-view?path=` (documents.py) serves the file through
  `compose()` with the same CSP and the same frame-only rule; `open` with a relative link opens that file of the
  folder, `prompt` only copies the text. The Source view is the file as text (selection, discussions, editing).
  An `.html` / `.htm` file in Local files (server or machine) opens in the same `HtmlFileView` in the editor's
  Preview (its Source is the Monaco tab): `GET /local/html-view?path=` (localfs.py) serves the saved file through
  `compose()` with the same CSP and frame-only rule. Local pages are untrusted, so the frame gets fewer powers
  (`resolveLocal`): `link` is shown as for answers; `open` is resolved only to a file in the page's folder or below
  it (no absolute paths or schemes; `..` is resolved and rejected once it would climb above that folder) and shown for the user to click — the page never opens a file by itself;
  `prompt`, `select` and `height` are ignored. Closing an HTML tab forgets its Source choice (Markdown keeps it). `/local/raw` still serves HTML as an attachment, never as a page.

## Development workflow

```bash
scripts/setup.sh --workspace /path/to/wiki          # once
scripts/start.sh                                     # backend on :8765 serving frontend/dist
cd frontend && npm run dev                           # Vite dev server on :5173 proxying /api to :8765 (HMR)
scripts/doctor.sh                                    # what is installed / missing, and how to fix it
```
Log in on the Vite URL with the same token (Origin check accepts the request Host, so `localhost:5173` works
because the proxy keeps `Host`).

Tests:

```bash
scripts/test.sh                      # backend (pytest-xdist; extra arguments go to pytest; ~1 min on 48 workers)
scripts/test.sh --e2e                # + Playwright in parallel shards (needs `npx playwright install chromium` once)
scripts/test.sh --e2e-only --shards 1   # the browser suite on one server (port 8799), as `npx playwright test`
scripts/test.sh -j 1 -k terminal     # one process (-j N: N pytest workers)
scripts/test.sh tests/backend/test_docs.py
cd frontend && npx playwright test -g "Recent"
```
Backend tests build a temp Git workspace, point the providers at `tests/fakes/fake-*` (controlled with prompt
directives like `[[fail:msg]]`, `[[sleep:N]]`, `[[edit:path:::old:::new]]`, `[[auth]]`, `[[busy]]`), and use the
real tmux. `tests/fakes/nogh/gh` comes first on their `PATH`: a `gh` that is not signed in, so no test reaches the
real GitHub CLI of the account. `tests/frontend/start_server.py` does the same for the browser suite on port 8799.

`scripts/test.sh` runs pytest on `-j` workers (default `$WAW_TEST_JOBS`, else the CPU count up to 48) with
`--dist worksteal`. Each run gets a `TMPDIR` of its own (pytest's `tmp_path`, the e2e servers' folders, the SSH
control-socket fallback folders): removed after a passing run, kept and named after a failure. Tests must not
depend on each other or on the machine's processes (for example, look only at the agent processes started with the
test's own `FAKE_AGENT_STATE`).

With `--e2e`, `tests/frontend/shards.py` splits the specs into `--shards` groups (default `$WAW_E2E_SHARDS`, else
CPUs / 4; never more than the groups there are to run). Each group runs `npx playwright test` against its own e2e server on a free port from
`$WAW_E2E_PORT_BASE` (default 18800) and with its own Playwright transform cache. A spec is never split, except
`app.spec.ts` (serial: its tests use what earlier ones made) at its `// e2e shard split` comments, each before a
test that passes on a fresh server. Groups are balanced by the durations of the last run
(`test-results/e2e-durations.json`). Logs, JSON reports and failure artifacts go to `test-results/e2e/shard-N/`.
After the run, every test of `npx playwright test --list` must appear in exactly one shard's report, so a filter
that matches nothing, or a shard that repeats others' tests, fails the run. In a container, allow enough processes (`podman run --pids-limit`, 2048 by default):
`git grep` starts a thread per CPU, and a failed fork shows up as a flaky browser test.

Lint/type checks used in review: `.venv/bin/ruff check --select F,E9 backend tests` and
`cd frontend && npx tsc --noEmit -p tsconfig.json --noUnusedLocals --noUnusedParameters`.

`.github/workflows/ci.yml` runs both, `npm run build` and `scripts/test.sh` on every push to `main` and every pull
request, installed as `scripts/setup.sh` does (`requirements.lock`, then the package without dependencies). The
browser suite (`scripts/test.sh --e2e-only`) runs there nightly and on demand (*Run workflow*); a failed run keeps
its reports as the `e2e-results` artifact.

### Checking test independence

Run `scripts/check-test-isolation.sh [base-ref]` after building the UI. The default base is the agent worktree's
base or `main`. The check compares the working tree with the merge base, including untracked tests. GitHub Actions
runs it on pull requests. To enforce the result at merge time, require the `isolation` job in the branch rules.

For changed backend test modules it runs edited pytest cases (including each parameter) alone, then runs the
modules sequentially and repeats their cases in a reproducibly shuffled order with one and two workers. For changed Playwright
specs it runs the files together, then each edited case on a fresh server twice, concurrently in opposite orders.
Playwright edits from a case declaration up to the next declaration count toward that case. Existing serial cases
may need their setup extracted when edited. Changes confined to shared helpers are outside automatic case
selection: run affected consumers individually as well as the normal suites. These checks sample schedules;
review resource ownership and teardown even when they pass.

### Several agents at once

Each task gets its own Git worktree, so agents never edit the same files on disk or share a running server:

```bash
scripts/agent-worktree.sh new editor-undo    # worktree + branch agent/editor-undo from main, .venv, build, config
scripts/agent-worktree.sh list               # branch, port, running?, uncommitted files, commits ahead / behind
scripts/agent-worktree.sh rm editor-undo     # stop its server and tmux, remove it (and the branch once merged)
```
A worktree lives in `<main checkout>-agents/NAME` and has a state dir of its own (`~/.local/share/waw-agents/NAME`:
config, database, tmux socket, a scratch Git wiki unless `--workspace` is given), a port from 8801 up and a block of
browser-test ports (`.env.agent`, see [CONFIGURATION.md](CONFIGURATION.md#environment-variables)). Picking the port
and creating the worktree happen under a lock, so agents starting together never get the same port. `new` does not
print the access token; `token NAME` does, for the human.

Landing a branch: the agent rebases on the base branch and runs the tests and checks in its worktree. Branches are
then merged one at a time, and the others rebase onto the result. Schema changes clash between branches (each adds
"the next" migration): run one at a time, or renumber the second migration when rebasing.

### Adding a root-scoped feature

Use `ctx.documents`, `ctx.locks`, `ctx.workspace_id` and `ctx.workspace_root` from the injected context (never the
unscoped `request.app.state.ctx`), store `workspace_id` on new per-wiki rows, and if the route addresses an object
by id add that id to `WorkspaceRegistry._workspace_of_object` so the object decides the root.

### Changing the schema

1. Edit `backend/app/models.py`.
2. Add the next migration in `backend/migrations/versions/` (hand-written, `NNNN_<name>.py` with
   `revision = "NNNN_<name>"` and `down_revision` = the previous head; `batch_alter_table` for SQLite). It runs at
   the next startup (`Database.migrate`: foreign keys off during the upgrade, `foreign_key_check` after);
   `tests/backend/test_migrations.py` upgrades a populated database from `0001_initial`.
3. Update `docs/SCHEMA.md` — `tests/backend/test_schema_doc.py` fails on undocumented tables/columns.

### Adding a provider

Implement `AgentAdapter` (`agents/base.py`): `capabilities()`, `list_sessions()`, `create_session()`,
`resume_turn()` returning a `TurnHandle` whose `events()` yields `started/delta/tool_activity/permission_request/
completed/failed/cancelled` (subprocess CLIs: subclass `SubprocessTurn`); optionally `list_models()`, `variants()`,
`default_model()`, `session_exists()`. Then:

- build it in `ProviderRegistry.__init__` (`agents/registry.py`);
- add the name to the provider loops of `config.py` (`load_settings`, `detect_default_provider`; `[agents.<name>]`
  → `ProviderConfig`), `cli.py` (setup detection) and `doctor.py`, and document the section in
  [CONFIGURATION.md](CONFIGURATION.md);
- decide how a read-only turn runs (the `_read_only` turn context in `agents/jobs.py`) and which executable a machine runs
  (`development/targets.py`);
- offer it in the UI (`SessionPicker.tsx`, `ModelPicker.tsx`);
- add a fake executable under `tests/fakes/` and wire it into `tests/backend/conftest.py` and
  `tests/frontend/start_server.py`, so the behaviour is testable without credentials.

### Frontend conventions

English UI strings inline; preferences in `localStorage` (`waw.prefs`), with the layout keys mirrored to the
account on the server (`uiState.ts`: write them with `uiSet`, list a new key in its `isSynced` and in
`backend/app/ui_state.py`); server state is the source of truth for
everything that must survive a device change (reading position, open discussion, sessions). Components receive
data and callbacks from `App.tsx`; there is no global store. All user-facing errors come from the API's
`{error:{code,message}}` shape and are shown next to the action that failed, never as silent failures.
