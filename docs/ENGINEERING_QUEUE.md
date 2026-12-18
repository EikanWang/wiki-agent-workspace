# Engineering queue (implementation)

How the Engineering backend works: persistence, routes, the scheduler, automation and restart handling. The
code is `backend/app/engineering.py` (routes) and `backend/app/engineering_queue.py` (everything else). The tables
are `engineering_repos` and `engineering_items` ([SCHEMA.md](SCHEMA.md)). Runs and GitHub go through two adapters,
imported only when used:

| Adapter | Functions (all `async`) |
| --- | --- |
| `backend/app/engineering_force.py` | `teams(app) -> [{project_id, project_name, team_id, name, description, provider, rehearsal}]`; `launch(app, repo, item) -> mission id`; `inspect_mission(app, repo, item) -> {status: running / failed / verified, detail, commit, branch, base_sha, evidence}` |
| `backend/app/engineering_github.py` | `sync_issues(repo) -> [{number, title, body, labels, url}]` (every open issue); `eligible(repo, item) -> bool`; `publish(repo, item) -> {pr_number, pr_url, pr_base, published_sha}`; `check_pr(repo, item) -> {pr_state, pr_base, ci, feedback, feedback_events, head_sha, approved, merge_queued?}`; `ready(repo, item) -> {pr_state, pr_url, pr_base, pr_number}`; `merge(repo, item) -> None` |

`repo` and `item` are the full public dictionaries below. A missing adapter is reported, never fatal: `GET` lists
it in `errors`, a sync answers 502, dispatch holds the item before claiming an attempt.

## API

All under `/api/v1/engineering`, for the server's owner signed in with GitHub only (`require_owner`; anyone else
gets 403, a server without `gh` 503). Mutations need the CSRF token like every other route.

| Route | Does |
| --- | --- |
| `GET ""` | `{repos, items, teams, errors?}` |
| `GET /projects` | `{projects: [{project_id, name}], live_enabled, providers}` for editable Studio projects and live agent CLIs. |
| `POST /teams` `{project_id, name?, provider?, model?}` | `{project_id, project_name, team_id, name, description, provider, rehearsal}`. Without a provider, a rehearsal team with simulated replies. |
| `POST /repos` `{slug, path, base}` | Adds a repository (`owner/name`; an absolute Git checkout; a branch name). 409 if the slug is added already. |
| `POST /repos/{id}` | Partial settings: `path`, `base`, `project_id`, `team_id`, `setup`, `mode`, `paused`, `concurrency` (1–16), `max_attempts` (1–20), `token_limit` (nonnegative integer), `labels`, `auto_sync`. Unknown keys: 400. |
| `POST /repos/{id}/triage` `{ids}` | `{suggestions}` for up to 40 selected items in this repository. Applies no edits. |
| `GET /repos/{id}/usage` | `{items: {item_id: {tokens, tokens_complete, cost_usd, complete, reasons}}}` for items with missions. Unknown counts and costs are null. |
| `DELETE /repos/{id}` | Removes it and its items (409 while a run or GitHub action is under way). |
| `POST /repos/{id}/sync` | Full backlog sync now (409 while one runs; 502 on failure, kept in `error`). |
| `POST /repos/{id}/tasks` `{title, body, queue?}` | A task in your own words. An empty title takes the first line of the text. Queued unless `queue: false`. |
| `POST /repos/{id}/dispatch` `{ids?}` | Bulk dispatch: queues the listed items, or every backlog item. Returns `{queued, skipped: [{id, code, message}]}`. |
| `POST /items/{id}/{action}` | `queue`, `hold`, `retry`, `abandon`, `publish`, `ready`, `refresh`, `merge`, `revise` `{feedback}`, `edit` `{priority?, depends_on?, conflicts?}`. Returns the item. |

**Repo**: `id, slug, path, base, project_id, team_id, setup, mode, paused, concurrency, max_attempts, token_limit, labels,
auto_sync, error, synced_at`.
**Item**: `id, repo_id, source, title, body, number, url, labels, priority, depends_on, conflicts, status, held_from,
detail, mission_id, missions, attempt, run_key, commit, branch, base_sha, evidence, pr_number, pr_url, pr_state, ci,
feedback, head_sha, published_sha, approved, pr_base, merge_queued, intent, created_at, updated_at`.
`pr_base` is the branch reported by GitHub (empty before a read); `merge_queued` is true while a merge awaits
confirmation. Each mission includes its originating `project_id`; usage and token limits sum across projects.

A team requires a project (400). Dispatch confirms the pair is available before spending an attempt. Fresh queued
work takes the checkout, base and setup at launch. Changes to base or checkout return 409 `REPO_BUSY` while work
is running or unlanded, including queued revisions. Setup changes affect subsequent attempts. Dispatch fetches
the scoped remote base and freezes its SHA in the launch snapshot. Failure holds the item without an attempt.
Revisions also check the PR before launch, start from its published head, and must include the fresh base.

## Item life cycle

```
backlog ─queue→ queued ─launch→ running ─┬→ verified ─publish→ review ─merge→ merged
   ↑                ↑                    └→ failed ─retry→ queued        │
 (sync)             └──── revise (feedback) ─────────────────────────────┘
any idle status ─hold→ held ─queue→ (back where it was, or queued)      issue closed → closed
```

- **queue**: from `backlog` / `closed` (starts fresh: earlier work fields cleared, `missions` and `attempt` kept),
  `failed`, or `held` (back to `verified` / `review` if held there, else `queued`).
- **hold**: any status but `running`, `merged`, `closed`. A hold prevents automatic writes.
- **abandon**: only a held closed PR, after checking again. Clears work and releases conflict keys; queue to start over.

- **retry**: a `failed` item back to `queued`.
- **publish**: `verified` work with a branch: opens the draft pull request, or pushes to the original PR branch
  after a revision even though the second Task Force mission has a different local branch.
  Success sets `review`, `ci: unknown`, `checked_at: null`, clears `feedback` (addressed by this push) and sets
  `published_sha` to the run's `commit`. `published_sha` is ours: it is kept across revisions and is independent of
  `head_sha`, initially the pushed commit and then the head reported at the last check. An unexpected head holds the item.
- **ready**: a `review` item whose pull request is a draft: GitHub marks it ready; the next check precedes any
  automatic merge.
- **refresh**: inspects a running mission, otherwise checks the pull request (`check_pr`). `merged` → `merged`;
  closed without merging → `held`. A closed PR retains its branch and lease. Reopen it and refresh before
  release. A changed head or target holds work for inspection. Refresh also reconciles unresolved writes.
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
work under way only gets a note. Missing issues are checked individually before closure; errors preserve state.
Reopening restores the prior status, including holds and queued selections.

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
  or work awaiting landing, even on a closed PR, until explicitly abandoned.
- **eligibility**: before every automatically selected issue, revision and retry, `eligible(repo, item)`
  confirms that the issue is still open, in this repository and matching the filter. `False` or an error holds the
  item (`held_from: queued`, no attempt used); queue it again to retry.

**Attempts.** Each launch is an attempt. The claim stores `attempt + 1`, `run_key = <item id>:<attempt>`,
`status: running` and a `missions` entry (`kind` `run` or `revision`, `status: launching`) *before* calling
`launch`; the adapter gets `run_key` as its idempotency key. The mission id is stored when `launch` returns. A
launch timeout keeps the original attempt running: the next pass replays its frozen input under the same key.
A rejected initial launch fails the attempt. Failed replay retains `running`, its slot, keys and frozen input;
inspect Studio and refresh to retry the same identity. Attempts are never reset, across retries, revisions and fresh restarts. An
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
  is tracked separately by GitHub event and revision. Standing feedback alone cannot launch another revision.
  A pending merge blocks revisions and publication until GitHub confirms merge or removal.

- **Merge**: only `open`, `approved`, CI `passed`, no feedback, checked since the last publish.
- **Pause** stops launches and every automatic action.
- **Policy is re-read at the moment of action.** Each automatic queue / retry / revision / publish / merge checks
  the repository's current mode and pause in the same transaction that records it, so switching to a lower mode
  or pausing takes effect even during a pass.
- An automatic publish or merge that fails holds the item (`held_from` the status), so it is not repeated in a
  loop. Owner actions preserve adapter status, code and safe details; unexpected exceptions return 502 `GITHUB_FAILED`.

## Remote actions and restarts

Publish, ready and merge persist intent (operation, attempt key, repository, target, branch, previous head,
verified SHA, PR number and timestamp). Each write records its step and rechecks policy, including after quota
waits. A policy change can stop the operation with 409 `POLICY_CHANGED`. Refresh and writes are serialized.
Timeout, cancellation and restart retain unresolved intent, invalidate approval and CI, and hold the item.
Refresh reads the remote branch and marked PR for publication, the draft flag for ready, and the queue and
merge state for merge. Unconfirmed results require owner inspection and release after reconciliation. Failed
reads leave the intent intact. An unresolved first publication without a PR number needs explicit refresh.

Running items keep running: their missions are inspected again. A claimed attempt without a mission id (the
server stopped during `launch`) is re-sent by the next pass with the **same** `run_key`, never as a new attempt.
In-memory guards (items with a call in flight, repositories being synced) start empty after a restart.

## Tests

`tests/backend/test_engineering.py` replaces both adapters with fakes in `sys.modules` (no GitHub or Agent Force
call is ever made) and drives the scheduler with `q.tick(app)` (`TICK` and `INSPECT_SECONDS` raised so the background loop never runs
during a test). Restart cases stop the app and start a new one on the same state folder.
