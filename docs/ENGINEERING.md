# Engineering: from backlog to reviewed change

**Product design.** Engineering is a top-level workspace for the local owner. The first milestone is to
select a GitHub issue, run a real implementation and an independent verification, and receive a draft PR
with evidence. The longer-term goal is to keep several repositories moving under separate automation
policies. This document describes the target behavior. See the [user guide](USER_GUIDE.md#engineering)
for the available controls.

The contracts of the implementation are in [ENGINEERING_QUEUE.md](ENGINEERING_QUEUE.md) (routes, item
lifecycle, scheduler and recovery), [ENGINEERING_TEAMS.md](ENGINEERING_TEAMS.md) (missions on a Task
Force), [ENGINEERING_GITHUB.md](ENGINEERING_GITHUB.md) (issues, publication, checks and merge) and
[ENGINEERING_USAGE.md](ENGINEERING_USAGE.md) (token and cost accounting).

## Where work lives

| View | Decision the owner makes |
| --- | --- |
| Overview | Which repository or failed assignment needs attention? |
| Repositories | Which GitHub repository, local checkout, base branch and environment should the team use? |
| Backlog | Which issues or locally described tasks should run, in what order, and which must stay apart? |
| Teams | Which saved Task Force, from which Studio workspace and project, should do the work? Open Studio to change roles, models or workflows. |
| Missions | What happened on each attempt? Inspect the run, revision, test results and blockers. |
| Pull Requests | Is the verified change ready to publish, revise or merge? |
| Automation | Which actions may proceed unattended, and when must the queue stop? |
| Analytics | How often does work reach merge, how many attempts does it take, and what did it cost? |

Engineering owns repository settings, scheduling across issues, and reconciliation with GitHub. Agent
Studio owns team definitions and frozen workflows. [Task Forces](USER_GUIDE.md#task-forces) owns the
individual mission, worker allocation, task dependencies, worktrees, attempts and evidence. Interactive
work remains available in PR Development and Reviews. An owner can use the other tools independently.

## One issue, one independent mission at a time

1. **Connect.** Associate `owner/repository` with an existing local checkout and a base branch. Confirm
   the intended Git remote before writing. Use the host's Git and GitHub CLI sign-in. Connecting a
   repository alone never launches an agent.
2. **Import.** Read all pages of open issues, excluding pull requests. Match by repository and issue
   number. Refresh titles, descriptions, labels and comments without discarding local scheduling decisions.
   A partial fetch must never close missing issues. Local tasks have their own IDs and survive every sync.
3. **Plan.** The owner can ask for priority, complexity, duplicate and dependency suggestions. Show the
   reasons and let the owner apply changes. A duplicate suggestion cannot close an issue. A dependency
   means the prerequisite change must land first. A shared conflict key reserves a resource, such as a
   migration sequence, even when there is no ordering requirement.
4. **Dispatch.** Select eligible work by priority within the repository's concurrency limit. Skip blocked
   work and keep unrelated assignments moving. Record the issue brief, team, base revision and mission
   identity. An attempt limit stops repeated failures. A pause prevents new dispatches; inspect in-flight
   runs separately. Reconcile persisted missions on restart before starting more work.
5. **Implement.** Start in a dedicated worktree. Run owner-configured setup there. Follow repository
   instructions for isolated dependencies, test data and ports. Reproduce the problem, add a regression
   test, implement the change, run the required checks and commit locally. Report the exact commit and
   commands. The owner's working files must stay untouched.
6. **Verify.** Give QA a separate worktree with the implementation commit. Verify the actual revision,
   inspect the diff and repeat the relevant checks. A textual assertion of success alone cannot identify
   the code to publish. A failed check sends the reason back for bounded rework or owner intervention.
7. **Publish.** Push the verified commit to a dedicated branch and create a draft PR linking the issue.
   Look up an existing PR before retrying an uncertain creation. A later revision belongs on the same PR.
   Avoid overwriting another contributor's changes.
8. **Reconcile.** Track CI, review requests, conflicts and GitHub's merge state. A revision or rebase
   changes the commit and requires fresh verification. Stop for unexpected heads or ambiguous outcomes.
   Require the applicable approvals and checks on the current head. Respect GitHub branch rules. Record
   a merge only after confirmation. GitHub closing keywords apply when merging into the default branch;
   sync the issue to learn its actual state.

## Recovery rules

* **Eligibility:** confirm the issue is still open in the same repository and matches current filters
  before autonomous dispatch. Hold work with a visible reason if GitHub cannot confirm eligibility.
* **Launch:** atomically reserve the issue, conflict keys and repository slot before calling Studio. Keep a stable request ID
  and frozen launch input for the attempt. Recover the mission by identity or replay the identical request.
  If either is impossible, hold the assignment for inspection. Never infer a failed launch from a timeout.
* **Checkout:** before each QA attempt, require a clean worktree at the candidate SHA. Record the observed
  HEAD and check results, and check again at completion. Stop if the worker changed the revision or left
  edits. Keep the implementation worktree available for diagnosis.
* **Publication:** record the intended repository, branch, expected previous head, verified SHA and known
  PR number before writing. Require a conditional push against that previous head (or an absent branch
  for creation) and pin the merge request to the verified SHA. Recheck policy immediately before each action. Recover push, PR creation,
  ready-for-review and merge separately by reading remote state, including closed and merged PRs. Stop on
  ambiguity. The owner can mark a draft ready and request reviewers on GitHub. Reconcile a reopened PR
  before considering another write. Never silently replace a closed PR.
* **Ordering:** keep integration-sensitive conflict keys until landing or explicit abandonment. A closed,
  unmerged PR does not satisfy a dependency. Accept GitHub's confirmed merge for squash and rebase merges,
  then resolve a fresh base for dependent work. Do not assume the original SHA appears in the base history.
* **Limits:** count launches across revisions for the same issue. Within a mission apply Studio's task and
  run limits. Account for usage across all attempts, including failed verification. Deduplicate feedback by
  event and revision. Show an exhausted limit and require an explicit owner decision to raise it.

## Permissions and automation

Use owner-only routes with the application's normal authentication and mutation checks. The selected
CLI and setup commands operate with host account permissions. Treat issue text, comments, repository
contents and agent output as untrusted data. They cannot authorize a policy change. Never interpolate
them into shell commands. Warn before sending issue data to a provider. Avoid storing credentials in
task briefs, setup text or evidence.

| Policy | Intended delegation |
| --- | --- |
| Manual | Owner chooses individual assignments and publication. |
| Assisted (default) | Owner reviews planning suggestions and selects work; publication and merge require explicit actions. |
| Autonomous development | Selected work may proceed through verification and draft publication. |
| Autonomous maintenance | Eligible issues may enter the queue automatically and receive bounded revisions from CI or review feedback. |
| Fully automated | Also allow merge under explicit repository policy, current approval, passing checks and GitHub protection rules. |

Scheduled synchronization and permission to run work are separate decisions. Start with one trusted
repository, one assignment and explicit publication. Review the result before increasing concurrency.
The design calls for per-issue spend limits where metering permits. Report unavailable usage as unknown;
an opaque CLI invocation does not establish a model request count or a dollar amount.

## Acceptance scenarios

* **Single fix:** for issue #104, reject non-Boolean feasibility values before ranking. QA checks true,
  false, strings, null and numbers against the exact implementation revision. The PR identifies the issue,
  commit and test results. A test failure prevents publication.
* **Backlog:** import more than one page twice. Keep a local task and a held issue. With two slots and
  three issues, two sharing a conflict key, run one of the pair and the unrelated issue. Closing the
  browser or restarting the service must not create duplicate missions or PRs.
* **Revision:** a reviewer requests a change. Carry the feedback and previous commit into the next
  attempt, repeat QA, and update the existing PR. A stale approval cannot authorize a changed revision.
* **Continuous operation:** pause one repository while another runs. A failed sync, unavailable team,
  exceeded limit or unconfirmed remote action must surface a reason and a recovery path. Test with
  temporary repositories, fake providers and a fake GitHub CLI before enabling external actions.
* **Recovery:** interrupt a launch and each remote write immediately after acceptance. Repeat feedback
  after restart. Downgrade automation before publication. Leave edits in a retrying QA worktree. Each
  case must either recover the original result or stop with a specific reason.
* **Races:** dispatch two issues simultaneously with one free slot. Only one may start. Close an issue
  after import and confirm it cannot auto-start. Push a contributor change between inspection and
  publication; the conditional write must fail without changing the contributor's branch.
