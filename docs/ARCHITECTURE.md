# Architecture and development guide

For people maintaining or extending the code. The behavioural specification is [DESIGN.md](../DESIGN.md); this
page explains how the implementation is laid out and how the pieces talk to each other.

## Repository map

```
backend/app/
  main.py          FastAPI app factory, lifespan (migrate DB, mark interrupted jobs, reconcile tmux, detect
                   providers, start watchers), /auth, /bootstrap, /events (global SSE), /export, SPA serving
  cli.py           `setup` / `serve` / `print-config` entry points (python -m backend.app.cli …)
  config.py        TOML + env loading, Settings/ProviderConfig dataclasses ([[workspaces]] list), secret generation
  db.py            SQLite (WAL) engine, serialized writes (RLock), Alembic runner (FK-safe), WAL checkpoint
  models.py        SQLAlchemy models (schema reference: docs/SCHEMA.md)
  auth.py          token login, HttpOnly cookie, HMAC CSRF token, Origin checks, WebSocket auth, gateway mode
  social_login.py  Continue with GitHub (OAuth app) / Google (OpenID Connect): state cookie, server-side code
                   exchange, allow-list (GitHub logins / verified Google emails), then a normal login session
  deps.py          AppContext + dependencies require_auth / require_auth_mutating, which also *scope* the context
                   to one root folder (see "Multi-root scoping")
  workspaces.py    WorkspaceRegistry: one WorkspaceRuntime (DocumentService + LockService + watcher) per root
                   folder; add/remove/rename folders; /workspaces, /fs/dirs (folder picker)
  errors.py        ApiError and the stable error codes; JSON error shape
  documents.py     DocumentService (one per root): safe paths, file tree + kinds + Git status, open (all formats),
                   version snapshots, direct editing (conditional save), reading state, review marks, diff,
                   relink, recent, hide/delete history;
                   routes under /files, /documents, /recent, /raw
  textmodel.py     markdown-it-py rendering, text/source → code block, .docx → HTML (mammoth), .pptx → HTML
                   (python-pptx: slide sections, nested bullets, tables, inline images, notes), .vsdx → HTML
                   (pages and shape text in reading order), the deterministic
                   text model (mirrors frontend/src/textmodel.ts)
  review_priority.py  PR Review priority: levels (with descriptions), hard rules, set-by-hand levels, migration of
                   the older ★ / Meta / people settings; final level = hand, else the more urgent of hard rules
                   and agent, else default. The agent: queue of new / changed PRs (fingerprint), ≤2 at a time,
                   small diff (≤12k chars) read in full, else per-file summaries (≤25k chars per turn, parts,
                   60 files, cache by patch hash in kv pr_file_summaries) then a decision turn; results in kv
                   pr_priority_results; read-only turns in <state_dir>/priority-work, sessions origin "priority"
  github_cache.py  PR Review's local cache (<state_dir>/github-cache or ⚙ → Cache): parts pr / comments / people per PR
                   (atomic JSON, 0700/0600) and files by commit. Only a tab's first load (cached=true) reads it; the
                   same fetch runs right after in the background and a `github_cache` event (opaque token) tells the
                   tab when it changed; never loaded into _pr_cache (actions use in-process data); actions mark it
                   stale; prefetch from the review list via RATE (≥1000 left), off in tests unless gh_cache_prefetch
  github_hub.py    GitHub review hub: owner gate (GitHub sign-in = gh account), review queue via one paginated
                   GraphQL search through the server's gh CLI (40 PRs/page; smaller on GitHub 502), partial
                   results (SAML-protected PRs), stale-while-revalidate cache; /github/hub, /github/reviews;
                   a PR (/github/pr/{owner}/{repo}/{n}: GraphQL details + REST files, 60 s cache) is written as
                   a Markdown copy to snapshots/github/ and discussed as the hidden read-only document
                   .waw-github/<owner>/<repo>/<n>.md of the repo's wiki (github_repo_wikis); deps.py refuses
                   every PR document/discussion to anyone but the owner's GitHub sign-in; review comments:
                   GET pulls/{n}/comments, drafts in github_pr_drafts, one POST pulls/{n}/reviews (with
                   commit_id of the diff shown) on Finish review, replies via comments/{id}/replies
                   · RateGuard: before every gh call, `gh api rate_limit` (re-read each minute) — at <= 100
                   left it waits for a reset <= 90 s away or fails with GH_RATE_LIMITED; mutations >= 1 s apart
                   · hub preferences (hidden / watched repos, priority requesters; kv.py → kv_settings), the
                   requester of each review request (timeline REVIEW_REQUESTED_EVENT; Meta by profile company),
                   watched repos' open PRs (one search each, with the queue)
                   · approval news: each queue PR carries your reviews (reviews(author: me)), headRefOid,
                   the last 10 reviews and comments and review-request events; an APPROVED verdict with the same head
                   commit and no later human (non-bot, not you) review/comment or re-request is left out
                   (prefs.show_approved lists it)
                   · /contributors: PR author + commit authors / co-authors (GraphQL, no email scope) with a
                   guessed affiliation; details=true adds REST /users/{login} (public email), cached 1 h
                   · agent review: a thread created with pr_review=true gets numbered diffs and the
                   ```waw-review JSON contract in its prompt (annotations.build_pr_prompt); the run is recorded
                   in kv_settings (agent_review:<repo>#<n>) and, once its message completes, GET .../comments
                   turns the block into github_pr_drafts (origin=agent, decision=proposed; lines checked against
                   the diff, else file comments) and replaces the JSON in the message by a note; Finish review
                   publishes only decision=accepted drafts and deletes discarded ones
  batch_review.py  Agent review of several PRs at once: POST /github/batch-review {prs:[{repo,number}],
                   question?, workspace_id?} queues them (in memory; duplicates, PRs already queued or with a running
                   agent review are skipped and reported); CONCURRENCY=2 workers each load the PR like its tab
                   (get_pull_request, cached=true: the local cache first), set the repository's wiki to the request's
                   (X-Workspace) when it has none, open .waw-github/<o>/<r>/<n>.md in that wiki and create the
                   whole-document pr_review thread (ThreadService.create_thread → register_agent_review), then keep
                   the slot until the job ends (≤ JOB_SLOT_SECONDS). POST /github/batch-review/cancel drops PRs not
                   started; GET /github/reviews reports batch_review {queued, running, failed}
  review_learning.py  Review learning: the agent's PR reviews improve from what you do with them. Capture
                   (review_cases): Finish review records each decided agent suggestion (applied / edited — the
                   agent's text is kept in github_pr_drafts.original_body — / discarded with discard_reason) and
                   your own comments on a PR the agent reviewed (missed, unless within 3 lines of a suggestion);
                   deleting a suggestion is discarding it; GET .../comments records threads other reviewers started
                   after the run where the agent said nothing (once per comment, ≤20 per PR, no bots). Distil: after
                   a published review (or Learn now) one read-only turn per repository — the app's agent
                   (review_priority.run_turn) or the Repo Insights endpoint (insights.llm.complete) — answers
                   {"changes": [add | revise | confirm | contradict]} (prompt WAW-REVIEW-LEARNING); new lessons and
                   revisions are proposed, contradicted active ones flagged; a lesson with the same text as a
                   rejected one is dropped (other wordings: the prompt lists the rejected ones). Each repository is
                   distilled on its own (a bad answer keeps that repository's cases, reported in
                   review_learning_state.errors, and the others go on); cases recorded during a run get another pass
                   when it ends; "running" is the in-process lock, never stored. Learning steps inside core
                   requests (publish, comments, delete) go through safely(): logged, never an error.
                   Inject: review_context() puts the active lessons of the repository and of "*" whose path globs
                   match the PR's changed files, examples of what the user did (discarded with reason, edited,
                   their own missed points, applied — never other reviewers' text: that only reaches the distiller)
                   and the track record per severity (from min_cases on) into the agent review's prompt
                   (<<<REVIEW_LEARNING>>>); the run records the lessons it used. Teach: a lesson from one comment, active at once
                   (WAW-REVIEW-TEACH words it). Settings in kv review_learning, last run in review_learning_state
  html_answers.py  HTML answers, the mode next to Markdown (the MD | HTML switch; header X-Answer-Format: html on
                   writes → AppContext.answer_format; body field answer_format on thread / message / retry
                   overrides it): with_format adds instructions() to the prompt of a turn — the body of the skill
                   agent_skills/html-answers/SKILL.md up to its "Outside Wiki Agent Workspace" section, read when
                   used (an edit counts at once), between a lead and a trailer of the app (a short Markdown summary,
                   then one closing ```waw-html block with a complete self-contained page; short answers stay
                   text); turns whose answer the app parses (pr_review, chat actions, dev handoff) stay Markdown.
                   trim_prior gives later turns the page's text, not its markup. GET
                   /threads/{id}/messages/{id}/pages/{n} serves the page composed with the skill's base.css / base.js under
                   its own CSP (sandbox allow-scripts allow-forms, default-src 'none'), to frames only: see
                   Security boundaries
  refs.py          links in agent answers: citation_rules (the prompt part of document discussions and chats asking
                   for absolute path + #heading / #page=N / #L10-L20 links) and POST /refs/resolve (target → the
                   open folder's document, else a server file for Local files, else files of that name: the user picks)
  review_skills.py  the skills an agent PR review of a repository gets (jobs.skill_folders of its wiki root and
                   connected checkout; GET /github/review-skills, review-related flagged, git-tracked noted) and
                   editing one (GET/PUT /github/review-skills/file: only SKILL.md files some review gets, a PUT
                   names the sha256 it replaces and keeps the frontmatter; answers with the list again)
  chats.py         folder chats: the hidden read-only document .waw-chat/<slug>-<id>.md of a folder (stub in
                   snapshots/chats/<folder id>/, never in the wiki) reusing threads, sessions and streaming;
                   /chats list/create/archive (documents.hidden); build_chat_prompt (the conversation so far, locks,
                   reference folders) and the distill (target page checked against locks / the folder) and
                   update actions (MessageIn.chat_action); edits are reviewed in the Diff view
  local_repos.py   a repository ↔ local git checkout (kv local_repo:<repo>): PR head fetched as refs/waw/pr/<n>
                   (git fetch <remote|URL> pull/<n>/head, never checked out), optional base update (fetch to
                   refs/waw/base/<b>; ff-only merge when on <b> and clean); its prompt text goes first in the PR's
                   reference context (kv.extra_context); change summaries: rolling day/week/month/quarter/year
                   windows of the default branch's git log (subjects, per-area file counts) → a folder chat in the
                   repo's wiki (/github/repo-summary, ThreadCreateIn.chat_brief)
  · github_hub /mentions: PR participants (author, reviewers, requested, contributors, commenters, kept per PR in
                   memory) then GraphQL mentionableUsers(query) (cached 10 min)
  · github_hub reviewers: /reviewer-candidates (GraphQL suggestedReviewers + assignableUsers(query)), /reviewers
                   (REST POST / DELETE pulls/{n}/requested_reviewers); /ci-failures: REST check-runs of the head
                   commit (filter=latest, paginated), failing GitHub Actions jobs' logs via actions/jobs/{id}/logs
                   saved to snapshots/github/<o>/<r>/<n>.ci/, excerpt = output before the ##[error] marks
  development/     PR Development (DESIGN: agent-native development workspaces)
    targets.py     where a workspace runs: LocalTarget, SshTarget (machines.conn argv + `sh -c '<shlex-quoted script>'`,
                   <work_dir>/bin first on PATH, optional env file), RemoteExec
                   (agent CLI turns on the host: SubprocessTurn wraps the argv)
    service.py     DevService: worktrees (new branch: `worktree add -b`; PR: fetch `pull/<n>/head` → refs/waw/pr/<n>,
                   branch waw/pr-<n>, push target = the PR head branch / fork), detected C++/Python settings, git
                   status / diff / commit / push (refs/waw/pushed/<branch>), `gh pr create`, `gh pr checks`; clone_url:
                   cloned once into <state_dir>/dev/src or <work_dir>/src (per-destination lock, fetched on reuse)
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
                   delete, stat (follow agent edits), search (git grep / grep); wiki root read-only; no `..`, no .git,
                   no writes through symlinks leaving the worktree
    lsp.py         /dev/workspaces/<id>/lsp/<lang> WebSocket ↔ a language server on the host (clangd; basedpyright /
                   pyright / pylsp) in the worktree; one WS message = one LSP message (Content-Length framing added)
    completion.py  AI inline completion via an OpenAI-compatible /chat/completions endpoint (cached, cleaned)
    routes.py      /dev/… API (also: code-anchored discussions → thread target_json {kind: "code"}, skills, worktree
                   terminals: tmux sessions, in the host's own app tmux on SSH hosts, ids in kv dev_terminals:<id>); /dev/ext/<id>/… for the extension (Bearer token handed to its editor process)
  machines/        Machines: SSH hosts worked on like the server itself, and the bastions they are reached through
    conn.py        ssh argv per host: allowlisted options, ControlMaster per hop (<state_dir>/ssh/cm, short-path
                   fallback in the temp dir; ControlPath=none for -L/-R/-D/-W), bastion chains as nested app-built
                   ProxyCommand `ssh … -W %h:%p` (% escaped per level), strict host keys from <state_dir>/ssh/known_hosts
    registry.py    MachineRegistry: `machines` table (config hosts mirrored, `ui` ones defined there) → DevSettings.ui_hosts
                   (DevSettings.host() merges both, config wins), validation, in-use checks, machine_changed events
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
                   <state_dir>/cache/tools and streams over ssh), opencode settings without secrets → <work_dir>/opencode
    recipes.py     setup recipes (`machine_recipes`, per machine `machine_recipe_state`): run in order by a `setup` job
                   (check → skip, first failure stops), scripts in <work_dir>/recipes; env_out sourced between two
                   `env -0` dumps, the difference → export lines → <work_dir>/env.sh, which targets.path_prefix sources
                   for every command there; import from *.sh header comments; outdated = version_ok ≠ content hash
    bench.py       benchmarks: definitions (`.waw/bench.toml` in the worktree wins by name over `bench_defs`), a run =
                   a dev task of kind `bench` running a generated script (setup cached per commit + changes in the
                   worktree's git dir, warmups, repeats; A/B: two worktrees, A B / B A alternating) whose output parts
                   are marked `@@waw-bench begin|end`; TaskRunner.finish_hooks parse the log into `bench_runs`
                   (samples, median/mean/stdev). Locks in memory (whole machine, or GPUs), restored at startup;
                   builds/tests refuse while a benchmark holds the machine. Compare: change % vs max(threshold, 2·stdev)
    bench_routes.py /dev/workspaces/{id}/bench/{defs,run,ab}, /bench/defs…, /bench/runs… (export csv|json, cancel,
                   explain → an agent turn of kind `perf`), /bench/compare?b=&a=
    routes.py      /machines…, /ssh-keys, /recipes…; POST /machines/{m}/setup (tools + recipes), GET /machines/{m}/fs/dirs
                   (folder picker over ssh); terminals on a machine (also POST /terminals {machine})
    rtmux.py       RemoteTmux: the app's own tmux server on a machine (`-L <socket>-r`, config under work_dir, adapted
                   to its tmux version, 2.1+); terminals attach with `ssh -tt … tmux attach`; no tmux → ssh login in
                   this server's tmux
  skills.py        skills of the connected folders and projects (SKILL.md under .opencode/.claude/.agents/.codex
                   skills): discovered per turn by JobManager (open folders + `_skill_folders` of the request), added to
                   OpenCode's config (OPENCODE_CONFIG_CONTENT skills.paths) and listed in every prompt
  monitor.py       Agents monitor: OpenCode / Codex / Claude Code sessions read from the providers' own stores
                   (opencode export, Codex rollouts, Claude projects/*.jsonl), derived state (needs_input / working /
                   error / stalled / idle), discovery by folder, send (provider CLI on the session), open in terminal;
                   kv monitor_folders / monitor_sessions
  dashboard.py     status / health of app sessions (jobs) — /agent-dashboard
  kv.py            kv_settings get/put; extra reference folders (context:repo:<o>/<r>, context:ws:<id>) added
                   to every agent prompt for that PR repository / wiki folder (/agent-context)
  office.py        OfficeRenderer: Layout view, LibreOffice headless → PDF, content-addressed cache, parallel
                   limit, timeout, private profiles; routes /office/render (status, starts work), /office/pdf
  anchors.py       anchor resolution algorithm (attached/moved/ambiguous/orphaned) + offset validation
  evidence.py      Evidence-linked findings: validation of the structured review (`waw-review` object) and the
                   implementation handoff (`waw-handoff`), review rounds keyed by stable finding ids (new / resolved
                   / changed / outstanding), handoff storage and binding to commits, the prompt parts for both entry
                   points, and source at a cited commit (local checkout → file cache → GitHub contents API).
                   Decisions: docs/EVIDENCE_DECISIONS.md.
  agent_skills/evidence-handoff/SKILL.md  The shared skill both agents get (inlined into their prompts).
  agent_skills/html-answers/  The skill of HTML answers (SKILL.md, inlined into HTML-mode prompts) with base.css /
                   base.js, the stylesheet and helpers every page gets (html_answers.py); copied into an agent's
                   skills folder it works outside the app (pages as files).
  annotations.py   ThreadService: threads, messages, retry, reanchor, context relocation; prompt building;
                   /jobs routes (SSE, cancel, permission decisions)
  sessions.py      SessionService: app sessions, create/link provider sessions, model/variant; /agent-sessions,
                   /providers/{p}/models
  locks.py         LockService (one per root): read-only locks on files/folders; /locks
  previews.py      preview-before-apply in an isolated workspace copy; SHA-checked, lock-checked apply
  diffs.py         DiffService: file/folder diffs vs refs (untracked included), line/range comments → threads,
                   Viewed marks (file_reviews); /diff, /diff/comments, /diff/viewed, /refs
  reviews.py       ReviewService: stash comments, submit once, one triage job (address/reply/skip) → threads; /reviews
  commits.py       CommitService: git status, agent-drafted message, selective commit, push, gh pull request; /git
  watcher.py       child-process filesystem watcher (one per root) → global events, version recording
  events.py        in-process pub/sub (EventBus) feeding SSE
  idempotency.py   ASGI middleware for Idempotency-Key
  gitinfo.py       read-only git helpers (status/branch/commit/show, raw git runner, ref validation)
  agents/
    base.py        adapter contract (capabilities/list/create/resume/cancel/list_models), event types, subprocess helper
    opencode.py    OpenCode CLI adapter (JSON lines) and server adapter (HTTP + SSE); --model provider/model#variant
    codex.py       Codex `exec --json` adapter (new + resume), session listing from $CODEX_HOME; -m / effort
    registry.py    builds adapters from config, caches capabilities
    jobs.py        JobManager: per-session serialization, event persistence (seq), SSE replay, cancel,
                   permission relay, lock-aware turns (per session's root), interrupted-on-restart/shutdown
  terminal/
    tmux.py        app-owned tmux server (socket from <state_dir>/tmux-socket, generated config)
    pty.py         PTY wrapper around `tmux attach` with asyncio reader/writer, resize
    manager.py     terminal tabs CRUD, reconcile on startup, history snapshot, WebSocket relay
backend/migrations/   Alembic env + versions 0001 … 0009 (one per schema change)
vscode-extension/waw-dev/  the editor's integration extension (plain JS, no build step): Agent commands, quick fix,
                   inline completion provider, status bar; talks to /dev/ext/<id>/… with its token
frontend/src/
  api.ts           fetch wrapper (CSRF + X-Workspace headers, X-Answer-Format in HTML mode, error shape), types,
                   SSE subscriptions
  answerFormat.ts  the answer format (markdown | html): one setting in localStorage `waw.answerFormat`
  markdown.ts      markdown-it + DOMPurify, GitHub slugs, link rewriting (#frag, page.md#frag, images → /raw)
  textmodel.ts     DOM text model, selection → anchor, offsets ↔ DOM Range, client-side resolution
  App.tsx          state container: auth, active folder, document, threads, sessions, terminals, jobs, prefs, Recent
  components/      Login, FileTree (multi-root), AddFolderDialog, DocTabs (open documents), PdfView (PDF.js: PDFs and Office Layout view — text layer, page/area asks), Reader (render/highlights/selection popover/
                   reading position/fragments/Read-Discuss), DiscussionPanel (Individual/Flat + useJobStream),
                   SessionPicker, ModelPicker, DevPanel / DevSetupDialog / DevView / DevAgentPanel / DevTabs (PR
                   Development), webide/ (the web editor: WebIde workbench — explorer, search, problems, tabs,
                   quick open, status bar — around a trimmed Monaco build (monaco.ts), lsp.ts: LSP client → Monaco
                   providers; lazy-loaded), PreviewDialog, DiffReview (unified/split, ranges, inline threads,
                   review tray), Editor (in-browser editing), CommitPanel, TerminalPanel (xterm.js), RecentList, Layout (prefs, resizer,
                   appearance), FileIcon, DiffView, MarkdownView, keys.ts (composer keys), HtmlAnswer
                   (AgentAnswer: an answer as Markdown + its pages in sandboxed frames; AnswerFormatSwitch)
tests/backend/     pytest: real Git + tmux, fake providers (tests/fakes/fake-opencode, fake-codex)
tests/frontend/    Playwright specs + start_server.py (spawns a backend with a temp workspace and fake agents)
scripts/           setup.sh, start.sh, test.sh
docs/              USER_GUIDE, DEPLOYMENT, CONFIGURATION, OPERATIONS, SCHEMA, ARCHITECTURE (this file)
```

### GitHub access

Every GitHub API call goes through `backend/app/gh_limits.py` (rate limits, retries, shared quota, status); long GitHub work is kept in `backend/app/gh_queue.py` and resumed after restarts. See [GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md).

## Runtime picture

```
Browser (React, xterm.js) ──HTTP/JSON──► FastAPI (uvicorn, one process, asyncio)
   │  SSE /events, /jobs/{id}/events     │   ├─ SQLite (WAL) via SQLAlchemy, writes serialized
   │  WebSocket /terminals/{id}/ws       │   ├─ EventBus → SSE subscribers
   │  X-Workspace: <root id>             │   ├─ WorkspaceRegistry → per root: DocumentService, LockService, watcher process
   └─────────────────────────────────────┘   ├─ JobManager → adapter subprocess (opencode/codex) in the session's root,
                                             │               or HTTP to opencode serve
                                             ├─ PTY → `tmux -L <socket> attach` → user's shell/agents (survive the server)
                                             └─ git / gh subprocesses (diff, commit, push, pull request)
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
   message, and enqueues a job with the built prompt.
3. `JobManager._run` waits for the session lock, emits `queued/waiting/running`, calls
   `adapter.resume_turn()`, and translates adapter events into persisted `job_events` (`started` binds the native
   session id; `delta`; `tool_activity`; `permission_request`; final `completed|failed|cancelled`). The agent
   message content/status is updated at the end (`_finish`).
4. The browser subscribes to `GET /jobs/{id}/events?after=N`; stored events are replayed, then live ones are
   streamed; a reconnect resumes from the last `seq`.
   In HTML mode the answer ends with a ```` ```waw-html ```` block. It is stored as written; `HtmlAnswer.tsx`
   (`AgentAnswer`, used by `MessageView`) shows the text before it as Markdown, "Writing the page…" while it
   streams, and, once the message is completed, the page in a sandboxed frame on the page route.
5. If the agent edited the file, the watcher records a new `document_versions` row, publishes `file_changed`, and
   the UI shows the banner / diff; anchors are re-resolved on the next `GET /documents/{id}/threads`.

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
sessions at startup. `window-size latest` makes the most recently active client control the size.

Copy: tmux owns the mouse, so a drag selects in tmux copy mode; on release tmux emits OSC 52 (`set-clipboard on`),
which TerminalPanel's `registerOscHandler(52)` decodes and writes to the clipboard (`frontend/src/clipboard.ts`:
Clipboard API in secure contexts, `execCommand("copy")` otherwise). Shift+drag forces an xterm.js selection,
copied on release or with Ctrl+Shift+C. OSC 52 queries are ignored, so programs can never read the clipboard.

### Security boundaries

- Auth: `require_auth` (reads) and `require_auth_mutating` (Origin + CSRF) dependencies; WebSocket requires the
  cookie, `waw-csrf.<token>` subprotocol and Origin. Gateway mode only trusts `trusted_proxies`.
- Paths: `DocumentService.resolve()` normalizes, rejects `..`, and refuses symlinks escaping the root; writes go
  through `write_atomic` (temp file + rename, mode preserved).
- Rendering: DOMPurify profile forbids scripts/styles/forms/svg/math/event handlers; links limited to
  http(s)/mailto/relative; images served through `/raw` with sniffing disabled.
- Processes: argument arrays only; prompts via argv (OpenCode) or stdin (Codex), never a shell string.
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
  this boundary (it carries the loading rules as a `<meta>` CSP). Pinned by `tests/backend/test_html_answers.py`
  and `tests/frontend/html_answers.spec.ts`.

## Development workflow

```bash
scripts/setup.sh --workspace /path/to/wiki          # once
scripts/start.sh                                     # backend on :8765 serving frontend/dist
cd frontend && npm run dev                           # Vite dev server on :5173 proxying /api to :8765 (HMR)
```
Log in on the Vite URL with the same token (Origin check accepts the request Host, so `localhost:5173` works
because the proxy keeps `Host`).

Tests:

```bash
scripts/test.sh                      # backend, ~30 s
scripts/test.sh --e2e                # + Playwright (needs `npx playwright install chromium` once)
.venv/bin/python -m pytest tests/backend -k terminal -q
cd frontend && npx playwright test -g "Recent"
```
Backend tests build a temp Git workspace, point the providers at `tests/fakes/fake-*` (controlled with prompt
directives like `[[fail:msg]]`, `[[sleep:N]]`, `[[edit:path:::old:::new]]`, `[[auth]]`, `[[busy]]`), and use the
real tmux. `tests/frontend/start_server.py` does the same for the browser suite on port 8799.

Lint/type checks used in review: `.venv/bin/ruff check --select F,E9 backend tests` and
`cd frontend && npx tsc --noEmit -p tsconfig.json --noUnusedLocals --noUnusedParameters`.

### Adding a root-scoped feature

Use `ctx.documents`, `ctx.locks`, `ctx.workspace_id` and `ctx.workspace_root` from the injected context (never the
unscoped `request.app.state.ctx`), store `workspace_id` on new per-wiki rows, and if the route addresses an object
by id add that id to `WorkspaceRegistry._workspace_of_object` so the object decides the root.

### Changing the schema

1. Edit `backend/app/models.py`.
2. Add a migration in `backend/migrations/versions/` (hand-written, `batch_alter_table` for SQLite), chained via
   `down_revision`.
3. Update `docs/SCHEMA.md` — `tests/backend/test_schema_doc.py` fails on undocumented tables/columns.

### Adding a provider

Implement `AgentAdapter` (`agents/base.py`): `capabilities()`, `list_sessions()`, `create_session()`,
`resume_turn()` returning a `TurnHandle` whose `events()` yields `started/delta/tool_activity/permission_request/
completed/failed/cancelled`. Register it in `agents/registry.py` and add a `ProviderConfig` section. Add a fake
executable under `tests/fakes/` so the behaviour is testable without credentials.

### Frontend conventions

English UI strings inline; preferences in `localStorage` (`waw.prefs`); server state is the source of truth for
everything that must survive a device change (reading position, open discussion, sessions). Components receive
data and callbacks from `App.tsx`; there is no global store. All user-facing errors come from the API's
`{error:{code,message}}` shape and are shown next to the action that failed, never as silent failures.
