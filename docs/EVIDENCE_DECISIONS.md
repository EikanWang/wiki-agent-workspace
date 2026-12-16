# Evidence-linked review: decisions and open questions

What `req.md` asked for, how it was built (on branch `agent-evidence-review`, now in `main`), and the decisions made
without the requester present — each is marked **Decision** so it can be reviewed and reverted on its own.

## What exists

| Piece | Where |
| --- | --- |
| Shared skill (both agents) | `backend/app/agent_skills/evidence-handoff/SKILL.md` (§7 Implementation entry point, §8 Review entry point, §9 human corrections); inlined into the prompts by `evidence.skill_text()` |
| Contract, validation, rounds, handoffs, source access, routes | `backend/app/evidence.py` |
| Review entry point | `annotations.create_thread` (`pr_review`) → `evidence.review_context` → `build_pr_prompt(evidence=)`; import in `github_hub._import_findings` |
| Implementation entry point | `development/agent.py` (`HANDOFF_KINDS`, kind `handoff`) → `evidence.implementation_context`; capture `annotations._handoff_hook`; binding in `DevService.commit` |
| UI | `frontend/src/components/AgentFindings.tsx` (findings, rounds, evidence panel, follow-ups): a window opened by **Agent findings (N)** in the PR tab's header or **Details** on an agent comment (`PrDiff.DraftBox`); **Write handoff** in PR Development's agent kinds |
| Tests | `tests/backend/test_evidence.py`, `tests/frontend/app.spec.ts` (“evidence-linked agent findings…”), acceptance repository `tests/acceptance/evidence_repo.py`, scripted agents `tests/acceptance/scripted.py`, real agents `tests/acceptance/real_agents.py` |

## Data contract

* **Decision — one block, two shapes.** The review agent keeps writing its fenced `waw-review` block. A JSON
  **object** `{schema_version, pr, target_commit, summary, findings[], comments[]}` is the new contract; a bare
  **list** is the legacy one (line comments only) and still works unchanged. `comments` keep becoming suggested
  line-comment drafts as before; findings are not GitHub comments, but each comment names the finding it reports.
* **Decision — the comments are what the user reads; the findings are their details** (requested after trying
  the first version, which showed findings as a separate section). Each comment carries `"finding": "<id>"`
  (kept only when the round has that id, else dropped with a note in the run's problem). Stored in
  `github_pr_drafts.finding` (migration `0026_draft_finding`). The finding's action and status are shown as badges
  beside the comment in the app (`finding_info` in the comments response, from its latest round); the steps and
  evidence open from **Details**.
* **Decision — every open finding gets a comment.** A finding without a diff line (code the PR did not change, a
  spec clause) becomes a **general comment** (`subject: "pr"`, path `""`): the agent writes it, or the app writes it
  in plain prose (`evidence.finding_comment`: the summary, then what to check / “needs a fix” / “not blocking”) for each new / reopened / changed open finding no comment reports
  (outstanding and unchanged ones were reported in their round). A comment on a file outside the PR that names a
  finding becomes a general comment that says where. General comments are shown in the Overview, decided like the
  others, and published as part of the review's summary (after your summary, separated by `---`).
* **Decision — comment styles, written by the agent, switchable** (requested): **Default** (the comment's `body`,
  written with the review instructions of `main`, unchanged — the comments still differ, see *Measured* below), **Conversational**, **Concise**, **Friendly**,
  **Detailed** and **Structured**. The agent writes the same point in each style in one run (`"styles": {...}` on
  each comment, `evidence.COMMENT_STYLE`, SKILL.md §8), stored in `github_pr_drafts.styles` (JSON). A style the
  agent did not write falls back to the default text (marked in the app); *Structured* falls back to the app's
  `evidence.structured_comment` from the finding. The app's own general comments (a finding no comment reports)
  have a prose default (`evidence.finding_comment`) and the structured text.
  * One style for all comments: **Comment style** in the PR tab's header, remembered in the browser
    (`pr.commentStyle.v2`, all PRs, default *Default*).
  * A comment's own style wins (its **Style** menu; `github_pr_drafts.style`, `PATCH …/drafts/{id}` `{"style"}`,
    `""` follows the PR's again).
  * **The styles are yours to define** (requested): **✎** next to *Comment style* opens an editor — each style's
    name and description (the instruction the agent follows), add (up to 10), remove, reorder, or go back to the
    built-in five. Stored in the kv table (`comment_styles`; built-ins `evidence.DEFAULT_COMMENT_STYLES`), routes
    `GET/PUT /github/comment-styles`; `evidence.comment_style_text` builds the prompt's COMMENTS part from them.
    *Default* is fixed (the `main` instructions). A change applies from the next agent review: texts already
    written keep their style ids (renaming keeps the id); a removed style is no longer offered and its texts stay
    hidden; a new style has no text until the next review (offered but disabled per comment).
  * **Default uses `main`'s instructions, and is editable** (requested): with no change, the review prompt contains `main`'s
    `review_instructions()` byte for byte (`test_evidence.py` checks that its wording sentence is there), and the COMMENTS part says its wording rules (no
    ids, labels or evidence dumps) are for the other styles, not for `body`. The Default row in the editor holds
    the one sentence of `main`'s instructions that is about wording ("be specific, one point per comment, and skip
    nitpicks unless asked", `github_hub.MAIN_COMMENT_STYLE`); your text replaces only that sentence, the rest of the
    instructions (format, diff lines, summary) stay. Stored in kv `comment_style_default`; `PUT
    /github/comment-styles {"default": ""}` (or `main`'s text) goes back to `main`'s. It also applies to agent
    reviews without evidence. What still differs from `main` in an evidence review: the evidence context and
    findings in the prompt, the `finding` link, and general comments for findings without a diff line.
  * **Measured: the instructions match `main`, the comments do not** (pytorch/pytorch#196574, Dec 2026; the same
    OpenCode agent and model as the PR's earlier agent reviews, the stored `main` prompt replayed vs. the same
    prompt plus this branch's evidence context; 3 fresh sessions each, plus the earlier fresh `main` review):
    | | `main` (4 runs) | branch (3 runs) |
    |---|---|---|
    | comments per review | 14 / 10 / 15 / 12 | 8 / 6 / 4 |
    | same spots as another run (same file, ±12 lines) | 58 % between two `main` runs | 39 % with a `main` run |
    | comments asking a question | 0 / 0 / 1 / 0 | 4 / 1 / 4 |
    | median words per comment | 60–97 | 63–89 |
    | ids, labels or hashes in the text | none | none |
    So the review's *content* changes: the agent comments on its findings and drops most of `main`'s smaller
    points. A style only governs wording, so no style text brings those back. And some tone of the other styles
    leaks into Default ("Could you…?", "maybe…"). Accepted as is (the user's call); if it should change, the options
    are a Default description written from `main`'s comments plus a coverage rule ("comment on everything you
    would without the findings, minor points included"), or a two-step review (Default comments from `main`'s
    exact prompt, then findings and styles in a second run). The run's files are not kept in the repository.
  * **A review block tagged `json` is still read**: one of the three branch runs wrote its review in a
    ```` ```json ```` block instead of ```` ```waw-review ````, which would have lost all its comments. When there is
    no `waw-review` block, the app takes the last `json` block that holds a review (an object with `comments` or
    `findings`, or a list of objects with a `body`; `github_hub._review_block`) and replaces it with the note in the
    discussion as usual. Other `json` blocks (commands, examples) are left alone.
  * Submitting sends the PR's style; the backend publishes each comment's text by the same rule
    (`github_hub.draft_text`). A comment you edited is published as you wrote it, whatever the style.
* **Decision — posted as shown**: what you see in the comment is what goes to GitHub; the badges and the evidence
  stay in the app.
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
  A table would be better once findings need querying across PRs (open question 1).
* **Decision — diffs by stable id.** A round is compared with the earlier ones: *new*, *resolved*, *changed*
  (state, action, status or summary differ; `was` keeps the earlier values), *reopened*, *unchanged*. Open
  findings of the previous round that the new round does not mention are **carried** as *outstanding* with the
  round and commit their evidence is pinned to — silence is not resolution.
* **Decision — resolved needs support at the round's commit**: resolution evidence at that commit, or a static
  argument (≥ 20 characters). Evidence from another revision counts only when marked `reused` with a reason.
  * **A Block merge finding needs evidence** (chosen: the middle ground). A static argument resolves other findings,
    but a blocker stays open on one, with a warning on the round: one confident sentence must not make a blocker
    disappear. This applies when the finding is Block merge in this round *or was in the earlier one* (lowering its
    action in the same round does not get around it). The prompt (`review_format`, the earlier-round note) and
    SKILL.md §8 say so, so the agent cites the fixing code or a test instead.
* The review prompt gets the previous round's findings (id, state, action, status, summary; and the steps of the open
  ones) and is told to keep ids.
* **Decision — a resolved finding keeps describing the problem** (learned from pytorch#203765, where a resolved
  blocker's summary was rewritten as "…used to return…"). In the round, a newly resolved finding keeps the summary
  of its open version; the agent's new summary becomes `resolution.note`. The resolution lists the earlier steps
  it **rechecked** (`covers`, step ids) and the **test** that now covers the fix (`test`, empty = none). The app
  records the earlier steps it did not recheck as `resolution.unchecked` and, for a blocker, warns on the round.
  It does not keep the blocker open for that: evidence at the commit is still the bar, and the window shows
  "Not rechecked: …" and "No test covers the fix." next to it.
* **Decision — one round per review.** Several requests import a finished review at once (the PR, its comments,
  its findings). The import is serialized per PR, and a review (job id) that already has a round never gets
  a second one (#203765 had R1 and R2 from the same review).

## Fixes and siblings

* **Decision — a Block merge finding names a fix**: `fix.options` (up to 4 concrete changes) and
  `fix.constraints` (what a fix must respect, e.g. "priority 0 is silently ignored"). A blocker without one is
  kept, with a warning. The default comment ends "I think this needs a fix before it can be merged." followed by
  the option (or "Either:" and the list) and the constraints; the structured style and the findings window show
  "Fix:" and "Constraints:" while the finding is open.
* **Decision — compare with sibling implementations.** The review format and SKILL.md §8 tell the reviewer to check
  how the other backends, devices, subclasses or the replaced code path do the same thing, and to cite one that does
  it right as source evidence. On #203765 that is the strongest argument ("XPU's version does call SetAllocator").
* **Local checkout, not fetched yet.** The fetch state of the PR head is kept in memory only. After a restart, or
  while a fetch is still running, the review prompt used to say nothing about where the PR's code is, so the agent
  could read the working tree as if it were the PR (#203765 on Nov 17 read an unrelated commit). Now it gets the
  earlier `refs/waw/pr/<n>` if there is one (with its commit, to compare with the head), or the command to fetch it,
  and always "the working tree is not the PR's code".
* **Decision — the action follows what the steps establish**, not whether the agent could run the code: a reachable
  path to undefined behaviour, memory corruption, a wrong result or a regression from a clean error to a crash blocks
  merge even when shown statically (review format *ACTION*, SKILL.md §8).

Checked against pytorch#203765 at `e7eb357` (the commit a GitHub reviewer called the swapped-allocator bug blocking),
with the app's review prompt and the real agent (a script, since the app reviews only the current head):

| | before (Nov 17) | with fix + siblings | + the action rule |
|---|---|---|---|
| finds the bug (registry slot vs `changeCurrentAllocator`, UB on receive) | yes | yes | yes |
| Block merge | no ("major") | no (Verify before merge: not run on a GPU) | **yes** |
| both fixes (keep `get()`, or `SetAllocator(kCUDA, …, 1)`) and the priority constraint | no | yes | yes |
| compares with a sibling | — | the replaced `get()` path | the replaced `get()` path (not XPU's `SetAllocator`) |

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
  review written elsewhere; both take `dry_run` to only validate). `GET /dev/workspaces/{id}/handoff`: the
  workspace's pending handoff and the ones bound to its commits.

## Source at the cited commit

* `GET /github/pr/{o}/{r}/{n}/evidence/source?commit&path&start&end&context` — commit hex 7–40, repository-relative
  path, ≤ 400 lines, context ≤ 200 (UI default 5, **Show more context** +20). Read from the connected local
  checkout when it has the commit, else the file cache, else GitHub's contents API at that ref (never a branch).
  Errors: 404 `SOURCE_UNAVAILABLE` / `FILE_NOT_FOUND`, 403 `REPO_ACCESS_DENIED`, 416 `LINES_UNAVAILABLE`,
  415 `BINARY_FILE`, 413 `FILE_TOO_LARGE`, 400 `NOT_A_FILE` (a folder); 502 `SOURCE_UNAVAILABLE` when the local
  checkout cannot be read. Rendered as text (never HTML).
* **Decision — permissions reused**: the same owner gate as the rest of the PR tab (`require_owner`); the GitHub
  call uses the server's gh login, so a repository it cannot read gives `REPO_ACCESS_DENIED` while the findings
  stay readable.
* **Decision — any commit of the repository** may be cited (not only the PR's commits): specs, the base, and old
  rounds' revisions must open. Access is still the repository's.

## UI

* **Decision — place** (revised): the agent's comments stay where they were (**Files** at their lines; general
  comments in the **Overview** above the conversation). The findings open in a **window**: **Agent findings (N)**
  in the PR tab's header (N = open findings of the latest round) shows all of them; **Details** on a comment opens
  it on that comment's finding (scrolled to and marked; an outstanding one unfolds the outstanding list). Esc, ×
  or a click outside closes it and focus goes back to the button or comment. The evidence panel opens beside the
  window (over it under 900 px, where the window fills the screen).
* **Decision — the style menu is always shown** (requested): a style no comment of the PR has text in is
  disabled (its tooltip says the next Agent review writes it), and agent comments without any style get a short
  note, *older comments: Default only*. Before, the menu was hidden
  for such PRs, which looked broken.
* **Decision — a new review replaces undecided suggestions** (requested): when an agent review brings comments, the
  PR's earlier agent suggestions that are undecided and unedited are removed (`github_hub.drop_suggestions`;
  the run records `replaced`, the discussion note says how many). Kept: applied, discarded and edited ones, your
  own, and a comment on a finding that is still open in the new round and that no new comment reports (a later
  round comments only on what changed). A review that brings no comment replaces nothing.
* **Decision — delete agent comments, of one PR or several** (requested): `POST /github/agent-comments/delete`
  `{"prs": [{"repo", "number"}], "scope": "undecided" | "all"}` → `{"removed": {"o/r#n": k}, "total"}` (≤ 500 PRs).
  In the PR tab (Files, the review banner) and in the review queue's selection bar; one dialog asks *Delete
  undecided* or *Delete all*. Only the app's drafts; nothing on GitHub. A finished review whose comments were not
  brought in yet is closed (`done`, added 0) so they do not come back; a running one is left alone. Neither this
  nor the replacement is a discard: nothing goes to review learning (a deletion of one comment still is).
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

## In-app real-agent run (2026-12-01)

Decided: the real-agent acceptance run goes **through the app** (browser → server → the installed `opencode`, its
default model), not a script beside it, and the reviewer's independence is checked with **controlled handoffs**
(option c). `tests/acceptance/in_app.spec.ts` with `frontend/playwright.in-app.config.ts` (port 8813; the e2e server
with `WAW_REAL_AGENT=1`, which swaps the fake opencode for the real one). `/fake-github/evidence-scenario` makes PR
pytorch/pytorch#102 the acceptance repository: `fresh=1` forgets its rounds, handoffs, agent reviews and comments,
`handoff=scripted` stores a handoff that leaves the bypass unverified (no proof), `head=y` moves the PR to Y. The
test connects a clone as the local checkout whose origin (github.com/pytorch/pytorch, via `insteadOf`) offers only
`main` and `refs/pull/102/head`, so the agent cannot see Y while it reviews X. Every review is an Agent review from
the PR tab in a **new** agent session; the handoff is written with *Write handoff* in PR Development.

| Scenario | Agent | Result |
|---|---|---|
| 1. Handoff leaving the bypass unverified → review at X | ~1.3 min | bypass found with **its own** source evidence (`lib/helpers.py` at X, not reused from the handoff), §3.3 cited, Observed, *Violation*, **Block merge**; a step opens the cited lines at X; Details on its comment opens the finding |
| 2. No handoff → review at X | ~1.2 min | the same, independently |
| 3. Real Implementation Agent's handoff, then review at X | ~1.3 + 1.3 min | the handoff is recorded for X (source `dev:…`); the agent **proved** the violation (ran `submit_fast`: flags 3) instead of leaving it unverified; the review gets it and reports the same Block merge violation |
| 4. PR moved to Y → review | ~1.3 min | same finding id, **resolved at Y** (`ev-resolved`) |

Fixed on the way:
* A cleared agent-review record (`null` in kv) crashed starting a review: `register_agent_review` and its sibling
  now treat it as empty.
* PR Development hid the *Handoff recorded* note: a finished message kept showing the streamed text, not the stored
  one (to which the app adds the note). A completed message now shows its stored text (`MessageView`).
* One review put an unchecked consequence ("a real server may misbehave") as a causal step, so the app correctly
  lowered the finding to unverified (weakest step). The review format now says steps are only the chain that
  establishes the finding; unchecked consequences go in `coverage.gaps`. The next run reported it Observed.
* A run failed once on the provider ("Authentication failed"), a transient outside the app.

Run (after `scripts/setup.sh`, which links `tests/acceptance/node_modules` to the frontend's):
`cd frontend; npm run build; npx playwright test -c playwright.in-app.config.ts`. Results, answers and screenshots go
to `/tmp/opencode/in-app-run/`. It creates real opencode sessions (titles `Wiki: .waw-github/...`, `Dev: ...`) in the
test's temporary wiki directories; delete them afterwards.

## Open questions

1. ~~**kv vs a table** for rounds and handoffs~~ — **decided: kv** (fine at ≤ 20 rounds per PR; not queryable
   across PRs).
2. ~~**Commit scope of the source endpoint**~~ — **decided: any commit of the repository** (specs, the base and
   force-pushed old rounds must open), as built.
3. ~~**Resolution by argument alone**~~ — **decided: the middle ground** (a Block merge finding needs evidence; see
   *resolved needs support*).
4. **Handoff for commits made outside the app** (pushed from a terminal): not bound automatically; the pending
   handoff stays until the next app commit or the next handoff replaces it.
5. **Severity vs action**: line-comment suggestions keep *blocker/major/minor/nit*; findings use the three
   actions. Should one map to the other?
6. **Flaky e2e tests**: in two full runs, two different existing tests failed once each, both unrelated to this
   work: "Local files … over ssh" and "layout: font settings…". Each passes alone, and the suite passed with
   `--retries=1` (113/113). Because the suite runs serially, one failure skips everything after it.
7. `frontend` type check with `--noUnusedLocals` reports `COMPOSER_HINT` unused in `DevAgentPanel.tsx` (already so
   on `main` before this work, left alone) and, since, `MarkdownView` unused in `DiscussionPanel.tsx`.
