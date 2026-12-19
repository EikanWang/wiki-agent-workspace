# Engineering teams (Task Forces for issues)

The Engineering feature hands one issue at a time to a Studio [Task Force](AGENT_STUDIO.md): an independent
engineer implements and commits it in an isolated Git worktree, then an independent QA verifies that exact commit
in a worktree of its own. `backend/app/engineering_force.py` is the integration; this page says what a team must
look like and how a mission behaves.

## What a team needs

A team is a saved Task Force of a project in a Studio store (a workspace in the UI): the repository's
`studio_store`, or the configured `[studio] store` while that is empty (see [CONFIGURATION.md](CONFIGURATION.md)).
`teams(app)` lists the teams of every ready store; a store that cannot be read is skipped. The same project and team
IDs in two stores are two different teams. The local owner needs `read`, `run` and `approve` on the project. Only
forces that meet every rule below are listed as engineering teams (`engineering_force.problems(force)` names what
is missing):

| Rule | Why |
| --- | --- |
| `orchestration` is `hybrid` | the integration supplies the plan (one task per stage) |
| exactly two stages, `implement` and `verify` | engineer, then QA |
| `implement` has no prerequisite; `verify` depends on `implement` only | QA starts only after the handoff |
| `verify` has `rework: "implement"` | a QA `REWORK: <reason>` line sends the work back to the engineer |
| both stages have `approval: true` and `retries: 0` | the integration approves each handoff after its own checks, and retries itself |
| `verify` requires `evidence` | QA must state what it ran (`Evidence: ...`) |
| the stages use two different pools | the engineer and QA are independent workers |
| neither pool nor stage names a repository target | each issue sets its repository (below) |
| `maxAttempts` is at least 2 | rework and retries need attempts |

The quickest way to get one is `engineering_force.provision(app, project_id)`, with `store=` for a project of
another store than the configured one. It adds a ready-made team
"Engineering issues" (pools *Engineers* and *QA*, one slot each, `maxAttempts` 4) with its own templates, roles and
workflows. Without `live_model` its workers are the project's deterministic local model, which is useful only as a
rehearsal. With `live_model={"provider": ..., "model": ...}` the engineer and QA are real agent CLIs of this host
(`provider.host-cli@1`). An optional `"variant"` is their reasoning level (none: the provider's default). Their
shared live Model keeps it in its `model` setting as `model#level` (see Live Models in
[AGENT_STUDIO.md](AGENT_STUDIO.md)), so another level makes another team. An optional `"timeoutSeconds"` (10 to
3500, default 3500; `POST /api/v1/engineering/teams` and the team form's **Time limit per call** pass it) is how
long each of their calls may take. An engineer or QA step may take as long as its call and one re-ask, each with
30 s more (7,060 s at the default), before Studio retries it. Another limit makes another team. This is refused
unless the host runs live models (`[workflows] live_models`) and that provider is enabled. The closing summary is
always canned: the team's coordinator makes no decision. Replaying the
same `request_id` returns the same team while it still qualifies. If it was deleted or no longer fits,
provisioning creates a replacement with a new ID and leaves any edited team alone. Select the replacement
for repositories that used the old ID. Studio remembers issued team IDs independently of provisioning
receipts. You can edit an existing team. Once deleted, its ID cannot be reused in a catalog save
(`retired_team`). Review existing selections on upgrade if an older Studio already reused a deleted ID.

`teams()` and `provision()` return `store`, `project_id`, `project_name`, `team_id`, `name`, `description`,
`rehearsal` and `provider`. A rehearsal has `rehearsal: true`, an empty provider and a description that
identifies the simulation. Studio resolves every worker slot's override before its pool default. If any slot
uses a pinned live model, the team is live and `provider` lists all distinct live providers in sorted order,
separated by a comma and space. The canned coordinator is excluded.

A real engineer must be able to edit files and run `git commit` in its working directory. QA only needs to read
and run commands. Studio starts every live Agent's turns read-only where the CLI supports it (Codex's read-only
sandbox, Antigravity's plan mode). Give the engineer's Agents **Edits files in its Task Force workspace**
(`workspace: "write"`, see Live Models in [AGENT_STUDIO.md](AGENT_STUDIO.md)). Their turns in the worktree then
start without that request, and Codex may write in the worktree and the repository's Git folder. Leave the setting
off for QA and reviewer Agents. Beyond that, configure the agent CLI's own permissions; Studio does not sandbox the CLI.

An engineer workflow can repeat development and review until no actionable comment is left: a Loop of the
engineer and a reviewer Agent, its comments kept in a slot with `core.text-append@1`, and a
`core.text-loop-end@1` that maps running out of rounds to `partial`. The starter's **Engineer with review loop** is
an example. A `partial` run fails the engineer's attempt with its open comments in the error, and the integration
retries it with that error in the engineer's next brief.

## What a mission does

`launch(app, repo, item)` creates one mission per issue attempt in the store `repo.studio_store` (empty or absent:
the configured one). Its request id is derived from `repo.id`, `item.id` and `item.attempt`, so a repeated call, a
second caller or a call after a restart finds the same mission in that store. The queue freezes the store with the
attempt and never sends it to another one; `inspect_mission` and `lookup_attempt(..., store=)` read the same store.
The receipt covers the complete frozen `repo` and `item` objects. Changing any field under that key causes
a conflict. An older receipt that cannot prove the input also conflicts; inspect the original mission by identity.
Attempt lookup waits up to three seconds for a Studio write. A busy store (`503 engineering_launch_busy`)
leaves the outcome unknown. Keep the claim and check again before releasing it.

1. **Snapshot.** The team is frozen as Studio freezes any launch. `repo.path` at `repo.base` is resolved to a
   commit (`base_sha`) and set as the target of both pools in the mission's snapshot only; the library is not
   changed. When resolving by name, only `refs/heads/<base>` qualifies. A tag cannot stand in for a branch.
   Task Force Git operations and the setup shell inherit `GIT_NO_REPLACE_OBJECTS=1`, so replacement refs
   cannot substitute another tree for the commit to publish. Legacy `info/grafts` prevents launch and
   validation, including in a linked worktree. Use a clean repository or remove the grafts after review.
2. **Engineer worktree.** The mission starts paused. In the background the engineer's worktree is created under
   `<state>/task-forces/<store>/<mission>/worktrees/` on branch `waw-force/<mission>/implement`. It starts at
   `base_sha`, or at `item.commit` when that commit contains `base_sha` (a follow-up attempt). Then `repo.setup`
   runs there with `/bin/sh -c` and `WAW_ENGINEERING_ROLE=engineer`. Setup must exit 0 and leave tracked files
   unchanged; build outputs should be git-ignored. If setup fails, the mission is cancelled and reported as failed
   with the last 4,000 bytes of combined output, decoded with replacement. Setup has a 30-minute limit;
   a private Linux supervisor stops and reaps descendants, including detached sessions, on exit, timeout or
   cancellation. It uses `/proc` and the server account's permissions. It cannot guarantee termination of a
   privileged or uninterruptible process. Reaping has a three-second deadline, the server allows five seconds
   for supervisor shutdown and drains a pipe left open after supervisor exit for at most two seconds.
   Server shutdown leaves preparation pending. Setup must be safe to repeat after partial completion.
   Git status is limited to 256 KiB
   and setup may leave at most 500 untracked files. Ignore generated files if the checkout exceeds these limits.
   Only after successful setup is the mission resumed.
3. **Engineer handoff.** When the engineer's attempt passes its stage gate, the integration checks that the
   worktree is still on its branch, that it has no uncommitted or untracked files (beyond those setup left), that
   HEAD is a new commit on top of `base_sha`, and that any `Commit: <sha>` line in the reply names HEAD. If any
   check fails, the attempt is sent back (`revise`) with the reason.
4. **QA checkout.** Before every QA attempt, including retries, the integration checks the previous checkout,
   clears generated output including ignored files (`git clean -ffdx` in the dedicated QA worktree), checks out
   the candidate on `waw-force/<mission>/verify`, runs setup (`WAW_ENGINEERING_ROLE=qa`) and records the new
   untracked baseline. It checks the repository, branch, exact HEAD and cleanliness after setup, before each
   dispatch (including resumed turns) and at completion. The handoff and QA attempt record the observed HEAD.
   Before cleanup it also checks the physical mission path, directory identity and Git's linked-worktree
   registration. A redirected or replaced checkout, hidden index entries (`assume-unchanged` or `skip-worktree`),
   a changed revision or edits stop the mission, even on `REWORK`. Inspect the preserved worktree before retrying.
   A stable symlink to the configured state directory is supported. During QA setup Studio records the
   pre-setup untracked and ignored paths. After interruption, additional paths (including partial setup
   output) stop recovery before cleanup. Inspect and save anything needed before starting a new attempt.
   This baseline records paths only. It cannot detect replacement of a file at an already allowed path.
   Git status checks executable bits and dirty submodules even when local settings hide them. Cleanliness is
   **Git-normalised content**: trusted checkout conversions (including clean filters and line endings) can map
   different working bytes to the same tracked blob. Publication sends the pinned commit's objects directly;
   it never stages or commits QA's files. A filter can still change what tests see. Use repositories with
   trusted, reproducible filters and review their behaviour before enabling automatic publication.
5. **QA verdict.** Write exactly one `Verdict: PASS` line and 1–10 `Evidence: <full HEAD SHA> <command>: <result>`
   lines (1,000 characters total across the evidence values including newlines). Repeat the full candidate SHA
   on each line. Each command starts with an executable name or path (quote paths containing spaces).
   Comment-only lines and placeholders such as `skipped all tests`, `no tests were run` and `not run`
   are refused. Commands can include quoted arguments, flags
   and other revisions. Use one command per line, without unquoted `;`, `&` or `|`. The last colon separates
   the result, either `passed` or a positive integer without leading zeros followed by `passed`.
   For example, replacing the sample SHA with HEAD:

   ```text
   Verdict: PASS
   Evidence: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa pytest -k "not slow": 3 passed
   ```

   Evidence is QA's statement of what ran. Studio does not independently prove execution. Only QA's own
   `Verdict:` and `Evidence:` lines decide acceptance. Headings, bullets, numbered lists, emphasis and inline
   backticks count. Blockquotes and fenced examples do not. Other prose, including failure summaries,
   `Status:`, `Commit:` and `Result:`, is ignored. Report failures in the verdict or request rework.
   Conflicting verdicts, a different SHA,
   truncated output or missing checks cannot authorize publication. A failed run or unclear report on a clean
   checkout gets a freshly prepared retry while attempts remain. `REWORK: <reason>` returns the work to the engineer. Each new engineer
   commit supersedes the previous handoff, so earlier QA results and evidence never count for it.
6. **Result.** Once QA is accepted, the mission is `verified` with the commit, the engineer branch, `base_sha`
   and the evidence. Studio then writes its closing summary; the result does not wait for it.

A failed engineer or QA run is retried while the force's attempts last. After that, or when a mission is cancelled
or fails in Studio, the result is `failed` with the reason. A failed run's reason is its own error, which names the
step and why (`the run ended failed: Engineer: the attempt took 7100 s (limit 7060 s) (after 2 retries)`), not only
its exit reason.

## Polling

`inspect_mission(app, repo, item)` returns `{status: running|failed|verified, detail, commit, branch, base_sha,
evidence}`. Each call also moves the mission on: handoff checks, QA preparation and retries happen there, and
preparation interrupted by a restart is started again. Call it every few seconds while the status is `running`.
`evidence` is filled only once the status is `verified`.

On restart, Studio defers a run while its previous provider still owns a call. Recovery can retry an
operation whose response was lost. If ownership cannot be determined, inspection reports a hold. Confirm
the worker has stopped, cancel the mission on the Studio board and review any changes before retrying.
See [usage and recovery](ENGINEERING_USAGE.md) for the store upgrade and budget consequences.

For a follow-up attempt, pass `attempt` + 1, the reviewer's `feedback`, and the previous `commit` and `branch`.
The new mission continues from that commit (when it contains the current base) and puts the feedback first in the
engineer's brief.
