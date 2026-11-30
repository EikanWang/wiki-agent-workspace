# Evidence-linked review: decisions and open questions

What `req.md` asked for, how it was built (branch `agent-evidence-review`), and the decisions made without the
requester present — each is marked **Decision** so it can be reviewed and reverted on its own.

## What exists

| Piece | Where |
| --- | --- |
| Shared skill (both agents) | `backend/app/agent_skills/evidence-handoff/SKILL.md` (§7 Implementation entry point, §8 Review entry point, §9 human corrections); inlined into the prompts by `evidence.skill_text()` |
| Contract, validation, rounds, handoffs, source access, routes | `backend/app/evidence.py` |
| Review entry point | `annotations.create_thread` (`pr_review`) → `evidence.review_context` → `build_pr_prompt(evidence=)`; import in `github_hub._import_findings` |
| Implementation entry point | `development/agent.py` (`HANDOFF_KINDS`, kind `handoff`) → `evidence.implementation_context`; capture `annotations._handoff_hook`; binding in `DevService.commit` |
| UI | `frontend/src/components/AgentFindings.tsx` (findings, rounds, evidence panel, follow-ups) in the PR **Overview**; **Write handoff** in PR Development's agent kinds |
| Tests | `tests/backend/test_evidence.py`, `tests/frontend/app.spec.ts` (“evidence-linked agent findings…”), acceptance repository `tests/acceptance/evidence_repo.py`, scripted agents `tests/acceptance/scripted.py`, real agents `tests/acceptance/real_agents.py` |

## Data contract

* **Decision — one block, two shapes.** The review agent keeps writing its fenced `waw-review` block. A JSON
  **object** `{schema_version, pr, target_commit, summary, findings[], comments[]}` is the new contract; a bare
  **list** is the legacy one (line comments only) and still works unchanged. `comments` keep becoming suggested
  line-comment drafts exactly as before; findings are kept apart (they are not GitHub comments).
* **Decision — camelCase accepted.** The table in `req.md` uses camelCase (`targetCommit`, `startLine`); the
  project uses snake_case. Both are accepted and stored as snake_case.
* **Decision — forgiving validation with visible corrections.** An agent's output is never rejected for one bad
  item; the app corrects it and lists every correction with the round (*N correction(s) to the agent's output*):
  * *observed* without inspectable evidence → *unverified* (“Needs verification”);
  * an observed `runtime_outcome` needs a test that ran or runtime evidence with a result — otherwise unverified;
  * a runtime item without a command or artifact is dropped (nobody could rerun or open it);
  * a finding is never more certain than its weakest step;
  * an unknown action → *Verify before merge*; *Block merge* on a contract finding whose conclusion is not a
    violation → *Verify before merge*;
  * source references with a bad path (absolute, `..`, `.git`) or line range are dropped; references without a
    commit are pinned to the reviewed commit;
  * a `target_commit` other than the reviewed head is replaced by the head (the review is of what was sent).
* **Decision — contract conclusions are computed, not trusted.** Any mapping entry unknown/unverified →
  *Mapping needs verification*; spec name, version or clause (or URL) missing, or the clause unconfirmed →
  *Clause needs confirmation*; *Violation* only when the cited clause `prohibits`. Behaviour observed with one
  implementation is shown separately (“Seen with one implementation (not the contract)”).
* **Decision — dependency findings** use `contract_gap` / `contract_violation` / `ok`, with relies-on, contract,
  assumption beyond it, what enforces it, impact (req.md module-boundary case).

## Rounds

* **Decision — storage in `kv_settings`**, no migration: `evidence_rounds:<repo>#<n>` (≤ 20 rounds),
  `evidence_handoffs:<repo>` (≤ 50 by full SHA), `evidence_pending:<dev id>`. Documented in `docs/SCHEMA.md`.
  A table would be better once findings need querying across PRs (open question).
* **Decision — diffs by stable id.** A round is compared with the earlier ones: *new*, *resolved*, *changed*
  (state, action, status or summary differ; `was` keeps the earlier values), *reopened*, *unchanged*. Open
  findings of the previous round that the new round does not mention are **carried** as *outstanding* with the
  round and commit their evidence is pinned to — silence is not resolution.
* **Decision — resolved needs support at the round's commit**: resolution evidence at that commit, or a static
  argument (≥ 20 characters). Evidence from another revision counts only when marked `reused` with a reason.
* The review prompt gets the previous round's findings (id, state, action, status, summary) and is told to keep ids.

## Handoff (Implementation → Review)

* **Decision — which turns**: PR Development kinds that change code (`implement`, `fix`, `tests`, `review`, `ci`)
  and the new `handoff` kind get the skill and the handoff format; `ask`/`explain`/`verify`/`perf` do not.
* **Decision — binding to a commit.** The agent usually leaves uncommitted changes, so a handoff naming
  `WORKTREE` (or a commit not in the worktree) is stored as *pending* with the worktree's tree SHA and bound to
  the next commit made from the app. If that commit's tree differs from the tree the agent described (you edited
  after the turn), the handoff is bound with `tree_matches: false` and the review is told to recheck. A handoff
  naming an existing commit is bound to it at once.
* The review prompt gets the handoff for the reviewed commit; otherwise the latest earlier one, marked as for an
  EARLIER commit (reuse only where the cited code did not change, with the reason); otherwise “no handoff:
  establish the evidence”.
* Handoffs from outside the app: `POST /github/pr/{o}/{r}/{n}/evidence/handoffs` (also `…/evidence/reviews` for a
  review written elsewhere; both take `dry_run` to only validate).

## Source at the cited commit

* `GET /github/pr/{o}/{r}/{n}/evidence/source?commit&path&start&end&context` — commit hex 7–40, repository-relative
  path, ≤ 400 lines, context ≤ 200 (UI default 5, **Show more context** +20). Read from the connected local
  checkout when it has the commit, else the file cache, else GitHub's contents API at that ref (never a branch).
  Errors: 404 `SOURCE_UNAVAILABLE` / `FILE_NOT_FOUND`, 403 `REPO_ACCESS_DENIED`, 416 `LINES_UNAVAILABLE`,
  415 `BINARY_FILE`, 413 `FILE_TOO_LARGE`. Rendered as text (never HTML).
* **Decision — permissions reused**: the same owner gate as the rest of the PR tab (`require_owner`); the GitHub
  call uses the server's gh login, so a repository it cannot read gives `REPO_ACCESS_DENIED` while the findings
  stay readable.
* **Decision — any commit of the repository** may be cited (not only the PR's commits): specs, the base, and old
  rounds' revisions must open. Access is still the repository's.

## UI

* **Decision — place**: *Agent findings* in the PR **Overview**, above the conversation (the first thing a reviewer
  reads); the line-comment suggestions stay in **Files**.
* Default view: summary, action, status, numbered steps with status badges; no source until a step is opened.
* Evidence panel: right side (overlay with a backdrop under 900 px), rendered in a portal; snippet tabs per step;
  ←/→ (and `[`/`]`, `j`/`k`) through all of a finding's snippets across steps and files; Esc closes and focus goes
  back to the control that opened it, with the scroll position restored. Snippets load on demand with loading,
  error and Retry states; a request counter makes the last selection win; fetched snippets are cached per page.
* Rounds: a round selector; *N new / resolved / changed / outstanding* chips; *Changed: was …*; *Resolved at
  <sha>*; outstanding findings listed separately with *From R1 at <sha>*; a banner when the PR head moved past
  the round shown.
* Follow-ups: **Ask about this finding…** opens a discussion through the existing PR discussion path; its quote
  names the PR, the reviewed commit, the finding and the step last opened, and tells the agent to answer about
  that revision and say when a newer commit changes the answer.

## Acceptance coverage

| req.md case | Where tested |
| --- | --- |
| Default view (no source until opened) | e2e |
| Cross-file A → B → C | e2e (panel, 3 files), backend (source) |
| PR update / unavailable revision | backend (R2, carried, source of the old revision; `SOURCE_UNAVAILABLE`), e2e (round R2, stale banner, removed revision) |
| Observed outcome vs inferred root cause | backend, e2e (`F-runtime`) |
| Rapid switches | e2e (slow file answered after a later selection) |
| Pass-through vs defaulting wrapper | acceptance repo (`_forward` vs `_harden`), backend, real agents |
| Unknown boundary value | backend, e2e (*Mapping needs verification*) |
| Contract conformance (A+B prohibited) | backend, e2e (*Violation*, *Block merge*), real agents |
| Module-boundary ordering | backend (`contract_gap`) |
| Two flags / cache state | scripted finding `F-flags-cache` (rendered; no special handling needed) |
| Legacy / permissions | backend (bare list → drafts only; 403 for non-owner; `REPO_ACCESS_DENIED`) |
| Handoff at X, resolved at Y | backend (scripted agents through the app, PR Development binding), real agents |

## Real-agent run (2026-11-30)

`tests/acceptance/real_agents.py /tmp/opencode/real-run` ran the installed `opencode` (its default model) three
times. It used the app's own prompt parts (`implementation_context`, `build_pr_prompt` + `review_context`) and the
app's parsing, validation and rounds. There was no server and no GitHub, and rounds were kept in memory. All 8
checks passed:

* **Handoff at X** (54 s): the agent did not leave the bypass unverified. It traced it and **proved** the
  violation (`submit_fast` → A|B without C → §3.3, observed). It also separated the stub's `ok:3` from contract
  permission. Unverified scope: plugin-provided bits, external callers, real FlagLink behavior. req.md expected
  "bypass unverified"; an agent that proves it is better, so the check accepts either.
* **Review R1 at X** (82 s), 3 findings:
  * `F-fast-ab-no-c`: Block merge, Observed, *Violation*, 5 steps, each with evidence;
  * `F-plugin-unvalidated`: Verify before merge, *Mapping needs verification*. The app downgraded the agent's
    "observed" to unverified because a decisive step was unverified (1 correction);
  * `F-no-tests`: Optional improvement.
* **Review R2 at Y** (86 s): kept the ids. `F-fast-ab-no-c` was **resolved** with evidence at Y, `F-no-tests`
  changed, `F-plugin-unvalidated` unchanged, and there was 1 new finding (`submit_fast` now equals
  `submit_safe`).

The prompts, answers and rounds are in the output folder (`*.prompt.md`, `*.answer.md`, `*.round.json`,
`results.json`). Not run: the agents through the running app against a real GitHub PR. That would need a real
repository and PR; the app path is covered by the scripted agents.

## Open questions

1. **kv vs a table** for rounds and handoffs (fine at ≤ 20 rounds per PR; not queryable across PRs).
2. **Commit scope of the source endpoint**: any commit of the repository is readable by the owner. Restrict to
   commits reachable from the PR's history? (Would break specs/base references and force-pushed old rounds.)
3. **Resolution by argument alone** (≥ 20 characters at the round's commit) — accept, or always require evidence?
4. **Handoff for commits made outside the app** (pushed from a terminal): not bound automatically; the pending
   handoff stays until the next app commit or the next handoff replaces it.
5. **Severity vs action**: line-comment suggestions keep *blocker/major/minor/nit*; findings use the three
   actions. Should one map to the other?
6. **Flaky e2e tests**: in two full runs, two different existing tests failed once each, both unrelated to this
   work: "Local files … over ssh" and "layout: font settings…". Each passes alone, and the suite passed with
   `--retries=1` (113/113). Because the suite runs serially, one failure skips everything after it.
7. `frontend` type check with `--noUnusedLocals` reports `COMPOSER_HINT` unused in `DevAgentPanel.tsx` — already
   so on `main`, left alone.
