# Engineering queue (implementation)

How the Engineering backend works: persistence, routes, the scheduler, automation and restart handling. The
code is `backend/app/engineering.py` (routes) and `backend/app/engineering_queue.py` (everything else). The tables
are `engineering_repos` and `engineering_items` ([SCHEMA.md](SCHEMA.md)). Runs and GitHub go through two adapters,
imported only when used:

| Adapter | Functions (all `async`) |
| --- | --- |
| `backend/app/engineering_force.py` | `teams(app) -> [{project_id, team_id, name, description}]`; `launch(app, repo, item) -> mission id`; `inspect_mission(app, repo, item) -> {status: running / failed / verified, detail, commit, branch, base_sha, evidence}` |
| `backend/app/engineering_github.py` | `sync_issues(repo) -> [{number, title, body, labels, url}]` (every open issue); `eligible(repo, item) -> bool`; `publish(repo, item) -> {pr_number, pr_url, published_sha}`; `check_pr(repo, item) -> {pr_state, ci, feedback, head_sha, approved, merge_queued?}`; `ready(repo, item) -> {pr_state, pr_url, pr_number}`; `merge(repo, item) -> None` |

`repo` and `item` are the full public dictionaries below. A missing adapter is reported, never fatal: `GET` lists
it in `errors`, a sync answers 502, a launch fails the attempt with the reason.

## API

All under `/api/v1/engineering`, for the server's owner signed in with GitHub only (`require_owner`; anyone else
gets 403, a server without `gh` 503). Mutations need the CSRF token like every other route.

| Route | Does |
| --- | --- |
| `GET ""` | `{repos, items, teams, errors?}` |
| `GET /projects` | `{projects: [{project_id, name}], live_enabled, providers}` for editable Studio projects and live agent CLIs. |
| `POST /teams` `{project_id, name?, provider?, model?}` | `{project_id, team_id, name, description}`. Without a provider, a rehearsal team with simulated replies. |
| `POST /repos` `{slug, path, base}` | Adds a repository (`owner/name`; an absolute Git checkout; a branch name). 409 if the slug is added already. |
| `POST /repos/{id}` | Partial settings: `path`, `base`, `project_id`, `team_id`, `setup`, `mode`, `paused`, `concurrency` (1–16), `max_attempts` (1–20), `token_limit` (nonnegative integer), `labels`, `auto_sync`. Unknown keys: 400. |
| `POST /repos/{id}/triage` `{ids}` | `{suggestions}` for up to 40 selected items in this repository. Applies no edits. |
| `GET /repos/{id}/usage` | `{items: {item_id: {tokens, tokens_complete, cost_usd, complete, reasons}}}` for items with missions. Unknown counts and costs are null. |
| `DELETE /repos/{id}` | Removes it and its items (409 while a run or GitHub action is under way). |
| `POST /repos/{id}/sync` | Full backlog sync now (409 while one runs; 502 on failure, kept in `error`). |
| `POST /repos/{id}/tasks` `{title, body, queue?}` | A task in your own words. An empty title takes the first line of the text. Queued unless `queue: false`. |
| `POST /repos/{id}/dispatch` `{ids?}` | Bulk dispatch: queues the listed items, or every backlog item. Returns `{queued, skipped: [{id, code, message}]}`. |
| `POST /items/{id}/{action}` | `queue`, `hold`, `retry`, `publish`, `ready`, `refresh`, `merge`, `revise` `{feedback}`, `edit` `{priority?, depends_on?, conflicts?}`. Returns the item. |

**Repo**: `id, slug, path, base, project_id, team_id, setup, mode, paused, concurrency, max_attempts, token_limit, labels,
auto_sync, error, synced_at`.
**Item**: `id, repo_id, source, title, body, number, url, labels, priority, depends_on, conflicts, status, held_from,
detail, mission_id, missions, attempt, run_key, commit, branch, base_sha, evidence, pr_number, pr_url, pr_state, ci,
feedback, head_sha, published_sha, approved, intent, created_at, updated_at`.

## Item life cycle

```
backlog ─queue→ queued ─launch→ running ─┬→ verified ─publish→ review ─merge→ merged
   ↑                ↑                    └→ failed ─retry→ queued        │
 (sync)             └──── revise (feedback) ─────────────────────────────┘
any idle status ─hold→ held ─queue→ (back where it was, or queued)      issue closed → closed
```

- **queue**: from `backlog` / `closed` (starts fresh: earlier work fields cleared, `missions` and `attempt` kept),
  `failed`, or `held` (back to `verified` / `review` if held there, else `queued`; a held item whose pull request
  was closed starts fresh).
- **hold**: any status but `running`, `merged`, `closed`. Nothing automatic touches a held item.
- **retry**: a `failed` item back to `queued`.
- **publish**: `verified` work with a branch: opens the draft pull request, or pushes to the original PR branch
  after a revision even though the second Task Force mission has a different local branch.
  Success sets `review`, `ci: pending`, `checked_at: null`, clears `feedback` (addressed by this push) and sets
  `published_sha` to the run's `commit`. `published_sha` is ours: it is kept across revisions and is independent of
  `head_sha`, initially the pushed commit and then the head reported at the last check. An unexpected head holds the item.
- **ready**: a `review` item whose pull request is a draft: GitHub marks it ready; the next check precedes any
  automatic merge.
- **refresh**: inspects a running mission, otherwise checks the pull request (`check_pr`). `merged` → `merged`;
  closed without merging → `held` (`held_from: backlog`, the work counts as abandoned).
- **merge**: a `review` item whose pull request is `open`. GitHub may queue the merge; the item stays in review until GitHub confirms it merged.
- **revise**: finished work (a branch or pull request) with your feedback (or the pull request's): queued as a
  revision; the agent gets `item.feedback`, the branch and pull request.
- **edit**: priority, dependencies (same repository, never a cycle: 409), conflict keys. Sets `pinned`: syncs no
  longer change those three.

Actions on an item with a run or GitHub action in flight answer 409 `ITEM_BUSY`.

## Backlog sync and reconciliation

`sync_issues` must return every open issue. Each one creates or updates its item (title, body, labels, link).
Until you edit an item, its priority comes from its labels (`P0`/`P1`/`high`/`urgent`/`critical`/`blocker` → high,
`P3`/`P4`/`low`/`minor`/`trivial` → low, else medium), and its dependencies from "depends on #N" / "blocked by #N"
in the body (only issues of the backlog; an edge that would close a cycle is dropped). An item whose issue is no
longer open becomes `closed` if it is idle (`backlog`, `queued`, `held`, `failed`, with no unlanded work); one with
work under way only gets a note. A closed item whose issue is open again goes back to `backlog`.

Periodic sync is opt-in per repository (`auto_sync`), every `SYNC_SECONDS` (30 minutes). A failed sync is kept
in the repository's `error` and is not retried before the next interval.

## Scheduling

The scheduler (`start(app)` in the app lifespan, one pass every `TICK` = 30 s, `tick(app)` for tests) works per
repository, in this order: periodic sync; inspect running missions; re-send lost launches; check pull requests;
automation (below); dispatch. One repository's failure never stops the others.
An additional loop inspects running missions every five seconds. All inspection paths share an item guard.

**Dispatch** launches queued items while fewer than `concurrency` run and the repository is not paused and has a
team. Order: priority, then items with one of the repository's `labels`, then revisions, then issue number (tasks
after issues), then age. A blocked item is skipped (not the queue) and its `detail` says why:

- **dependencies**: each item in `depends_on` must be `merged`;
- **conflicts**: no other item sharing a conflict key may have *unlanded work*: `running`, `verified` or `review`,
  or a branch / pull request (failed, held, a queued revision) not yet merged or closed. Keys are held through
  review until GitHub confirms the merge, or the work is abandoned (pull request closed, item closed, or queued
  afresh).
- **eligibility**: before a fresh run of a GitHub issue (not a revision, not your own task) `eligible(repo, item)`
  confirms that the issue is still open, in this repository and matching the filter. `False` or an error holds the
  item (`held_from: queued`, no attempt used); queue it again to retry.

**Attempts.** Each launch is an attempt. The claim stores `attempt + 1`, `run_key = <item id>:<attempt>`,
`status: running` and a `missions` entry (`kind` `run` or `revision`, `status: launching`) *before* calling
`launch`; the adapter gets `run_key` as its idempotency key. The mission id is stored when `launch` returns. A
launch timeout keeps the original attempt running: the next pass replays its frozen input under the same key.
Other launch failures fail the attempt. Attempts are never reset, across retries, revisions and fresh restarts. An
item at `max_attempts` is not launched, not retried, not revised (409 `ATTEMPTS_EXHAUSTED` for your actions):
raise the repository's `max_attempts` to go on. `missions` keeps every attempt's mission id for later use.
Before claiming an attempt, a positive `token_limit` checks [usage](ENGINEERING_USAGE.md) across all previous
missions. Exhausted or incomplete token counts hold the item without consuming an attempt. Zero disables this check.

## Modes and automation

Whatever the mode, queued items run and the owner can do every action. What the scheduler does by itself:

| Mode | check PRs | retry failed | queue backlog | publish new | update PR after revision | revise on feedback | merge |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `manual` | | | | | | | |
| `assisted` (default) | ✓ | | | | | | |
| `development` | ✓ | | | ✓ | ✓ | | |
| `maintenance` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | |
| `automatic` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |

- Automatic queueing takes GitHub issues with any of the repository's `labels` (all when empty), checked again
  against current GitHub labels before launch. Owner selection bypasses the label filter. A policy downgrade
  holds queued automatic work that is no longer authorized.
- Pull requests in `review` are checked every `REFRESH_SECONDS` (5 minutes), also while paused (read-only).
- **Revise on feedback**: a checked pull request with feedback, failing CI or a conflict with the base. Feedback
  is compared by digest without links, SHAs, numbers and punctuation: feedback already revised for (by you or
  automatically) is not revised for again; the item says it needs you. Nothing is revised while the head is the
  one of the last revision, or after the attempt budget is used.
- **Merge**: only `open`, `approved`, CI `passed`, no feedback, checked since the last publish.
- **Pause** stops launches and every automatic action.
- **Policy is re-read at the moment of action.** Each automatic queue / retry / revision / publish / merge checks
  the repository's current mode and pause in the same transaction that records it, so switching to a lower mode
  or pausing takes effect even during a pass.
- An automatic publish or merge that fails holds the item (`held_from` the status), so it is not repeated in a
  loop; your own failed action answers 502 and leaves the status as it was.

## Remote actions and restarts

Publish, ready and merge first record `intent` (`{op, key: run_key, head, at}`) in the item, then call GitHub,
then clear it with the result. While an intent is set, other actions on the item answer 409.

At startup (`recover`) an intent left behind means GitHub may or may not have acted:

- **publish**: the item is held (`held_from` its status) with a note. It is never published again automatically.
  Check GitHub, then queue it (back to `verified`) and publish: `publish` must reuse the branch and its pull
  request (idempotent per branch / `run_key`).
- **merge**, **ready**: the item stays in `review` with `ci: unknown` and `checked_at: null`: no automatic merge
  until a check of the pull request, which also shows whether it was merged.

Running items keep running: their missions are inspected again. A claimed attempt without a mission id (the
server stopped during `launch`) is re-sent by the next pass with the **same** `run_key`, never as a new attempt.
In-memory guards (items with a call in flight, repositories being synced) start empty after a restart.

## Tests

`tests/backend/test_engineering.py` replaces both adapters with fakes in `sys.modules` (no GitHub or Agent Force
call is ever made) and drives the scheduler with `q.tick(app)` (`TICK` raised so the background loop never runs
during a test). Restart cases stop the app and start a new one on the same state folder.
