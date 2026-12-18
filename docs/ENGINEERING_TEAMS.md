# Engineering teams (Task Forces for issues)

The Engineering feature hands one issue at a time to a Studio [Task Force](AGENT_STUDIO.md): an independent
engineer implements and commits it in an isolated Git worktree, then an independent QA verifies that exact commit
in a worktree of its own. `backend/app/engineering_force.py` is the integration; this page says what a team must
look like and how a mission behaves.

## What a team needs

A team is a saved Task Force of a project in the Studio store `[studio] store` (see
[CONFIGURATION.md](CONFIGURATION.md)). The local owner needs `read`, `run` and `approve` on the project. Only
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

The quickest way to get one is `engineering_force.provision(app, project_id)`. It adds a ready-made team
"Engineering issues" (pools *Engineers* and *QA*, one slot each, `maxAttempts` 4) with its own templates, roles and
workflows. Without `live_model` its workers are the project's deterministic local model, which is useful only as a
rehearsal. With `live_model={"provider": ..., "model": ...}` the engineer and QA are real agent CLIs of this host
(`provider.host-cli@1`). This is refused unless the host runs live models (`[workflows] live_models`) and that
provider is enabled. The closing summary is always canned: the team's coordinator makes no decision. Replaying the
same `request_id` returns the same team.

A real engineer must be able to edit files and run `git commit` in its working directory. QA only needs to read
and run commands. Configure the agent CLI's own permissions accordingly; Studio does not sandbox the CLI.

## What a mission does

`launch(app, repo, item)` creates one mission per issue attempt. Its request id is derived from `repo.id`,
`item.id` and `item.attempt`, so a repeated call, a second caller or a call after a restart finds the same mission.
A replay with another team, or one whose recorded mission no longer matches, is refused (fail closed).

1. **Snapshot.** The team is frozen as Studio freezes any launch. `repo.path` at `repo.base` is resolved to a
   commit (`base_sha`) and set as the target of both pools in the mission's snapshot only; the library is not
   changed.
2. **Engineer worktree.** The mission starts paused. In the background the engineer's worktree is created under
   `<state>/task-forces/<store>/<mission>/worktrees/` on branch `waw-force/<mission>/implement`. It starts at
   `base_sha`, or at `item.commit` when that commit contains `base_sha` (a follow-up attempt). Then `repo.setup`
   runs there with `/bin/sh -c` and `WAW_ENGINEERING_ROLE=engineer`. Setup must exit 0 and leave tracked files
   unchanged; build outputs should be git-ignored. If setup fails, the mission is cancelled and reported as failed
   with the log tail. Only after that is the mission resumed.
3. **Engineer handoff.** When the engineer's attempt passes its stage gate, the integration checks that the
   worktree is still on its branch, that it has no uncommitted or untracked files (beyond those setup left), that
   HEAD is a new commit on top of `base_sha`, and that any `Commit: <sha>` line in the reply names HEAD. If any
   check fails, the attempt is sent back (`revise`) with the reason.
4. **QA checkout.** The QA branch `waw-force/<mission>/verify` is created or hard-reset to the engineer's commit,
   cleaned (`git clean -fd`), and setup runs again (`WAW_ENGINEERING_ROLE=qa`). Only then is `implement`
   approved, so QA always starts on a fresh checkout of the actual SHA.
5. **QA verdict.** QA passes with `Verdict: PASS` plus an `Evidence:` line. The integration accepts it only if
   the QA checkout is still exactly that commit with no changes, and the engineer branch has not moved. Otherwise
   the checkout is reset and QA runs again. `REWORK: <reason>` returns the work to the engineer. Each new engineer
   commit supersedes the previous handoff, so earlier QA results and evidence never count for it.
6. **Result.** Once QA is accepted, the mission is `verified` with the commit, the engineer branch, `base_sha`
   and the evidence. Studio then writes its closing summary; the result does not wait for it.

A failed engineer or QA run is retried while the force's attempts last. After that, or when a mission is cancelled
or fails in Studio, the result is `failed` with the reason.

## Polling

`inspect_mission(app, repo, item)` returns `{status: running|failed|verified, detail, commit, branch, base_sha,
evidence}`. Each call also moves the mission on: handoff checks, QA preparation and retries happen there, and
preparation interrupted by a restart is started again. Call it every few seconds while the status is `running`.
`evidence` is filled only once the status is `verified`.

For a follow-up attempt, pass `attempt` + 1, the reviewer's `feedback`, and the previous `commit` and `branch`.
The new mission continues from that commit (when it contains the current base) and puts the feedback first in the
engineer's brief.
