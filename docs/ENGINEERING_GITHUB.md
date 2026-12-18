# Engineering: the GitHub adapter

`backend/app/engineering_github.py` is the GitHub side of an Engineering item. It reads a repository's open issues,
publishes a verified commit as a draft pull request, reports the PR's state, marks it ready for review and merges it.
It holds no state of its own: GitHub and the local checkout are the record, so every call is safe to repeat.

## Requirements

| Requirement | Why |
|---|---|
| `gh` (GitHub CLI ≥ 2.33) on the server's `PATH`, logged in as the server user (`gh auth login`), with `repo` scope (`workflow` too if commits touch `.github/workflows`) | issues, PRs, checks and merges are read and written through the user's own login, under the app's rate limiter ([GITHUB_RATE_LIMITS.md](GITHUB_RATE_LIMITS.md)) |
| `git` ≥ 2.29 | `fetch --no-write-fetch-head`, `push --force-with-lease`, `worktree` |
| A local checkout (`repo["path"]`) with a remote whose fetch URL **and** every push URL point at `github.com/<repo["slug"]>` (https, `git@github.com:` or `ssh://`) | the adapter pushes only there; a checkout with no such remote is refused (`ENG_GH_REMOTE`). The remote may have any name (`origin` is preferred) |
| Push access to the repository from that checkout (Git credentials or SSH key that work non-interactively) | `GIT_TERMINAL_PROMPT=0`: a prompt fails instead of hanging |
| The item's commit and its `base_sha` present in the checkout, `base_sha` an ancestor of the commit | the commit that was verified is exactly the one published (`ENG_GH_COMMIT`) |

Optional repository keys: `host` (GitHub Enterprise host name, default `github.com`) and `merge_method`
(`squash`, `merge` or `rebase`; by default the first one the repository allows, in that order).

## Functions

All are `async` and take plain dicts. `repo`: `slug` (`owner/name`), `path`, `base` (branch). `item`: `id`, `title`,
`body`, `number` (issue, or `None`), `url`, `commit`, `branch`, `base_sha`, `evidence` (text or JSON-able), optionally
`pr_number`, `pr_url`. Errors are `ApiError`s: the `ENG_GH_*` / `ENG_GIT_*` codes below, or the usual `GH_*` codes of
`gh_limits` (`GH_RATE_LIMITED`, `GH_AUTH`, `GH_UNCERTAIN`, `GH_ERROR` with GitHub's message, …).

| Function | Does | Returns |
|---|---|---|
| `sync_issues(repo)` | every open issue, paged until the last page (no cap; more than 100 000 raises `ENG_GH_TOO_MANY`), pull requests left out, each issue's comments appended to its body (author and time) | `[{number, title, body, labels: [str], url}]`, oldest first |
| `publish(repo, item)` | pushes the commit to the item branch, then creates the draft PR (`Fixes #number`, the evidence, the commit, a hidden marker `<!-- waw-engineering-item: id -->`) or updates the existing one: new head, title, body, base; a PR that was ready goes back to draft when its head changes | `{pr_number, pr_url}` |
| `check_pr(repo, item)` | reads the PR and its unresolved review threads | `{pr_state, ci, feedback, head_sha, approved}` |
| `ready(repo, item)` | marks the draft ready for review, only when it is at the verified commit | `{pr_number, pr_url, pr_state}` |
| `merge(repo, item)` | merges, see below | `None` |
| `rebase(repo, item)` | replays the item onto the remote base head, see below | `{commit, base_sha, rebased, conflict, conflicts, needs_verification}` |

`check_pr`:

- `pr_state`: `merged`, `closed`, `conflict` (open and `CONFLICTING` with the base), `draft`, else `open`.
- `ci` (the head commit's check runs and commit statuses): `failed` if any failed, errored, timed out, was cancelled or
  needs action; `pending` if any has not finished; `passed` when all succeeded, were neutral or skipped; `unknown`
  when there are none.
- `feedback`, empty when there is nothing to act on: change-request reviews (latest per reviewer), unresolved
  review threads that are not outdated (file:line and their comments), PR comments by people (not bots) newer than
  the head commit, failed checks with their links, and a conflict or "behind the base" note.
- `approved`: GitHub's review decision is `APPROVED`.

## Safety

- **Scoped pushes.** Only the item branch, only to the remote of the slug, with `--force-with-lease` against the head
  just read. A branch that already holds other work is overwritten only when it carries this item's PR or the new
  commit builds on it; else `ENG_GH_BRANCH_TAKEN` and nothing changes. The base branch is never pushed to.
- **Reconcile before replay.** Every call first reads what GitHub shows and continues from there:
  - push: a branch already at the commit is not pushed again; a failed push counts as done only when the branch is
    then seen at the commit, else `ENG_GH_PUSH`.
  - PR: the item's PRs are found by branch and marker in **every** state (the PR list, not the lagging search
    index). An open one is updated; one merged at the commit is returned as done; one merged at another commit
    (`ENG_GH_MERGED`) or closed on GitHub (`ENG_GH_CLOSED`: a person closed it, so it is not reopened or replaced)
    stops the item; two open PRs with the marker are `ENG_GH_AMBIGUOUS`. A given `pr_number` must be this item's
    PR on its branch (`ENG_GH_NOT_OURS`).
  - an unclear answer to a write (time-out, 5xx) is reconciled by reading GitHub: `pr create` → the marked open
    PR, `pr ready` → the draft flag, `pr merge` → `MERGED`. If GitHub does not show it done, the call fails closed
    with `GH_UNCERTAIN` and is not sent again.
- **Merge gates.** `merge` refuses a closed or conflicting PR, a head that is not the verified commit
  (`ENG_GH_HEAD`), CI that is not `passed` (`ENG_GH_CI`; a repository without CI cannot be merged by the adapter),
  and change requests or any other feedback (`ENG_GH_FEEDBACK`). It then marks the draft ready and runs
  `gh pr merge --match-head-commit <commit>`, so GitHub rejects the merge if the branch moved in between. Branch
  protections (required reviews, checks, up-to-date branches, merge queues) are never bypassed (no `--admin`); their
  refusal comes back as `GH_ERROR` with GitHub's message, and the PR stays open (ready). A PR GitHub puts in a merge
  queue (auto-merge) counts as merged-to-be; a PR already merged at the commit is done.
- **Stale branches.** `rebase` fetches the base from the scoped remote and, if the commit is not on top of it,
  replays `base_sha..commit` onto it in a throwaway `git worktree` (the user's checkout, its branches and working
  tree are untouched; the committer identity of the original commit is kept). The result is kept from garbage
  collection under `refs/waw-engineering/rebased/<id>`. Nothing is pushed: the new commit has
  `needs_verification: true` and must be verified again before `publish`. On a conflict the rebase is aborted and
  `conflict: true` lists the files; the commit stays as it was.

## Tests

`tests/backend/test_engineering_github.py` runs the adapter against `tests/fakes/fake-gh-engineering` (GitHub as a
JSON file) and a local bare repository that the checkout's `https://github.com/acme/widgets.git` remote is rewritten
to (`url.<path>.insteadOf`). No credentials, no network, no writes outside the test's temporary folder.
