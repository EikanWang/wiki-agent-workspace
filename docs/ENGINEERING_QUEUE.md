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
| `POST /repos/{id}/replace-checkout` `{path}` | Change only the path after validating the same GitHub remote, outstanding commits and verified base ancestry. Deepen a shallow clone if the history is missing. No running mission or active item operation on outstanding work. Returns the repository. |
| `POST /repos/{id}/tasks` `{title, body, queue?}` | A task in your own words. An empty title takes the first line of the text. Queued unless `queue: false`. |
| `POST /repos/{id}/dispatch` `{ids?}` | Bulk dispatch: queues the listed items, or every backlog item. Returns `{queued, skipped: [{id, code, message}]}`. |
| `POST /items/{id}/{action}` | `queue`, `hold`, `retry`, `abandon`, `release-launch`, `publish`, `ready`, `refresh`, `merge`, `revise` `{feedback}`, `edit` `{priority?, depends_on?, conflicts?}`. Returns the item. |

**Repo**: `id, slug, path, base, project_id, team_id, setup, mode, paused, concurrency, max_attempts, token_limit, labels,
auto_sync, error, synced_at`.
**Item**: `id, repo_id, source, title, body, number, url, labels, priority, depends_on, conflicts, status, held_from,
detail, mission_id, missions, attempt, run_key, commit, branch, base_sha, evidence, pr_number, pr_url, pr_state, ci,
feedback, feedback_omitted, reason_code, issue_closed, head_sha, published_sha, approved, pr_base, merge_queued, intent, launching, publication_pending, abandoned_prs, created_at, updated_at`.
`issue_closed` is the last synced closure flag (boolean). `feedback_omitted` counts observations missing
from the summary (integer, normally zero). Use `reason_code` for decisions; `detail` is display text.
`launching` is true for a running reservation without a mission while the server is launching or reconciling it.
`publication_pending` marks a possible first publication without a PR number. `abandoned_prs` lists
`{attempt, pr_number, pr_url, pr_state, head_sha, pr_base, detail}` in abandonment order.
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

- **queue**: from `backlog` (starts fresh), `failed`, or `held` (release to `verified`, `review` or confirmed
  `merged`, otherwise `queued`). Acceptance rechecks GitHub and can return a new hold. Bulk dispatch uses the
  same transition. Reopen a closed issue and sync before starting another assignment.
- **hold**: any status but `running`, `merged`, `closed`. A hold prevents automatic writes.
- **abandon**: idle unpublished work, an unidentified publication, a held closed PR or a disputed merge.
  Recheck before discarding work. A new PR, head, target or outcome stays held; inspect it before confirming
  again. Close an identified open PR on GitHub first. When identity cannot be established, two matching Abandon
  reads detach all candidates without claiming them. Success clears local work associations, releases conflict keys,
  keeps history and attempts, and leaves `held` from `backlog`. Does not delete Git branches or change GitHub.
- **release-launch**: `running` with no mission id and no operation or launch in flight. Studio lookup by
  repository, item and positive attempt must confirm absence even without a run key or frozen snapshot.
  Unknown attempt returns 409 `LAUNCH_UNKNOWN`. Keep attempt, history and diagnostics;
  record mission status `released`, clear launch input and hold from `failed`. An existing mission returns 409
  `MISSION_EXISTS`; unavailable Studio returns 503 `LAUNCH_UNKNOWN`. Both preserve the reservation.

- **retry**: `failed` or held from failed to `queued`. A known closed issue returns 409 `ISSUE_CLOSED` immediately.
- **publish**: `verified` work with a branch: opens the draft pull request, or pushes to the original PR branch
  after a revision even though the second Task Force mission has a different local branch.
  Success records the observed PR state, CI and feedback, normally enters `review`, and sets
  `published_sha` to the run's `commit`. `published_sha` is ours: it is kept across revisions and is independent of
  `head_sha`, initially the pushed commit and then the head reported at the last check. An unexpected head holds the item.
- **ready**: a `review` item whose pull request is a draft: GitHub marks it ready; the next check precedes any
  automatic merge.
- **refresh**: inspects a running mission, otherwise checks the pull request (`check_pr`). A confirmed merge lands
  unless held; a held item awaits Queue to accept it. For an unidentified publication only, optional `{pr_number}`
  selects a positive integer after owner inspection. The selected PR must still match the repository, marker and branch;
  closed without merging → `held`. A closed PR retains its branch and lease. Reopen it and refresh before
  release. A changed head or target holds work for inspection. Refresh also reconciles unresolved writes.
- **merge**: a `review` item whose pull request is `open`. GitHub may queue the merge; the item stays in review until GitHub confirms it merged.
- **revise**: finished work (a branch or pull request) with your feedback (or the pull request's): queued as a
  revision; the agent gets `item.feedback`, the branch and pull request.
- **edit**: priority, dependencies (same repository, never a cycle: 409), conflict keys. Sets `pinned`: syncs no
  longer change those three. Reject publication freeze (`PUBLICATION_PENDING`), busy or interrupted actions
  (`ITEM_BUSY`) and pending merge (`ENG_GH_MERGE_QUEUED`), all 409. Idle metadata edits do not release holds.

Actions on an item with a run or GitHub action in flight answer 409 `ITEM_BUSY`.

### States and exits

Apply the first matching protection before the ordinary status. `refresh` is read-only for PRs.

| State or protection | Exit |
| --- | --- |
| Active operation | Wait for completion or interruption, then refresh. |
| Publish refused before a recorded send | Correct the diagnostic, release and publish. For `branch_taken`, Queue starts a new attempt with a new branch. Abandon is available even at the limit. |
| Confirmation invalidated by a changed read, contradiction or error | Resolve the discrepancy and refresh. Inspect the new observation before another Abandon or merge acceptance. |
| `publication_pending` with or without intent | Refresh or Abandon. Branch alone: inspect and repeat Abandon on a stable observation, or restore the PR and refresh. Both absent: release to publish or abandon. |
| Multiple or unmarked candidates after a send | Inspect all candidates; Abandon twice with the same set, or restore the displayed marker only on your own PR and Refresh with the intended number. |
| Known PR with publish / ready / merge intent | Refresh. A complete publication stays held from review; incomplete work stays held from verified. Release explicitly. |
| `running`, no mission ID | Refresh attaches an existing mission or checks authorization for exact replay. Release-launch after confirmed absence, even without a key. Restore Studio access or repair an unknown attempt first. |
| `recovery_blocked` | Automatic replay stops. Inspect Studio; Refresh explicitly to retry or attach. Release-launch after confirmed absence. |
| Unknown authority, missing key or missing frozen input | Refresh can attach an existing mission. Otherwise inspect Studio, release after confirmed absence and retry as owner. |
| Unreceived revision whose PR became ineligible | Refund the attempt. A verified merge lands; reopen a closed PR, restore head/target or wait for merge queue removal and refresh. Withdrawn feedback cancels; changed selection requires review and release. |
| `running`, mission ID | Inspection or refresh records the mission result. |
| `merge_queued` without unresolved intent | Refresh after GitHub merges, removes the entry or closes the PR. |
| Held closed PR | Reopen on GitHub, refresh, then queue; or abandon after confirmation. |
| Held confirmed merge | Queue to accept the merge and unblock dependants. |
| Verified merge with edited description | Inspect the title/body, Queue to accept the same observation, or restore the description, refresh and Queue. A different head remains disputed. |
| Unknown verified base | Queue for fresh verification, then publish the verified result. |
| Open PR at 20 attempts, including failed revision | Land the verified work if eligible, or close on GitHub → Refresh → Abandon. |
| Oversized outstanding feedback | Inspect the identified event and PR. Revise manually or correct the feedback, refresh and release. |
| Held unexpected target, head or disputed merge | Restore the verified target/head and refresh; close and abandon unwanted work, or abandon a confirmed disputed merge. |
| Failed, verified, queued or held unpublished work, even at 20 attempts | Abandon to unlock conflicts and settings. History and attempt count remain. |
| `held` from review / verified | Queue to release to that status. |
| Other `held`, `failed`, `backlog`, `closed` issue | Sync a reopened issue. Queue or retry within budget. Increase the limit if possible. Exhausted items without work hold no keys. |
| `queued` | Hold, or dispatch when dependencies, conflicts, capacity and policy allow. |
| `verified` | Publish, revise or hold. Unknown verified base requires fresh verification. |
| `review` | Ready, revise, merge or hold. Failed revision candidates stay in history and never authorize a merge. |
| `merged` | Terminal; dependants may proceed. |
| Missing checkout | Refresh through GitHub or validate a replacement checkout. Frozen publication targets stay unchanged. |

## Backlog sync and reconciliation

`sync_issues` must return every open issue. Each one creates or updates its item (title, body, labels, link).
Until you edit an item, its priority comes from its labels (`P0`/`P1`/`high`/`urgent`/`critical`/`blocker` → high,
`P3`/`P4`/`low`/`minor`/`trivial` → low, else medium), and its dependencies from "depends on #N" / "blocked by #N"
in the body (only issues of the backlog; an edge that would close a cycle is dropped). An item whose issue is no
longer open becomes `closed` if it is idle (`backlog`, `queued`, `held`, `failed`, with no unlanded work); one with
work under way gets a note and a closure flag checked inside the automatic claim. Check at most 16 missing issues
per sync with a shared 60-second deadline. Stop on the first failure and rotate the next batch; errors preserve state.
Reopening restores the prior status, including holds and queued selections.

Periodic sync is opt-in per repository (`auto_sync`), every `SYNC_SECONDS` (30 minutes). A failed sync is kept
in the repository's `error` and is not retried before the next interval.

## Scheduling

The scheduler (`start(app)` in the app lifespan, one pass every `TICK` = 30 s, `tick(app)` for tests) works per
repository, in this order: periodic sync; inspect running missions; re-send lost launches; check pull requests;
automation (below); dispatch. One repository's failure never stops the others.
Up to eight repositories run independently, with one pass at a time per repository and batches of up to 16 per
action. The five-second inspection loop only records mission results. Repository passes handle subsequent PR
reads. All inspection paths share an item guard. Read deadlines never wrap GitHub writes.

**Dispatch** launches queued items while fewer than `concurrency` run and the repository is not paused and has a
team. Order: priority, then items with one of the repository's `labels`, then revisions, then issue number (tasks
after issues), then age. A blocked item is skipped (not the queue) and its `detail` says why:

- **dependencies**: each item in `depends_on` must be `merged`;
- **conflicts**: no other item sharing a conflict key may have *unlanded work*: `running`, `verified` or `review`,
  or work awaiting landing, even on a closed PR, until explicitly abandoned.
- **eligibility**: check every GitHub assignment, revision and retry, including replay after confirmed receipt
  absence. Explicit Queue overrides automatic selection and the label filter. All assignments require an open,
  unlocked issue in the original repository. A failure holds from `queued` without spending an attempt. Reasons:
  - `Issue closed during dispatch; reopen the issue on GitHub and sync`
  - `Issue is closed, locked or unavailable here; reopen the issue on GitHub and sync, or restore access in this repository`
  - `Issue labels no longer match automatic selection; queue it yourself to override the label filter`
  - `Automatic selection changed; queue it yourself to override the label filter`
  - `Held: could not confirm the issue on GitHub: {error}`

**Attempts.** Each launch is an attempt. The claim stores `attempt + 1`, `run_key = <item id>:<attempt>`,
`status: running` and a `missions` entry (`kind` `run` or `revision`, `status: launching`) *before* calling
`launch`; the adapter gets `run_key` as its idempotency key. The mission id is stored when `launch` returns. A
launch timeout keeps the original attempt running. Check the receipt before replay, even when paused. Attach an
existing mission. Without a receipt, `_first_execution` applies the same policy, issue, team, capacity,
dependencies, conflicts, budget and PR checks as dispatch. Require the open PR at the published head and
verified target, outside the merge queue, with selected events still outstanding. Use the exact frozen input
on success. Refund an invalid claim. A deleted mission or unknown authority requires inspection.
A rejected initial launch fails the attempt. Failed replay retains `running`, its slot, keys and frozen input;
inspect Studio and refresh to retry the same identity. Attempts are never reset, across retries, revisions and fresh restarts. An
item at `max_attempts` is not launched, not retried, not revised (409 `ATTEMPTS_EXHAUSTED` for your actions):
raise the repository's `max_attempts` to go on. `missions` keeps every attempt's mission id for later use.
Before claiming an attempt, a positive `token_limit` checks [usage](ENGINEERING_USAGE.md) across all previous
missions. A missing project yields incomplete usage. Exhausted or incomplete token counts hold the item without consuming an attempt. Zero disables this check.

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
  is selected again at dispatch. Cancel a withdrawn request. Mark only whole events that fit the worker's 3,000
  characters, always reserving room for the base instruction. Count only delivered `missions[].events`;
  rejected attempts clear their selection and retry selects again. Rank all fitting observations first, base
  and CI first within that group, before retaining 128. The summary reports omissions and oversized events.
  If nothing outstanding fits, hold for owner review. Owner instructions consume no GitHub events.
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
verified SHA, PR number, publication title/body fingerprint and timestamp). Each write records its step and rechecks policy, including after quota
waits. A policy change can stop the operation with 409 `POLICY_CHANGED`. Refresh and writes are serialized.
Only a persisted mutation step starts publication protection. A preflight error or restart before the first
step holds the verified work and clears the active operation. After a recorded send, any unconfirmed outcome
retains intent, invalidates approval and CI, and holds the item.
Refresh reads the remote branch and marked PR for publication, the draft flag for ready, and the queue and
merge state for merge. Unconfirmed results require owner inspection and release after reconciliation. Failed
reads preserve the original publication proof. Until positive identification or absence, freeze branch,
verified SHA and payload fingerprint. Retain the proof for later checks even after observing both absent or
identifying an incomplete PR. The public `intent` shows only an active operation. Consume `intent.confirmation`
before the next read, including the final Abandon or Queue accepting a merge. Compare branch and remote SHA,
PR identity/state/head/target, edited payload digest or sorted candidates, ignoring timestamps, CI and prose.
Acceptance requires current ownership (number, repository, branch and marker), verified target and exact head.
If the marker was removed, restore it and refresh or confirm detachment after inspection. A matching restored
payload advances the lease on Refresh; accepting an edited description advances it only at acceptance.
Only Refresh and Abandon resolve this protection. Neither action releases a hold to automation.
If the original fingerprint is missing, discovery can establish a PR address but cannot certify the payload.
Release to verified and publish to repair it, or close the PR, refresh and abandon.

### Recovery messages for clients

These templates use braces for observed values. A successful Abandon that cleared work returns
`Abandoned; queue to start over` with `held_from: backlog`. A successful observation can also return a held
item with its work intact. Inspect the returned state before reporting abandonment.

| Decision | Message |
| --- | --- |
| 409 `PUBLICATION_PENDING` | `Publication unresolved; refresh or abandon before changing this item` |
| 409 `BAD_STATUS` for a PR selection | `Choose a positive PR number only when refreshing an unidentified publication` |
| 409 `ISSUE_CLOSED` | `Issue closed; reopen the issue on GitHub and sync` |
| 409 `ENG_GH_MERGED` on Queue | `Merge unconfirmed; refresh before accepting or abandoning it` |
| 409 `LAUNCH_UNKNOWN` | `Cannot establish the launch attempt; repair the reservation before checking Studio` |
| Confirmed missing launch, with or without key | `Launch released after Studio confirmed no mission; retry to continue` |
| Replay refused | `Automatic launch no longer authorized; queue it yourself` or `Assignment settings changed; review the repository and queue again` |
| No evidence | `Publication unresolved; GitHub did not confirm the absence of pull requests` |
| Branch alone | `No PR found for {branch} (branch {sha}); refresh or abandon after checking GitHub` |
| Both absent | `No PR found for {branch} (branch missing); release to publish or abandon` |
| Complete publication | `PR #{number} was found; release to continue, or close it on GitHub before abandoning` |
| Incomplete publication | `Publication incomplete: expected {commit}, branch {sha or missing}, PR head {sha or missing}; inspect GitHub before release` |
| Changed closed head | `PR #{number} closed without merging; head {sha} differs from published {sha or unknown}; inspect GitHub before abandoning` |
| Ready confirmed on hold | `Ready for review; release to continue` |
| Merge confirmed on hold | `Verified merge found; release to accept the merge` |
| Oversized event | `Feedback {id} exceeds the revision budget; review {pr_url} and revise manually` |
| No outstanding feedback | `No new feedback remains; revision cancelled` |
| Truncated summary | `{count} feedback observations omitted; see {pr_url}` |

Running items keep running. Recovery uses `lookup_attempt(app, repo_id, item_id, attempt)` and, if permitted,
replays the exact frozen input with the **same** `run_key`.
In-memory guards (items with a call in flight, repositories being synced) start empty after a restart.

### Reason codes

The queue stores the code and detail together. An empty string means ordinary progress. Use `issue_closed`
independently of the last reason; a later sync may reopen the issue while preserving a hold. A reason is a
diagnostic, not permission to bypass an active operation or the protections above.

| `reason_code` | Meaning and owner action |
| --- | --- |
| `owner_hold` | You held the item. Queue to release. |
| `abandoned` | Associations cleared. Queue to start over within budget. |
| `issue_closed` | Closed by sync. Reopen and sync. |
| `dispatch_closed` | Closed during dispatch. Reopen, sync and queue. |
| `issue_unavailable` | Closed, locked or unavailable in this repository. Restore access, unlock or reopen, then sync. |
| `issue_read_failed` | GitHub eligibility unknown. Restore access and queue. |
| `issue_labels` | Issue labels no longer qualify. Queue explicitly to override. |
| `selection_changed` | Repository filter changed. Review labels and queue explicitly. |
| `authority_changed` | Automation no longer authorized. Queue explicitly. |
| `settings_changed` | Assignment inputs changed. Review settings and queue again. |
| `blocked` | Lost claim cannot start. Check capacity and ordering, then queue. |
| `dependency` | Wait for required items to merge. |
| `conflict` | Land or abandon conflicting work. |
| `budget` | Usage incomplete or limit reached. Check usage and limits before queueing. |
| `attempts_exhausted` | Raise Max attempts if possible or finish/discard existing work. |
| `team_unavailable` | Choose an available team and queue. |
| `base_fetch_failed` | Fix checkout, remote or base and queue. |
| `launch_timeout` | Launch outcome unknown. Wait for reconciliation or refresh. |
| `launch_failed` | Studio rejected the launch. Fix the cause and retry. |
| `launch_released` | Studio confirmed no mission. Retry within budget. |
| `attempt_unknown` | No trustworthy positive attempt. Repair the reservation before lookup. |
| `studio_unavailable` | Cannot confirm receipt. Restore Studio access and refresh. |
| `recovery_blocked` | Missing identity, authority or mission. Inspect Studio, refresh or release. |
| `replay_failed` | Studio rejected replay. Inspect Studio and refresh or release. |
| `snapshot_missing` | Frozen input unreadable. Inspect Studio and release if absent. |
| `mission_read_failed` | Restore Studio access and refresh. |
| `mission_failed` | Review the mission diagnostic and retry or abandon. |
| `base_unverified` | Mission did not verify the pinned base. Retry. |
| `feedback_oversized` | No pending event fits. Review the PR and revise manually. |
| `feedback_withdrawn` | Nothing left to revise. Continue review. |
| `feedback_changed` | Selection changed before replay. Refresh and release for reconsideration. |
| `feedback_exhausted` | Feedback awaits an attempt. Review limits or finish the PR. |
| `revision_changed` | PR no longer matches the assignment. Restore it, refresh and queue. |
| `revision_read_failed` | PR unavailable before launch. Restore access, refresh and queue. |
| `finished_read_failed` | PR unavailable after revision. Refresh before release. |
| `pr_read_failed` | Scheduled check failed. Resolve the diagnostic and refresh. |
| `base_unknown` | Verified base unknown. Queue for fresh verification. |
| `target_changed` | Wrong or unknown PR target. Restore the verified base and refresh. |
| `head_unverified` | Verification, publication and head disagree. Check the branch and refresh. |
| `head_changed` | Head differs from the lease. Inspect GitHub and restore the published head. |
| `pr_closed` | Reopen and refresh or confirm Abandon. |
| `closed_head_changed` | Inspect the unexpected closed head before confirming Abandon. |
| `pr_reopened` | PR reopened. Release to resume. |
| `pr_restored` | PR matches again. Release to resume. |
| `merge_queued` | Wait for GitHub, then refresh. |
| `merge_disputed` | Merge does not prove publication. Inspect GitHub and refresh or confirm Abandon. |
| `merge_confirmed` | Queue to accept after another read. |
| `merge_description_changed` | Verified head merged with edited description. Inspect and Queue to accept. |
| `merge_failed` | Resolve GitHub's refusal and refresh before merging again. |
| `automatic_merge_failed` | Inspect the failed merge, refresh and release. |
| `ready_failed` | Inspect the refusal and refresh before marking ready again. |
| `ready_confirmed` | Ready confirmed on hold. Release to resume. |
| `operation_unconfirmed` | GitHub did not confirm Ready or Merge. Inspect before release. |
| `operation_uncertain` | Write may have been sent. Refresh to reconcile. |
| `github_error` | Inspect GitHub's diagnostic and refresh. |
| `identity_unconfirmed` | Conflicting reads or missing ownership. Verify identity and refresh; inspect candidates before detaching. |
| `confirmation_pending` | Previous merge confirmation withdrawn. Refresh again. |
| `publication_refused` | Nothing sent. Correct the diagnostic, release and publish. |
| `branch_taken` | Name already in use. Queue a new attempt or abandon. |
| `publication_pending` | Publication identity frozen. Refresh or abandon. |
| `absence_unconfirmed` | No reliable absence evidence. Refresh. |
| `branch_only` | Inspect the remote branch, refresh or repeat Abandon. |
| `publication_absent` | Both absent. Release to publish or abandon after another check. |
| `publication_found` | PR recovered. Release, or close it before abandoning. |
| `publication_incomplete` | Check the publication, refresh after repair or release to republish. Inspect disputed merges before abandonment. |
| `candidate_confirmation` | Inspect all candidates. Abandon again to detach only if unchanged. |

## Tests

`tests/backend/test_engineering.py` replaces both adapters with fakes in `sys.modules` (no GitHub or Agent Force
call is ever made) and drives the scheduler with `q.tick(app)` (`TICK` and `INSPECT_SECONDS` raised so the background loop never runs
during a test). Restart cases stop the app and start a new one on the same state folder.
