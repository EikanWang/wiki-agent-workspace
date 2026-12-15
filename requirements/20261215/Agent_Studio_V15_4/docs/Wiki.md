# Build and debug a Wiki evidence workflow

## S4W · Product acceptance on schema 4

The owner starts with **New project** in the [shared designer](Designer.md). The editable rehearsal below tests a smaller subset and cannot close S4W. The operator may install the following pinned types, four leaf capabilities, local source adapter, tasks and policy in the ordinary catalog. Give the author an empty graph. The author chooses every node, wire, return, repeat destination and limit. Use only the visual editors. Keep the local rehearsal and the earlier schema 2 graph closed during this test.

### 1. Prepare the input and evidence source

1. Add a public Input named `question` of type `WikiQuestion`. In the field editor enter “Does kernel K support Windows in release R2, and did Windows CI verify it in R2?” Add Q1 for Windows support and Q2 for Windows CI verification. Set target scope R2, recognized scopes R1 and R2, and permitted source prefix `wiki/`. Keep both critical IDs visible at both reviews. Freeze this input version.
2. Use an authorized read-only local source collection with the exact synthetic excerpts and revision changes in [Wiki §8.1](../reference/baseline/V13/contracts/Wiki.md). The operator controls the source store separately from the graph. For every independent run, use a fresh fixture namespace with only the two initial rows of the [Wiki corpus](../fixtures/wiki-corpus.json). Keep the store and trace of every earlier run readable to authorized users. The test adapter must return real reads and searches over these rows. A row alone grants no approval. For the correction scenario, atomically append the revision 2 summary and the R2 log after the first draft and before Final Reviewer reads. A breakpoint before Final Reviewer lets the operator change the fixture while the worker is released. This is a change in the external source observation. Keep the run's question pinned.
3. Add a **Loop** with maximum 6, body entry **Open** and an iteration counter. In its slot editor create `state` using the catalog's empty `WikiState` initial value. Set phase to `research`, collections empty, draft absent and progress unobserved. Its body current Data node is `S`. Use a single slot to carry the seven logical fields evidence, sourceDecisions, draft, claimDecisions, findings, coverage and progress together with the next phase. The state contains immutable references under host control. The four Agent contexts cannot read this aggregate directly.
4. Choose the root End handler **Render sealed evidence** with returns `completed` and `partial`. The Loop is the root entry. Make all output fields separately inspectable. The names below identify connections within this example. The general engine must work with other names.

### 2. Add the operations and wire the review cycle

Select **Add Node** inside the Loop for each row. Configure each ordinary node's next control destination by following the order below and the two explicit bypasses. Use a fresh typed Data node for each output. In the table `Q` denotes outer input `question`. The form `alias.port` identifies the selected output of the named operation. A Merge's inputs are selected by case. Agent, Task and Merge nodes before **Decide** have one control outcome, `done`. For Branch, choose the indicated case routes. These are native catalog contracts. Keep legacy handler outcome maps in their original loader.

| Alias and stencil | Named input bindings | Outputs and control |
|---|---|---|
| Open · Task | state = S | phase · ReviewPhase, issues · ResearchIssues, ready · Boolean. Project sanitized issues and verify that a rewrite has a usable prior decision. Continue to Path. |
| Path · Branch | selector = Open.phase | selected · Case. `research` goes to Search. `rewrite` goes directly to Source merge. |
| Search · Agent | question = Q, issues = Open.issues | batch · EvidenceBatch. Continue to Check. |
| Check · Agent | question = Q, batch = Search.batch | report · SourceReportRef. Continue to Assess. |
| Assess · Task | question = Q, state = S, batch = Search.batch, report = Check.report | updated · WikiState, ready · Boolean. Validate every decision and the current pass's independent searches. Stage source findings, coverage and provisional progress. Continue to Source merge. |
| Source merge · Merge | Match Path. For `research` use Assess.updated and Assess.ready. For `rewrite` use S and Open.ready. | base · WikiState, ready · Boolean. Continue to Write now. |
| Write now · Branch | selector = Source merge.ready | selected · Case. True goes to Project. False goes directly to Draft merge. |
| Project · Task | state = Source merge.base | verified · ApprovedEvidence, prior · DraftView, issues · WritingIssues, context · ReviewContextRef. Continue to Write. |
| Write · Agent | question = Q, verified = Project.verified, prior = Project.prior, issues = Project.issues | draft · DraftRevision, claims · ClaimIndex. Continue to Review. |
| Review · Agent | question = Q, draft = Write.draft, claims = Write.claims, context = Project.context | report · ClaimReportRef. Continue to Collect. |
| Collect · Task | state = Source merge.base, draft = Write.draft, claims = Write.claims, report = Review.report | updated · WikiState. Stage the candidate review bundle. Continue to Draft merge. |
| Draft merge · Merge | Match Write now. For `true` use Collect.updated. For `false` use Source merge.base. | proposed · WikiState. Continue to Decide. |
| Decide · Task | question = Q, state = Draft merge.proposed, round = Loop iteration | next · WikiState, snapshot · ReleaseCandidateRef, findings · PermittedFindingIds. Bind all four outcomes in step 3. |

**Project prior drafts and issues separately.** A superseded source can still leak through an earlier claim, quoted issue or tool attachment. Build a new authorized DraftView at dispatch. Retain stable claim and affected question IDs plus repair codes. Remove stale or revoked text, citations, quotations, attachments and reviewer-private fields from every projected channel. Verify the assembled Writer input and tool grants after correction. Retain the original snapshot for authorized historical inspection only.

For each Agent, select an approved model profile or the registered local test double and pin one independent role and Skill. Use the role identifiers `wiki.research`, `wiki.source_review`, `wiki.write` and `wiki.final_review` respectively for Search, Check, Write and Review. Install approved typed packages pinned as `wiki.research@1`, `wiki.source_review@2`, `wiki.write@2` and `wiki.final_review@2` under the test registry. Bind through authorized native port projections. Reject unavailable or incompatible package signatures before launch. Verify the installed package revisions and grants before launch. Earlier schema 2 bindings remain pinned to their original versions. Allow Search and Check separate read/search capabilities and Review its own original or immutable snapshot read. Write gets only its four inputs. Keep other roles’ private documents, sessions, query logs, credentials and review notes outside that projection.

The domain records have the field sets and validation rules in [Wiki §§5.1–5.3](../reference/baseline/V13/contracts/Wiki.md). `EvidenceBatch` carries the submitted inventory and gaps. `SourceReportRef` and `ClaimReportRef` resolve to the respective typed decisions and their accepted-attempt receipts. `DraftView` is an authorized prior draft or an explicit empty view. `ClaimIndex` is a read-only projection of the same draft. `ReviewContextRef` permits review of the relevant evidence and dependencies. Issue views carry authorized corrections only. Persist the draft and its claim index under one revision. Reject a forged or mismatched reference. Require exactly one decision per submitted revision and its own current-pass Source Reviewer read attempt, including failed reads. Require a successful read to approve. A resubmission needs a new assessment even at the same revision. An unchanged, unsubmitted approval may survive only while current. Record a distinct independent search per critical question on every source pass, including an empty batch. Only successful searches can support coverage. A failed search leaves a gap after retries. Explicit denial of a required capability fails with `access_denied`. In the state, mark staged observations by their logical operation and Round. A bypass cannot reuse a prior pending comparison as a new search.

### 3. Configure feedback and release

Use the ordinary outcome editor on Decide. Its trusted implementation consumes the current staged observations and authorized carried state. Apply source gate precedence if no draft was evaluated. Use review gate precedence after a new draft or a writer-only repair. Assess.ready is true only for the `usable` outcome from §5.3. Record whether false means `need_evidence` or `unresolved` in Assess.updated. For mixed defects prioritize retrievable evidence and retain pending repairs.

Count research progress exactly once per actual search pass. Key it by the logical pass, including after restart. Use [§5.3](../reference/baseline/V13/contracts/Wiki.md) for the canonical fingerprint of support and blocking issues. Ignore alias IDs and ordering. Initialize the unchanged count at zero, increment on equality and reset on substantive change. At two unchanged comparisons disable further searches. Preserve eligible writing repairs and partial coverage.

| Route | Required progress and release behavior |
|---|---|
| Research followed by writing, including a supported repair | Assess stages the comparison. On the true arm, discard its provisional count. Decide compares the reviewed result to the previous committed fingerprint. |
| Research without a writing pass | Commit the source comparison once. Carry the recorded source outcome through Draft merge to Decide. Recheck freshness and retain only still-valid independently reviewed claims. A skipped Write or Review creates no draft or decision. An earlier verdict cannot approve a new revision. |
| Writing repair | Path bypasses the source pass. Preserve both progress fields. Check freshness again even when prose is unchanged. A newly stale dependency can require research. |

Record the gate choice, requested destination and actual scheduler transfer separately.

| Decide outcome | Data and destination |
|---|---|
| `need_evidence` | Set next phase to `research` and request repeat at Open. Carry all outstanding issues. |
| `rewrite` | Set next phase to `rewrite` and request repeat at Open. The Path bypass skips Search, Check and Assess. |
| `approved` | Exit `approved`. Require verified coverage of Q1 and Q2. |
| `unresolved` | Exit `unresolved_evidence`. Release only the surviving verified subset. |

Set `state.feedback[Open]` to Decide.next. Both repeat requests use this single source. For each of `approved`, `unresolved_evidence` and `budget_exhausted`, publish the same named output `snapshot` bound to Decide.snapshot. All three routes lead to the same End. The host supplies `reason` of type ExitReason. A repeat requested on Round 6 records the request and takes the budget exit without Round 7. A normal approval on Round 6 still wins.

Decide is the trusted release gate. Verify all submitted evidence revisions, active claims and supporting citations without sampling. For each source pass require an independent read attempt per submitted evidence revision and a distinct search per critical question, including empty batches. Require exact UTF-8 quote ranges, authority, context, recency, conflict review, coverage, claim-level support and every claim–citation verdict. Require the Final Reviewer's own authorized access for new approvals. Reject fabricated receipts. Mark unresolved conflicts and unsuccessful searches as gaps. Reopen dependent claims transitively, including unchanged prose. Acquire any external observations outside the write transaction. Apply the [runtime transaction](Runtime.md) to validate and record the fresh observation, recheck current grants and exact versions, invalidate dependencies, decide coverage and route, and seal a terminal result atomically. A stale observation cannot authorize publication. For the standalone Loop use T10 then consume at T11. When called as a child seal at T07 and consume once at T08. A staged snapshot on an allowed repeat has no release authority. On a terminal transfer, including a denied repeat, atomically seal the filtered candidate and exit decision. Bind End.snapshot and End.reason to the Loop outputs. End verifies the seal and returns `document` of type EvidenceDocument, `citations` of type CitationManifest and `unresolved` of type QuestionIds. Only approval yields completed status. Both other reasons yield partial. Render only surviving authorized claims. An empty subset returns unresolved questions alone.

### 4. Inspect the result and change one thing

- Validate and freeze. On Round 1, require E12@1 for the summary and E13@1 for the R1 log. Review both within their respective scopes. The R1 log cannot support Q2 for release R2. In the first draft C7 and C9 both cite E12@1. Stop before Review. Change the synthetic store as described. Continue. Inspect `SOURCE_STALE`, both reopened claims and the transfer back through Open to Search. Round 2 should release C7 citing E12@2 and C9 citing E14@1. Confirm each citation leads to the proper source revision and both independent reviews. An older approval arriving late changes nothing.
- Repeat the same correction in a fresh store but withhold the R2 log. Round 2 reviews C7 against E12@2 and leaves Q2 recoverable. Schedule two further independent unchanged searches without new support or pending writing repairs. Rounds 3 and 4 bypass Write and Review. Expect counts 1 and 2 respectively, four Search and Check calls each, two Write and Review calls each and eight independent question searches, excluding transport retries. Require a partial answer with only C7 and unresolved Q2. Confirm no unverified Q2 text appears anywhere in the rendered document.
- Start a separate run with both correction rows already applied before Search. Inject a repairable overstatement into the test Writer response. With a successful repair require two Rounds, one Search and Check each and two Write and Review calls each. In another run, try connecting Check.report directly to Write. Require a preflight rejection before any provider call.
- In a separate draft optionally **Convert to Workflow Agent** on Write. Keep the original first leaf, verify public ports and role grants, inspect the child and compare results after adoption. Retain the original run and pins. Run the separate legacy conversion suite as specified by [Conversion](../reference/baseline/V13/contracts/Conversion.md).

### 5. Run Time · ask the question in ordinary language

Run this additional MVP trial at S5 in N05, then repeat it independently for human acceptance. Start with the blank project for S4W in [Wiki](Wiki.md). Once you have constructed the review workflow, make the revision callable through a Workflow Agent. For this entry graph use the variant whose pure End also exposes `status` consistent with its completed or partial seal. Keep the original typed example available. Within the same project create a blank entry graph. In the designer, add a **User Input Node** for the public input `request` of type `UserRequest`. Connect the raw request to a manually built **Prepare task** Workflow Agent. Inside its own Loop wire the **Task Understanding Agent** and its `TaskProposal` to deterministic **Validate**. Other callers can still bind a valid `WikiQuestion` directly.

Use the [shared interaction contract](Natural_Language.md) for Ask, Append and the bounded repeat. Wire both child returns to a Branch on `ready` and check agreement with `result: IntakeResult`. Only the true arm maps the immutable `TaskSpec` and authorized profile to one frozen `WikiQuestion`. Bind it to the review workflow's `question` port. Format both `completed` and `partial` returns from that workflow with their sealed status, reason, document, citations and gaps. The false arm formats only the intake gaps and reason. Merge the chosen `UserResponse` and project **User Output** at one root End. A T15 stop cannot produce a normal response. The six-Round review Loop starts at 1 after intake.

| Interaction or observation | Required result |
|---|---|
| In **Run Time**, send “Does kernel K support Windows, and did CI verify it?” | Retain the exact message and authorized `attachmentRefs` and `contextRefs` as separate data. Propose kernel K, Windows, a support question and a CI question. Validate finds that the release is missing. No search, draft or source receipt exists yet. |
| Ask which release applies to both questions. Restart the worker before the reply. | Reopen the same unresolved Clarification Wait. Keep the question, message history and pending field visible. A debugger command cannot answer. |
| Reply “R2, on Windows.” | Resolve that Wait once. Derive Q1 for Windows support and Q2 for Windows CI verification, both in R2. Link the release to the reply and the two questions to the original turn. The permitted prefix and recognized scopes come from the authenticated source profile. Neither message assigns grants. |
| Before the first final review, atomically append the corrected summary and the R2 log. | Invoke the business workflow once. Its two research passes produce the approved C7 with E12@2 and C9 with E14@1. Select the displayed answer to inspect its release event, both citations and the version of `question` derived from the conversation. |

Start a fresh run from the initial rows. At the same breakpoint append only the corrected summary and withhold the R2 CI log. Show the surviving support claim and an explicit Q2 gap in the panel. A conversational summary cannot add an unsupported CI claim. Test a message requesting access outside the permitted collection. Enforce the access policy before any prohibited read. A citation in a message or attachment cannot bypass independent review.

Change the requested release in a fresh run. Inspect the new typed binding before search. Read-only replay of the earlier run must retain R2 and its exact source revisions under current permissions, without new provider calls. Apply the [language acceptance checks](NL_Acceptance.md) to the run and its interaction history.

## Separate local rehearsal

The author has two questions to answer about the design. Can a disputed citation force a new search? Can a writing error trigger a rewrite without making another search? Each action must follow from the editable connections.

Use synthetic data throughout. The quoted records below describe a fictional kernel. The [local workbench](../reference/index.html) exercises one critical question with deterministic Skills. Its editable inputs simulate ranked search hits, source copies and a later freshness check. These are user-entered records. They cannot prove that a source was read or reliable. In this teaching format the source pass has two Result nodes and the writing pass has its own Loop. The native design above shares one budget and uses explicit Merges before one End.

## Rehearsal from a blank canvas

Choose **New**. Leave the [finished rehearsal](../examples/wiki.json) closed until you have attempted the design. For a quick run, use **Import** on that file instead. Both paths use the same workbench.

### 1. Enter the question and the evidence

Select **Input** in Main. Rename `value` to `ask`. Use **Add field** for the five remaining fields. Paste each JSON value into its own field and press Tab. The supplied values deliberately disagree about which revision is current.

**ask** · record

```json
{"id":"Q2","scope":"R2","text":"Did Windows CI verify kernel K in R2?"}
```

**hits** · ordered list of two candidate records

```json
[
  {
    "id": "E12@1",
    "source": "wiki/release-summary@1",
    "question": {"id":"Q2","scope":"R2","text":"Did Windows CI verify kernel K in R2?"},
    "quote": "Kernel K is enabled on Windows. The Windows CI kernel K suite passed for R2."
  },
  {
    "id": "E14@1",
    "source": "wiki/r2-ci@1",
    "question": {"id":"Q2","scope":"R2","text":"Did Windows CI verify kernel K in R2?"},
    "quote": "The Windows CI kernel K suite passed for R2 on the release build."
  }
]
```

| Field | JSON value to enter | Purpose |
|---|---|---|
| `originals` | Paste the full two-record array from `hits` as an independent value. | Simulated allowlist at source review time |
| `current` | Paste an array containing only the second object, retaining its square brackets. | Simulated later source observation |
| `cursor` | `0` | First candidate index |
| `hint` | `""` | Test-only replacement wording for the first draft in each source pass |

### 2. Create the source pass

Select the Main Input and add a **Loop** called **Find support**. Verify its six named inputs read their namesakes from Main Input. Set Maximum rounds to 4. Under **Stop & carry**, select **Keep initial input** for every field now. The editor initially copies fields into feedback and some return names will change. Open the body, name the graph **Source pass** and retain its six Input fields. Body Input values come from the caller.

For each named role below, insert a fresh **Single Agent** after its predecessor. Give the node and library entry the role name. Choose **Local expression**. Replace the comma-separated input names with the listed parameters in order and bind each through **Input bindings**. Rename the first Skill output, delete extra outputs and use **Add output** as needed. Enter one expression per output. Remove extra bindings from Branch and Result nodes with the adjacent ×. Temporary validation errors clear as the graph is completed.

**Researcher** follows Input. Bind `hits, cursor` from Source pass Input. The candidate is the next record from the ranked list. The Researcher has no access to the reviewer's copies.

| Output | Expression |
|---|---|
| `candidate` | `cursor < len(hits) ? hits[cursor] : null` |
| `next` | `cursor + 1` |
| `more` | `cursor + 1 < len(hits)` |

**Source Reviewer** follows Researcher. Bind `ask, candidate, originals` from Input.ask, Researcher.candidate and Input.originals. The equality check covers all record fields, including the exact question, scope and quoted text. The two constant outputs are fallback values used only on rejection.

| Output | Expression |
|---|---|
| `evidence` | `candidate !== null && candidate.question === ask && contains(originals, candidate) && len(candidate.quote) > 0 ? candidate : null` |
| `onReject` | `"SOURCE_INVALID"` |
| `empty` | `null` |

Add a **Branch** named **Source usable?**. Its sole input is `evidence` from Source Reviewer. Enter `evidence !== null`. Keep the default Result and rename it **Reviewed**. Add a second **Result** called **No support**. On the Branch, explicitly choose Reviewed for yes and No support for no. Use **Insert on yes** to add a Loop called **Repair wording** before Reviewed. A rejected source must bypass the Writer entirely.

### 3. Wire the writing pass

Open Repair wording. Name the body **Draft pass**. Replace its Input fields with `evidence`, `current` and `hint`. The editor may have inferred `decision` from the Branch. Delete it. Use null, an empty array and an empty string as placeholders. Wire the actual values at the parent in step 4.

**Writer** follows Draft pass Input. Bind `evidence, hint` to those two fields. It sees neither the unreviewed hits nor the comparison snapshots. Enter the two outputs below.

| Output | Expression |
|---|---|
| `draft` | `{question:evidence.question.id, text:hint === "" ? evidence.quote : hint, evidence:evidence.id, source:evidence.source}` |
| `hint` | `""` |

**Final Reviewer** follows Writer. Bind `evidence, current, draft` from Draft pass Input.evidence, Draft pass Input.current and Writer.draft. The reviewer must compare the entire claim and both references. Enter these two expressions separately. Sibling output expressions evaluate independently.

**status**

```text
!contains(current, evidence) ? "SOURCE_STALE" : draft === {question:evidence.question.id, text:evidence.quote, evidence:evidence.id, source:evidence.source} ? "approved" : "rewrite"
```

**answer**

```text
contains(current, evidence) && draft === {question:evidence.question.id, text:evidence.quote, evidence:evidence.id, source:evidence.source} ? draft : null
```

On the Draft pass Result, use **Add port** or Rename to expose exactly `status` and `answer` from Final Reviewer and `hint` from Writer.

### 4. Connect the two feedback paths

Return to Source pass using the breadcrumb. Select Repair wording. Set `evidence` from Source Reviewer.evidence, `current` from Input.current and `hint` from Input.hint. Set Maximum rounds to 2 and the exit expression to `status !== "rewrite"`. Keep the initial value for evidence and current. Set **Next hint** to `hint`. A repeat clears the injected wording while keeping the approved citation.

Each Result in Source pass must expose exactly the four ports below. Choose the listed producers under **Return bindings**.

| Result port | Reviewed on the yes path | No support on the no path |
|---|---|---|
| `status` | Repair wording.status | Source Reviewer.onReject |
| `answer` | Repair wording.answer | Source Reviewer.empty |
| `next` | Researcher.next | Researcher.next |
| `more` | Researcher.more | Researcher.more |

Return to Main. Select Find support. Set **Next cursor** to `next`. Leave the other five fields on **Keep initial input**. Enter the following exit condition.

```text
status === "approved" || !more
```

Add the after-execution assertion `(status === "approved") === (answer !== null)`. The control path itself must suppress unsupported answers. A debugger assertion only detects a violation. On Main Result expose exactly `question` from Input.ask, `status` from Find support.status and `answer` from Find support.answer. Validate, export the project, then run.

## Observe and challenge the result

| Observation on the unmodified graph | Expected result |
|---|---|
| Outer Round 1, local Round 1 | Source Reviewer accepts the first snapshot. Final Reviewer detects that E12@1 is stale. Its answer is null. |
| Outer repeat | The next cursor comes from Researcher.next through Reviewed. Its value is 1. |
| Outer Round 2, local Round 1 | E14@1 passes both checks. The returned claim cites `wiki/r2-ci@1`, with the exact quote about the release build. |
| Selected earlier event | The stale draft remains visible in the local trace. Only the E14@1 claim reaches the final answer. |

Run each variation from the original graph. In the local workbench a passed check means the graph respected its assertion. Always read the business status as well.

- Set a before breakpoint on **Source Reviewer** for local Round 2. Inspect the second candidate, then step into Repair wording. Trace its evidence back to the approved revision. A breakpoint on Final Reviewer uses the inner Round counter.
- Change only the first quote in `hits`. Source Reviewer must reject it. No Writer event is allowed in outer Round 1.
- Set `hint` to `"Every platform passed."`. The stale source takes priority. R2.1 then requests a rewrite and R2.2 approves. Count two Researcher calls and three Writer calls. Test an assertion of `status === "approved"` on Final Reviewer to observe a failing check at the stale first pass. Continue and confirm the failed check remains recorded.
- Set `current` to `[]`. The last status is `SOURCE_STALE` and answer is null. An empty `hits` array instead yields `SOURCE_INVALID` and answer null. In both cases the outgoing question remains open.
- Set the outer maximum to 1. Its first requested repeat exceeds the local limit. Expect failed execution with no result. The production contract requires explicit budget handling.
- Change all records and the question consistently to describe a different release. Check the new answer against the supplied records. The application code must stay unchanged.

Run the [editor-model and scheduler tests](../tests/wiki.test.cjs) from the package root. They build the project from the empty model, compare it with the supplied JSON and exercise mutations. Completing these commands does not demonstrate human authoring or source trust.

```sh
node --test tests/wiki.test.cjs
node reference/runner.cjs examples/wiki.json
```
