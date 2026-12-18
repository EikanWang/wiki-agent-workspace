# Engineering: the GitHub adapter

`backend/app/engineering_github.py` is the GitHub side of an Engineering item. It reads a repository's open issues,
checks an issue is still eligible for an autonomous run, publishes a verified commit as a draft pull request, reports
the PR's state, marks it ready for review and merges it. Its only state is what the caller persists
(`item["published_sha"]`, `pr_number`, the verified base and write intent). Read remote state before retrying any write.

## Requirements

| Requirement | Why |
|---|---|
| `gh` (GitHub CLI ≥ 2.33; tested against 2.46) on the server's `PATH`, logged in as the server user (`gh auth login`), with `repo` scope (`workflow` too if commits touch `.github/workflows`) | issues, PRs, checks and merges are read and written through the user's own login, under the app's rate limiter ([GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md)) |
| `git` ≥ 2.29 | `fetch --no-write-fetch-head`, `push --force-with-lease`, `worktree`, `remote get-url --push --all` |
| A local checkout (`repo["path"]`) with a remote whose configured URL and push URLs **and** the effective URLs after `url.<x>.insteadOf` / `pushInsteadOf` rewrites all point at `github.com/<repo["slug"]>` over https or ssh (`https://`, `ssh://`, `git@github.com:`) | the adapter pushes only there; otherwise `ENG_GH_REMOTE`. Any remote name works (`origin` is preferred) |
| Push access from that checkout that works non-interactively (credential helper or SSH key) | `GIT_TERMINAL_PROMPT=0`: a prompt fails instead of hanging |
| The item's commit and its `base_sha` present in the checkout, `base_sha` an ancestor of the commit | the commit that was verified is exactly the one published (`ENG_GH_COMMIT`) |

Git runs with `GIT_ALLOW_PROTOCOL=https:ssh` (other transports such as `file`, `git`, `ext` are refused); a
`GIT_ALLOW_PROTOCOL` already set in the server's environment takes precedence (the tests set `file`).

Optional repository keys: `host` (GitHub Enterprise host name, default `github.com`), `merge_method` (`squash`,
`merge` or `rebase`; by default the first one the repository allows, in that order), `mode` (`"automatic"`: `merge`
also requires an approval of the verified head), `labels` (any one, case-insensitive, empty means all issues)
and optional additional `filters` for `eligible` (`labels`: all must be on the issue;
`exclude_labels`: none may be; case-insensitive; any other key is refused with `ENG_GH_INPUT`).

## Functions

All are `async` and take plain dicts. `repo`: `slug` (`owner/name`), `path`, `base` (branch). `item`: `id`, `title`,
`body`, `number` (issue, or `None`), `url`, `commit`, `branch`, `base_sha`, `evidence` (text or JSON-able), optionally
`published_sha` (the commit the last successful `publish` returned; absent before the first), `pr_number`, `pr_url`.
Errors are `ApiError`s: the `ENG_GH_*` / `ENG_GIT_*` codes below, or the usual `GH_*` codes of `gh_limits`
(`GH_RATE_LIMITED`, `GH_AUTH`, `GH_UNCERTAIN`, `GH_ERROR` with GitHub's message, …).

| Function | Does | Returns |
|---|---|---|
| `sync_issues(repo)` | every open issue (REST), paged until the last page (no cap; more than 100 000 raises `ENG_GH_TOO_MANY`), pull requests left out, each issue's comments appended to its body (author and time) | `[{number, title, body, labels: [str], url}]`, oldest first |
| `eligible(repo, item)` | reads the issue again (REST `issues/{number}`) right before an autonomous run: it must still exist in this repository (not transferred — the answer's `repository_url` is checked — or deleted), match `item["url"]` when given, be open, be an issue, not be locked, and pass `repo["labels"]` and any additional `filters` | `bool` (`False` for an item without an issue number) |
| `publish(repo, item)` | pushes the commit to the item branch, then creates the draft PR (`Fixes #number`, evidence, commit, hidden marker `<!-- waw-engineering-item: id -->`) or updates title and body through REST. Shortens the description first and neutralizes closing keywords in copied text. | `{pr_number, pr_url, pr_base, published_sha}` |
| `check_pr(repo, item)` | reads the PR, reviews, threads, comments and head checks | `{pr_number, pr_url, pr_state, pr_base, ci, feedback, feedback_events, head_sha, verified, approved, merge_queued?, remote_head?}` |
| `ready(repo, item)` | marks the draft ready for review, only when it is at the verified commit | verified post-write `check_pr` observation |
| `merge(repo, item)` | confirms the merged PR, including after a lost response | `{pr_number, pr_url, pr_state: "merged", pr_base, head_sha, verified: true}` |
| `fetch_base(repo)` | fetches the scoped remote base into a fresh private ref under `refs/waw-engineering/bases/`, with no configured ref mapping | commit SHA |
| `validate_checkout(repo, commits)` | validates configured and effective remote URLs, required objects and `merge-base --is-ancestor` for verified base/commit pairs, as at publication | `None` |
| `issue_closed(repo, number)` | confirms closure in the original repository | boolean |
| `publication(repo, item)` | read-only recovery of push, creation and revision | remote head and, when found, PR identity, status and completion flag |

**`published_sha`.** Persist the `published_sha` that `publish` returns, and only after it returned. Pass it on the
next `publish`: it is the lease for the push (see Safety), and a commit other than it is a *revision*.
`ready` and `merge` require it to match the verified commit and the observed head.

`check_pr`:

- `pr_state`: `merged`, `closed`, `conflict` (open and `CONFLICTING` with the base), `draft`, else `open`; a state
  GitHub reports that is none of OPEN / CLOSED / MERGED raises `ENG_GH_ANSWER`.
- `ci`, over every check run and commit status of the PR's **head commit** (paged through, any number): `failed` if
  any failed (failure, error, timed out, cancelled, stale, startup failure, action required); else `pending` if any
  is queued / in progress / expected; else `unknown` if any has a state or conclusion the adapter does not know, or
  there are none; `passed` only when every one succeeded, was neutral or skipped **and** GitHub's own rollup for the
  commit is `SUCCESS` (a different rollup wins). Unknown is never green.
- `feedback`, empty when there is nothing to act on: change-request reviews (latest per reviewer), unresolved
  review threads that are not outdated (file:line and up to 50 replies, with a count of the rest), PR comments by
  people (not bots) newer than the head commit, failed checks with their links, and a conflict or "behind the base"
  note.
- `approved`: someone's latest review is an approval **of the head commit**, no reviewer's latest review requests
  changes, and GitHub's review decision is not `CHANGES_REQUESTED` / `REVIEW_REQUIRED`. GitHub's aggregate "approved"
  alone does not count: it may stem from an approval of an earlier commit.

## Safety

- **Scoped pushes.** Only the item branch, only to the remote of the slug (configured and effective URLs), with `--no-follow-tags` and
  `--force-with-lease=refs/heads/<branch>:<published_sha>`: the push succeeds only if the branch is still exactly
  where this item left it. Without `published_sha` the branch must not exist yet. A branch at any other commit —
  a maintainer's fixup on the PR, someone else's branch of that name — is left alone: `ENG_GH_BRANCH_MOVED`
  (details: `remote_head`, `published_sha`; take their commits into the item, verify, publish again) or
  `ENG_GH_BRANCH_TAKEN`. The base branch is never pushed to.
- **Reconcile before replay.** Every call first reads what GitHub shows and continues from there:
  - push: a branch already at the commit is not pushed again; a failed push counts as done only when the branch is
    then seen at the commit, else `ENG_GH_PUSH`.
  - PR: without a recorded number list **every** PR from the branch across all states using REST. Missing
    markers and multiple candidates raise `ENG_GH_AMBIGUOUS` with the expected marker and sorted candidates
    (`details.marker` and `details.candidates`: number, URL, state, head, base and ownership match). Only an empty list gives
    `absent: true`. A recorded or explicitly selected number must identify this branch, repository and marker
    (`ENG_GH_NOT_OURS`). Closed PRs are never replaced. A merged PR must pass the same completion checks.
  - draft: on a revision the PR's draft state is read and set back to draft on every call, not only when this call
    moved the branch, so a revision interrupted after its push still ends as a draft when `publish` is called
    again with the same item. Publishing the already-published commit leaves a ready PR ready.
  - an unclear answer to a write (time-out, 5xx) is reconciled by reading GitHub (REST): `pr create` → the one open
    marked PR at the commit, `pr ready` → the draft flag, `pr merge` → `MERGED` at the commit. If GitHub does not
    show it done, the call fails closed with `GH_UNCERTAIN` and is not sent again.
- **Merge gates.** `merge` refuses a closed or conflicting PR, a head that is not the verified commit
  (`ENG_GH_HEAD`), CI that is not `passed` (`ENG_GH_CI`; a repository without CI cannot be merged by the adapter),
  change requests or any other feedback (`ENG_GH_FEEDBACK`), and in automatic mode a PR without an approval of the
  verified head (`ENG_GH_APPROVAL`). It then marks the draft ready and runs `gh pr merge --match-head-commit
  <commit>`, so GitHub rejects the merge if the branch moved in between. Branch protections (required reviews,
  checks, up-to-date branches, merge queues) are never bypassed (no `--admin`); their refusal comes back as
  `GH_ERROR` with GitHub's message, and the PR stays open (ready).
  After acquiring quota on every merge send, including retries, the adapter checks the target, head, open and
  ready state, queue, approval policy, feedback and CI again. Only the head comparison is atomic with the write.
  GitHub branch protection must enforce other requirements that may change between the final reads and the write.
- **Merged means merged.** `merge` returns only once GitHub shows the PR `MERGED` with the verified commit as its
  head. A merge GitHub queued (merge queue, auto-merge) raises `ENG_GH_MERGE_QUEUED` (HTTP status 202): call again
  later; while it stays queued the merge is not sent again. A PR merged at another head is `ENG_GH_HEAD`.
- **Targeted API calls.** Lookups, edits and status are REST / GraphQL `gh api` calls. `gh pr edit` is not used:
  gh 2.46 queries the retired Projects (classic) fields in it and fails. Only `gh pr create`, `gh pr ready` and
  `gh pr merge` are porcelain. A GraphQL answer with errors is not used to decide (`ENG_GH_ANSWER`).
  **J:** An initial null check rollup means unknown CI. Once pagination starts, every page must include
  the connection, node list, page information, Boolean continuation flag and next cursor when needed.
  Missing data, including a later null rollup, raises `ENG_GH_ANSWER` for the whole read. This applies
  to reviews, threads, comments and checks. Neither merge validation nor replay uses a partial list.
  Cursors cannot recur anywhere in one traversal. Validate fields before using them, including IDs, bodies,
  authors, timestamps, check results, the single dated head commit matching `headRefOid`, and exactly the last
  `min(totalCount, 50)` thread replies. Explicit null authors use a placeholder; null review commits cannot
  approve a head. A null original commit ties feedback to the current head. Empty bodies are distinct from
  missing ones. Only `ref: null` means branch absence; a present ref must have a 40-hex target OID.
  A missing initial check rollup also means unknown CI. Missing or malformed decision fields otherwise
  raise `ENG_GH_ANSWER` (HTTP 502), including on the final validation immediately before merge.
  Ready rechecks ownership, target, verified PR head and publication lease on a lost response and returns
  the post-write state. Contradictions leave the operation unresolved. Draft restoration and lost creation
  also verify ownership, target and commit before accepting the result.
- **Stale branches.** Revision missions start at the PR head, merge the pinned remote base when needed and
  repeat independent verification before publication under the old lease. A different target branch blocks
  publish, ready and merge (`ENG_GH_BASE`); the adapter never retargets a PR. Merge queue entries block writes.
- **Write boundaries.** The queue supplies a private guard invoked before push and each gh mutation after quota
  waits. Once the guard records the write step, a failed confirmation read of any HTTP status leaves the outcome
  unresolved. On timeout or cancellation send SIGTERM to the process group, allow two seconds for cleanup, then
  use SIGKILL on surviving group members even after the leader and its pipes exit. Never unlink another process's lock.
  Send the first signal synchronously in the cancelled frame. If shutdown interrupts the grace period, immediately
  kill the group. Transport close errors and further cancellation cannot skip the final reap; allow up to two
  seconds for the leader before propagating the original cancellation.
- **Real history.** Every Git command in this adapter uses `GIT_NO_REPLACE_OBJECTS=1`. Refuse legacy
  `info/grafts` in scoped checkouts, including during replacement validation and publication.
- **Base refs.** Remove private fetch refs on unclaimed paths. Carry a claimed pin in the frozen launch input
  through replay and inspection; remove it on completion, initial launch rejection, refund or release.
  Use `refs/waw-engineering/bases/<store UUID>/<pin UUID>` for claims. The store UUID lives in `kv_settings`
  under `engineering:pin_store`. Before scheduling fetches prune only this store's orphan UUIDs at actual
  checkout roots. Protect running snapshots across linked worktrees. Leave other stores and legacy unscoped
  refs alone. Log per-path failures and retry next startup. Never prune a parent discovered above a lost checkout.
  When restoring the same installation, keep `engineering:pin_store`. For a separate installation sharing
  a checkout, remove the key from the **stopped copy** before its first start. Run this in the copied state directory:

  ```sh
  sqlite3 workspace.sqlite3 "DELETE FROM kv_settings WHERE key='engineering:pin_store';"
  ```

  The copy will generate its own namespace. Otherwise either installation can prune the other's live base pins.
  After reset, releasing an inherited running assignment in the copy leaves the original's refs untouched.
  Every release and prune checks the current store's namespace, logs a foreign pin and skips its deletion.
- **Publication recovery.** Read the marked PR and branch ref from GitHub even if the checkout disappeared.
  Publish returns the same observation as recovery plus `published_sha`. Check REST against GraphQL identity,
  state, draft flag, payload and refs. Contradictions raise `ENG_GH_CHANGED`. Compare the GraphQL title and body
  against the SHA-256 fingerprint of the original payload. Check both PR and branch SHA; only a closed or merged
  PR can have a deleted branch. A queued PR may already have left draft. Preserve ordinary prose and evidence:
  only closing commands followed by numeric issue references or GitHub issue URLs are neutralized.
  Only during incomplete publication, return `payload` (observed digest) and, for an otherwise verified merge
  with only a title/body difference, `changed_payload` with `complete: false`. This permits explicit acceptance
  after an identical reread. After completion, including restoration of an incomplete open PR, title and prose
  can change freely. Every merge confirmation checks the PR number in the configured repository, same head
  repository, head branch, marker, verified PR head SHA and target. Squash and rebase change the base SHA;
  never compare the merge commit with the verified PR head. A branch lookup is repeated for a confirmation
  that observed the live branch; ordinary known-PR reads remain independent of branch deletion.
- **Feedback.** `feedback_events` carries `{id, head, text}` per actionable review, thread (latest reply),
  comment, failed check and base conflict. Reviews retain the reviewed commit; checks use their queried SHA.
  Thread `content` excludes rendered position. Comment authors use GraphQL `__typename` to identify bots.
  Base and check failures carry `priority: true`.

### Publication diagnostics

| Code | Owner message template |
| --- | --- |
| `ENG_GH_AMBIGUOUS`, `ENG_GH_NOT_OURS` | `Cannot identify the PR for {branch}: {candidates}. Expected marker: {marker}` (each candidate: `#{number} {url} ({state}, head {sha})`) |
| `ENG_GH_NOT_OURS` during a write | `Pull request changed or closed; refresh it. Expected marker: {marker}` |
| `ENG_GH_COMMIT` | `Checkout contains legacy Git grafts; remove info/grafts or use a clean checkout` |
| `ENG_GH_CHANGED` | `PR #{number} {url} changed during confirmation ({fields or ownership}); inspect GitHub and refresh` |
| `ENG_GH_CHANGED` | `PR #{number} {url} head {sha} disagrees with branch {sha or missing}; inspect GitHub and refresh` |
| `ENG_GH_INCOMPLETE` | `Publication incomplete on PR #{number} {url}; inspect GitHub and refresh` |
| `ENG_GH_COMMIT` | `commit {short SHA} is not built on base {short SHA}; deepen a shallow clone and try again` |

## Tests

`tests/backend/test_engineering_github.py` runs the adapter against `tests/fakes/fake-gh-engineering` (GitHub as a
JSON file: REST, the adapter's GraphQL operations with real pagination, and `gh pr create / ready / merge`; `gh pr
edit` fails as in gh 2.46) and a local bare repository that the checkout's `https://github.com/acme/widgets.git`
remote is rewritten to (`url.<path>.insteadOf`). The tests set `GIT_ALLOW_PROTOCOL=file` and let the effective-URL
check accept exactly that stand-in; separate cases check that the real check and the default transports refuse
it. No credentials, no network, no writes outside the test's temporary folder.
