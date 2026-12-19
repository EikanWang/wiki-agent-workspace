# Engineering queue (implementation)

How the Engineering backend works: persistence, routes, the scheduler, automation and restart handling. The
code is `backend/app/engineering.py` (routes) and `backend/app/engineering_queue.py` (everything else). The tables
are `engineering_repos` and `engineering_items` ([SCHEMA.md](SCHEMA.md)). Runs and GitHub go through two adapters,
imported only when used:

| Adapter | Functions (all `async`) |
| --- | --- |
| `backend/app/engineering_force.py` | `teams(app) -> [{store, project_id, project_name, team_id, name, description, provider, rehearsal}]` (every ready Studio store); `launch(app, repo, item) -> mission id`; `inspect_mission(app, repo, item) -> {status: running / failed / verified, detail, commit, branch, base_sha, evidence}`, both in the store `repo.studio_store` (empty or absent: the configured one) |
| `backend/app/engineering_github.py` | `sync_issues(repo) -> [{number, title, body, labels, url}]` (every open issue); `eligible(repo, item) -> bool`; `publish(repo, item) -> {pr_number, pr_url, pr_base, published_sha}`; `check_pr`, `ready` and `merge` return [PR observations](ENGINEERING_GITHUB.md) |

`repo` and `item` are the full public dictionaries below. A missing adapter is reported, never fatal: `GET` lists
it in `errors`, a sync answers 502, dispatch holds the item before claiming an attempt.

## API

All under `/api/v1/engineering`, for the server's owner signed in with GitHub only (`require_owner`; anyone else
gets 403, a server without `gh` 503). Mutations need the CSRF token like every other route.
If startup recovery fails, `recovery_failed: true` means scheduling is off and Engineering is read-only.
GETs still work. Every item has `actions: []`. All Engineering POSTs and DELETEs return HTTP 503
`ENG_RECOVERY_FAILED`: `Engineering recovery failed. Scheduling and changes are disabled until restart.`
Inspect the startup log, correct the failure and restart. No interrupted operation can be accepted in this state.

| Route | Does |
| --- | --- |
| `GET ""` | `{repos, items, teams, default_store, stores: [{name, ready}], errors?, recovery_failed: boolean}`. `default_store` is the configured Studio store (`[studio] store`), `stores` every Studio store (workspace). |
| `GET /projects?store=` | `{projects: [{project_id, name}], live_enabled, providers}` for editable projects of the Studio store `store` (empty: the configured one) and live agent CLIs. |
| `POST /teams` `{store?, project_id, name?, provider?, model?, variant?}` | `{store, project_id, project_name, team_id, name, description, provider, rehearsal}`, in the Studio store `store` (empty: the configured one). Without a provider, a rehearsal team with simulated replies (`model` and `variant` are ignored). `variant` is the live model's reasoning level (empty: its default); an invalid level is refused (422). |
| `POST /repos` `{slug, path, base}` | Adds a repository (`owner/name`; an absolute Git checkout; a branch name). 409 if the slug is added already. |
| `POST /repos/{id}` | Partial settings: `path`, `base`, `studio_store` (a Studio store name; empty: the configured one), `project_id`, `team_id`, `setup`, `mode`, `paused`, `concurrency` (1–16), `max_attempts` (1–20), `token_limit` (nonnegative integer), `labels`, `auto_sync`. Unknown keys: 400. |
| `POST /repos/{id}/triage` `{ids}` | `{suggestions}` for up to 40 selected items in this repository. Applies no edits. |
| `GET /repos/{id}/usage` | `{items: {item_id: {tokens, tokens_complete, cost_usd, complete, reasons}}}` for items with missions. Unknown counts and costs are null. |
| `DELETE /repos/{id}` | Removes it and its items (409 while a run or GitHub action is under way). |
| `POST /repos/{id}/sync` | Full backlog sync now (409 while one runs; 502 on failure, kept in `error`). |
| `POST /repos/{id}/replace-checkout` `{path}` | Change only the path after validating the same GitHub remote, outstanding commits and verified base ancestry. Deepen a shallow clone if the history is missing. No running mission or active item operation on outstanding work. Returns the repository. |
| `POST /repos/{id}/tasks` `{title, body, queue?}` | A task in your own words. An empty title takes the first line of the text. Queued unless `queue: false`. |
| `POST /repos/{id}/dispatch` `{ids?, observation?: {id: token}}` | Apply Queue to listed items or the backlog. Returns `{queued, released, merged, skipped: [{id, code, message}], statuses: {id: status}}`. The first three arrays contain IDs transitioned to queued, verified/review, and merged respectively. Unchanged items use their `reason_code` and `detail` as code and message; refusals use the API error. `statuses` maps each selected ID to its resulting status (null if deleted concurrently). |
| `POST /items/{id}/{action}` | `queue`, `hold`, `retry`, `abandon`, `release-launch`, `publish`, `ready`, `refresh`, `merge`, `revise` `{feedback}`, `edit` `{priority?, depends_on?, conflicts?}`. Returns the item. |

**Repo**: `id, slug, path, base, studio_store, project_id, team_id, setup, mode, paused, concurrency, max_attempts,
token_limit, labels, auto_sync, error, synced_at`.
**Item**: `id, repo_id, source, title, body, number, url, labels, priority, depends_on, conflicts, status, held_from,
detail, mission_id, missions, attempt, run_key, commit, branch, base_sha, evidence, pr_number, pr_url, pr_state, ci,
feedback, revision_instructions, feedback_omitted, feedback_oversized, attempts_left, reason_code, issue_closed, head_sha, published_sha, approved, pr_base, merge_queued, intent, launching, publication_pending, marker, candidates, observation, observation_data, actions, abandoned_prs, created_at, updated_at`.
`observation_data` is the exact stored confirmation object, `{}` when empty. The token covers `id`,
`[attempt, branch, commit]` and this object. It contains `candidates`, `absent: true`, or the PR fields
`pr_number, pr_url, pr_state, head_sha, pr_base, marked`, plus optional `payload` (incomplete description
digest) and `remote_head`. Show `remote_head` separately from the PR head: omitted means unread, null
means the branch is absent, a string is its live SHA. `abandoned_prs` retains observed live heads.
`actions: string[]`: an action is listed when the route admits it and, by what the server has stored,
the call would change the item or perform a read that can. A call the stored state already shows to be
a no-op or a policy refusal is not listed. The names are `queue`, `hold`, `retry`, `publish`,
`refresh`, `merge`, `revise`, `edit`, `ready`, `abandon`, `release-launch`. Render controls from this field.
Admission assumes valid input; GitHub, Studio and execution checks can still fail. Busy items list no actions.
`observation: string` is an opaque digest of this item's work and confirmation, empty without evidence. Freeze
the token displayed when opening a dialog. Send `{observation: token}` on Queue (including Release) or Abandon,
and a map keyed by item ID on dispatch. Do not substitute a later token. A missing or superseded token cannot
confirm a merge or discard observed work. HTTP 200 returns the current status and `observation_stale`; inspect the latest
item before resubmitting. The matching token still requires a matching fresh read. First discovery and local
abandonment without a remote observation require no token. Candidate detachment still needs two Abandon reads.
Every nonempty Queue token is checked, including on bulk dispatch, even after work was abandoned. A stale
request does no GitHub read and preserves approval, CI and check time. Outside a current confirmation hold
the stale diagnostic is response-only, so the new work retains its own admission and diagnostic.
`marker` is the exact sanitized PR marker string, also returned as `details.marker` on discovery errors.
`feedback_oversized` counts distinct outstanding events too large for a revision, including those outside the
stored window, even when other events fit. `attempts_left` is the nonnegative remaining count under both
the repository limit and the hard cap of 20. Both counts are integers and default to zero when exhausted.
`candidates` lists the current `{pr_number, pr_url, pr_state, head_sha, pr_base, marked}` sorted by number,
or `[]`. `marked` means ownership matched. A recorded PR is checked by number, even if others share its branch.
`issue_closed` is the last synced closure flag (boolean). `feedback_omitted` counts observations missing
from the summary (integer, normally zero). Use `reason_code` for decisions; `detail` is display text.
`launching` is true for a running reservation without a mission while the server is launching or reconciling it.
`publication_pending` marks a possible first publication without a PR number. `abandoned_prs` lists
`{attempt, pr_number, pr_url, pr_state, head_sha, pr_base, detail, marked?}` in abandonment order.
`pr_base` is the branch reported by GitHub (empty before a read); `merge_queued` is true while a merge awaits
confirmation. Each mission includes its originating `store` and `project_id` (an older entry without `store` is in
the configured store); usage and token limits sum across stores and projects.

A team requires a project (400). Dispatch confirms the team is available in that store and project before spending
an attempt. Fresh queued work takes the Studio store, team, checkout, base and setup at launch. An attempt stays in
the store it was claimed in: its history entry and frozen launch input name it, so recovery, inspection and usage
read that store after the repository chose another. A lost launch is never re-sent to another store: when the
repository's store changed meanwhile, the item is held with `settings_changed`. Changes to base or checkout
return 409 `REPO_BUSY` while work is running or unlanded, including queued revisions. Setup changes affect
subsequent attempts. Dispatch fetches the scoped remote base and freezes its SHA in the launch snapshot. Failure
holds the item without an attempt. Revisions also check the PR before launch, start from its published head, and
must include the fresh base.

## Item life cycle

```
backlog ─queue→ queued ─launch→ running ─┬→ verified ─publish→ review ─merge→ merged
   ↑                ↑                    └→ failed ─retry→ queued        │
 (sync)             └──── revise (feedback) ─────────────────────────────┘
any idle status ─hold→ held ─queue→ (back where it was, or queued)      issue closed → closed
```

- **queue**: from `backlog` (starts fresh), `failed`, or `held` (release to `verified`, `review` or confirmed
  `merged`, otherwise `queued`). Acceptance rechecks GitHub and can return a new hold. Bulk dispatch uses the
  same transition. Queue on queued work returns 200 unchanged, preserving automatic selection and authority.
  Reopen a closed issue and sync before starting another assignment.
- **hold**: any status but `running`, `merged`, `closed`. A hold prevents automatic writes. Repeating Hold
  on either a system or owner hold returns 200 unchanged. Both this and repeated Queue are omitted from `actions`.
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
- **merge**: a `review` item whose pull request is `open` at the verified commit. Offer only with passed CI,
  no unresolved feedback and, in `automatic` mode, approval of this head. Direct calls still check GitHub
  even when stored CI, feedback or approval would hide Merge. GitHub may queue the merge; the item stays in review until GitHub confirms it merged.
  A live policy refusal stores the latest complete status, including CI, approval, feedback and check time.
  A partial PR read or unresolved write clears approval and check time and makes CI `unknown`, including on identity holds.
- **revise**: finished work (a branch or pull request) with your feedback (or the pull request's): queued as a
  revision. `revision_instructions: string` holds the pending owner text, empty when none. The worker gets
  it as `feedback` with any base instruction. The public `feedback` remains the observed GitHub summary.
  **K:** Refresh updates feedback, events and counts even while queued. Instructions survive Hold, missing
  receipt, PR closure, read failure and release until delivery, replacement or abandonment. Automation cannot replace them.
  Hold → Queue gives the owner dispatch authority while retaining an automatic revision's obligation to select
  current outstanding feedback at first execution. Explicit Revise replaces that obligation.
- **edit**: priority, dependencies (same repository, never a cycle: 409), conflict keys. Sets `pinned`: syncs no
  longer change those three. Reject publication freeze (`PUBLICATION_PENDING`), busy or interrupted actions
  (`ITEM_BUSY`) and pending merge (`ENG_GH_MERGE_QUEUED`), all 409. Idle metadata edits do not release holds.

Actions on an item with a run or GitHub action in flight answer 409 `ITEM_BUSY`.

### Owner admission

Refresh is offered for a running launch, a PR number or current publication evidence, never after merge.
With no mission and no known attempt it can record `attempt_unknown` once. Refresh with nothing to read
or change returns 200 unchanged. Only an unidentified frozen publication accepts an explicit PR number.
Publish, Ready and Merge are hidden on a known PR target mismatch. Publish is also hidden for a closed PR
or one merged at a different head. Direct calls still check current remote state. For Retry, Revise, Edit,
Abandon and Release launch, admission alone determines visibility. A valid metadata edit can change even
a closed or merged item. Offer Edit there under the same protections.

`GitHubCondition` in `REASONS` marks a hold requiring another read. The rules below overlap; the first
protection wins. `queue` includes ordinary release. A confirmation of a verified merge is a separate,
token-checked read through `queue`. `refresh` and eligible `abandon` remain available while idle.

| Protection or codes | Blocked actions |
| --- | --- |
| In-flight request or launch | All until it finishes. |
| Frozen publication or unresolved operation (`publication_pending`, `absence_unconfirmed`, `branch_only`, `operation_uncertain`) | Everything except Refresh and eligible Abandon while frozen or in flight remotely. |
| GitHub merge queue (`merge_queued`) | Queue, Retry, Revise, Publish, Ready, Merge and Edit. |
| `head_changed`, `head_unverified`, `target_changed`, `pr_closed`, `closed_head_changed`, `merge_disputed` | Queue, Retry, Revise, Publish, Ready, Merge. |
| `identity_unconfirmed`, `candidate_confirmation`, `confirmation_pending`, `github_error`, `revision_read_failed`, `finished_read_failed` | Same six actions. Recover ownership, access or consistency, then Refresh. |
| `observation_changed`, `observation_stale` | Same six except Queue to confirm a currently verified merge with the displayed token. Positive absence still allows normal release and revision. |
| Closed issue or zero `attempts_left` | Queue for new work, Retry and Revise. Existing verified work can still land. |

A successful read of a restored open PR changes an ordinary condition hold to `pr_restored`. Reopening a
closed PR gives `pr_reopened`; an interrupted operation or publication gets its own reconciliation result.
Confirmed absence followed by an unreadable GitHub response freezes publication again. Refresh is still
available even with `github_error`. An identified incomplete publication can be released to repair it.

### States and exits

Apply the first matching protection before the ordinary status. `refresh` is read-only for PRs.

| State or protection | Exit |
| --- | --- |
| Active operation | Wait for completion or interruption, then refresh. |
| Pre-send refusal | On first publication, correct the diagnostic, release and publish. With retained proof, Refresh or confirm Abandon until identified or both absent. |
| `branch_taken` | Queue a new attempt on a new branch or abandon. |
| Previous assignment's private proof | Retired at replacement. Publish new verified work; Refresh appears only with current evidence or a running launch. Check delayed PRs on the old branch directly on GitHub. |
| Current unresolved publication | Refresh or Abandon to discover the PR and branch. No replacement until identification or positive absence. |
| Branch only | Includes a Publish retry that finds a taken branch after an earlier send. Inspect and repeat Abandon against a stable branch or restore the PR and refresh. |
| Both absent | Release to publish, revise to replace, or abandon after another read. A new read consumes this permission before contacting GitHub, even across restart. |
| Ambiguous publication candidates | Also applies on retry with retained proof. Inspect all candidates; Abandon twice with the same set, restore ownership and Refresh by number, or Refresh after renewed positive absence. |
| Recorded PR lost ownership, including interrupted Ready or Merge | Refresh after restoring ownership or Abandon twice by number. Detachment clears the operation without satisfying dependants. |
| Pending candidate confirmation | Equal scheduled and explicit reads preserve it even when paused. Repeat Abandon to detach. |
| Changed observation | Inspect the new evidence. Changed candidates found by Refresh or scheduler need two Abandons; Abandon itself counts as the first read of a changed set. |
| Stale dialog | Inspect current evidence. Use its token for Queue on a verified merge or Abandon on detachable work. A retired assignment cannot be queued from the old dialog. |
| Failed or contradictory read | Restore consistent access and refresh for new evidence, including any required live branch lookup. Release a queued manual revision to deliver the original instructions. |
| Identified incomplete open publication | Repair and refresh, release to verified to republish, or close and refresh before Abandon. |
| Recovered complete open publication | Release to review. |
| Interrupted Ready or Merge, owned open PR | Refresh, inspect the result and release. Close on GitHub before abandonment. |
| `running`, no mission ID, existing mission | Refresh to attach, including without a key. |
| No receipt, intact assignment | Refresh for authorized exact replay or Release launch after confirmed absence. |
| Studio unavailable | Restore access and refresh. The reservation stays live. |
| Unknown attempt | Refresh can record `attempt_unknown` once. Repair the reservation before lookup. |
| `recovery_blocked` | Automatic replay stops. Inspect Studio; Refresh explicitly to retry or attach. Release-launch after confirmed absence. |
| Unknown authority, missing key or damaged frozen input, no mission | Confirm absence, Release launch, Retry as owner for a replacement attempt. |
| Unreceived revision | Refund on ineligibility. Apply the current PR state below. |
| Refunded, rejected or released feedback assignment without receipt | Refresh and Queue or Retry as eligible. Select outstanding events again. Explicit Revise overrides selection. |
| Withdrawn feedback | Cancel the automatic revision and continue review, including after Hold → Queue. |
| Selected event changed | Inspect feedback, refresh and release. |
| `running`, mission ID | Inspection or refresh records the mission result. |
| `merge_queued` without unresolved intent | Refresh after GitHub merges, removes the entry or closes the PR. |
| Queue entry removed while verified | Refresh clears the reason. Publish the verification or revise. |
| Queue entry removed while failed | Refresh clears the reason. Retry within budget or revise. |
| Held closed PR | Reopen on GitHub, refresh, then Queue to resume any pending owner revision, including after a refunded launch; or abandon after confirmation. |
| Held confirmed merge | Queue to accept the merge and unblock dependants. |
| Incomplete publication merged with edited description | Inspect the title/body, Queue to accept the same observation, or restore the description, refresh and Queue. |
| Complete publication merged after ordinary edits | Refresh lands the verified head. A pre-existing owner hold still requires Queue. |
| Unknown verified base | Queue for fresh verification, then publish the verified result. |
| Open PR at 20 attempts | Land eligible verified work, or close on GitHub → Refresh → Abandon. |
| Failed revision at 20 attempts | Close on GitHub, refresh and abandon. An unverified candidate never authorizes landing. |
| Oversized outstanding feedback | Inspect the identified event and PR. Revise manually or correct the feedback, refresh and release. |
| Unexpected target | Restore the verified base and refresh. |
| Unexpected open head | Restore the published head and refresh or close and confirm abandonment. |
| Disputed merge | Inspect and confirm Abandon. Dependants remain blocked. |
| Idle unpublished work at the limit | Abandon to unlock conflicts and settings. History and attempt count remain. |
| `held` from review / verified | Queue to release to that status. Hold is omitted on all held items. |
| Closed issue | Reopen on GitHub and sync before new work. |
| Other `held` | Queue within budget. Retry is also available from failed. |
| `failed` | Retry within budget or abandon outstanding work. |
| `backlog` | Queue explicitly or through authorized selection. |
| Exhausted without work | Raise the limit if possible. No conflict keys remain. |
| `queued` | Hold, or dispatch when dependencies, conflicts, capacity and policy allow. Queue is omitted. |
| `verified` | Publish, revise or hold. Unknown verified base requires fresh verification. |
| `review`, draft | Ready, revise or hold. |
| `review`, open | Merge when the verified head passes CI with no feedback and any required approval. A live refusal updates eligibility. Refresh, revise or hold. Failed revision candidates stay in history and never authorize a merge. |
| `merged` | Terminal; dependants may proceed. Edit metadata only. |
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
  - `Issue labels no longer match automatic selection`
  - `Automatic selection changed`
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
increase the repository's `max_attempts` if below 20. `missions` keeps every attempt's mission id for later use.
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
  rejection, release without receipt and refund clear their selection and the next assignment selects again.
  Check replay against all outstanding keys before truncation. Rank all fitting observations first, base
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

**I:** Publish, Ready, Merge, launch checks, Refresh, Abandon and the scheduler reconcile candidate evidence
identically. Lost ownership holds a recorded PR for inspection. A publication with retained proof freezes
again, including during preflight. Only a first collision without any possible write allows a new branch.
Only owner Abandon starts detachment; the decision stage is outside the token.

Publish, ready and merge persist intent (operation, attempt key, repository, target, branch, previous head,
verified SHA, PR number, publication title/body fingerprint and timestamp). Each write records its step and rechecks policy, including after quota
waits. A policy change can stop the operation with 409 `POLICY_CHANGED`. Refresh and writes are serialized.
Only a persisted mutation step starts publication protection. A preflight error or restart before the first
ever send holds the verified work and clears the active operation. A retry with current proof reconciles
branch collisions, candidates and unreadable results just like Refresh. After a recorded send, any unconfirmed outcome
retains intent, invalidates approval and CI, and holds the item.
Refresh reads the remote branch and marked PR for publication, the draft flag for ready, and the queue and
merge state for merge. Unconfirmed results require owner inspection and release after reconciliation. Failed
reads preserve the original publication proof. Until positive identification or absence, freeze branch,
verified SHA and payload fingerprint. Retain the proof for later checks even after observing both absent or
identifying an incomplete PR. **G:** Bind all proof to `[attempt, branch, verified commit]`. Revise, Retry,
fresh Queue, claim and replacement mission results retire it. A delayed PR on a retired branch falls outside
Engineering tracking; inspect it manually on GitHub. Releasing the same verification preserves its proof.
The public `intent` shows only an active operation. **H:** Consume `intent.confirmation`
before the next read, including the final Abandon or Queue accepting a merge. Compare branch and remote SHA,
PR identity/state/head/target, incomplete payload digest or sorted candidates, ignoring timestamps, CI and prose.
A missing branch is distinct from an unread branch. Automatic reads preserve pending confirmation on equality.
Once confirmation includes a live branch lookup, that requirement stays bound to the work independently
of the consumable confirmation. A failed lookup withdraws the token and the next read must check the branch again.
Acceptance requires current ownership (number, repository, head repository, branch and marker), verified target
and exact PR head. After completion, title and body edits are routine; squash and rebase merge SHAs are irrelevant.
If the marker was removed, restore it and refresh or confirm detachment after inspection. A matching restored
payload advances the lease on Refresh; accepting an edited description advances it only at acceptance.
Only Refresh and Abandon resolve this protection. Neither action releases a hold to automation.
If the original fingerprint is missing, discovery can establish a PR address but cannot certify the payload.
Release to verified and publish to repair it, or close the PR, refresh and abandon.

### Recovery messages for clients

These templates use braces for observed values. A successful Abandon that cleared work returns
`Abandoned` with `held_from: backlog`. A successful observation can also return a held
item with its work intact. Inspect the returned state before reporting abandonment.

| Decision | Message |
| --- | --- |
| 409 `PUBLICATION_PENDING` | `Publication unresolved; refresh or abandon before changing this item` |
| 409 `BAD_STATUS` for a PR selection | `Choose a positive PR number only when refreshing an unidentified publication` |
| 409 `ISSUE_CLOSED` | `Issue closed; reopen the issue on GitHub and sync` |
| 409 `ENG_GH_MERGED` on Queue | `Merge unconfirmed; refresh before accepting or abandoning it` |
| 409 `LAUNCH_UNKNOWN` | `Cannot establish the launch attempt; repair the reservation before checking Studio` |
| Confirmed missing launch, with or without key | `Launch released after Studio confirmed no mission` |
| Replay refused | `Automatic launch no longer authorized` or `Assignment settings changed` |
| 409 `ATTEMPTS_EXHAUSTED` | `all {limit} attempts are used ({attempt} made)` |
| Changed confirmation | `GitHub observation changed: {fields}. {current diagnostic}` (live branch: `remote_head {old} → {new}` with SHA, `unread` or `absent`; candidates: `candidate #{number} added`, `candidate #{number} removed`, or `candidate #{number} {field}`) |
| No evidence | `Publication unresolved; GitHub did not confirm the absence of pull requests` |
| Branch alone | `No PR found for {branch} (branch {sha}); refresh or abandon after checking GitHub` |
| Both absent | `No PR found for {branch} (branch missing); release to publish or abandon` |
| Complete publication | `PR #{number} was found; release to continue, or close it on GitHub before abandoning` |
| Incomplete publication | `Publication incomplete: expected {commit}, branch {sha or missing}, PR head {sha or missing}; inspect GitHub before release` |
| Changed closed head | `PR #{number} closed without merging; head {sha} differs from published {sha or unknown}; inspect GitHub before abandoning` |
| Ready confirmed on hold | `Ready for review; release to continue` |
| Merge confirmed on hold | `Verified merge found; release to accept the merge` |
| Oversized event | `Feedback {id} exceeds the revision budget; review {pr_url}` |
| No outstanding feedback | `No new feedback remains; revision cancelled` |
| Truncated summary | `{count} feedback observations omitted; see {pr_url}` |

Running items keep running. Recovery uses `lookup_attempt(app, repo_id, item_id, attempt)` and, if permitted,
replays the exact frozen input with the **same** `run_key`.
In-memory guards (items with a call in flight, repositories being synced) start empty after a restart.

### Reason codes


The queue stores the code and detail together. An empty string means ordinary progress. Use `issue_closed`
independently of the last reason; a later sync may reopen the issue while preserving a hold. A reason is a
diagnostic, not permission to bypass an active operation or the protections above. Offer actions spending a
new attempt only with positive `attempts_left`. Release to existing verified or review work and acceptance of
a verified merge spend no attempt. Reason sentences omit instructions that depend on remaining attempts.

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
| `merge_description_changed` | Only during incomplete publication: verified head merged with an edited description. Inspect and Queue to accept. |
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
| `observation_changed` | Inspect the changed fields and latest evidence before confirming again. |
| `observation_stale` | The GitHub observation changed since it was shown or was not supplied. Inspect the current observation before confirming. |

## Tests

`tests/backend/test_engineering.py` replaces both adapters with fakes in `sys.modules` (no GitHub or Agent Force
call is ever made) and drives the scheduler with `q.tick(app)` (`TICK` and `INSPECT_SECONDS` raised so the background loop never runs
during a test). Restart cases stop the app and start a new one on the same state folder.
