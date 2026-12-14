# Agent-Assisted Development and PR Review

## Goals and deliverables

Implement an end-to-end workflow in the existing PR review web app. Users can scan a comment to decide whether to investigate, then click a step to see the relevant source revision with the cited lines highlighted. Deliver a shared Skill or equivalent instructions, separate implementation and review entry points, a commit-linked evidence handoff, structured output validation, a web evidence panel, and acceptance tests.

Assume the project already has a comment list and PR context. Before implementation, identify the existing review entry points, data storage, and repository access mechanisms. Reuse the project's stack and permission model. The first version supports source evidence across functions and files within a PR. Opening evidence retrieves source directly from the specified revision.

## Outcomes

1. **Efficient communication.** Show the conclusion, decisive conditions, and verification status first. Let users inspect evidence, ask follow-up questions, and see what changed in the latest review round.
2. **Accurate review.** The Review Agent independently checks behavior, the applicable contract, and the evidence. It prioritizes paths that could overturn the conclusion and recommends a review action.
3. **Accurate implementation.** The Implementation Agent confirms intended behavior and affected dependencies before editing. It implements and verifies the change against the contract, then hands off the changes, evidence, and unverified scope.

## User workflow

1. Show a one-sentence finding by default. Include the trigger, concrete consequence, and verification status. For cross-file causality, use short numbered steps. Limit each step to one sentence and include as many steps as the reader needs to assess the finding.
2. Clicking a step opens a right-side evidence panel and preserves the comment's position. Show the selected step, file path, revision, highlighted lines, and a small amount of context. Let users expand the context.
3. If a step cites multiple snippets, provide labeled choices such as **Call site** and **Branch condition**. Support previous and next navigation across files. Switching snippets updates the panel in place.
4. Support opening, navigating, and closing the panel with a keyboard. On close, return focus to the triggering control and preserve the scroll position. On narrow screens, an overlay can provide the same behavior.
5. Give each finding a short review recommendation, such as **Block merge**, **Verify before merge**, or **Optional improvement**. If verification is needed, state what to check and what result would change the recommendation.
6. A follow-up started from a comment carries the PR, reviewed commit, finding, and selected step. Display the new target revision when the user switches revisions.
7. After a PR update, show new findings, resolved findings, and changes in judgment by default. Keep outstanding findings accessible. Link review rounds with stable finding IDs. Mark a finding resolved only when verification evidence or a clear static argument supports the resolution for the current revision.

## Shared Skill and evidence handoff

Start from the behavior under investigation. Identify conditions or upstream behavior that could change the outcome. Relevant factors can include input combinations, configuration, call order, cache or initialization state, backend dispatch, and transformations across module boundaries. The Agent chooses among source code, specifications, traces, and controlled experiments. It actively looks for evidence that could overturn its initial explanation. Report key dependencies, supporting evidence, coverage, and gaps that could still change the conclusion. Limit coverage claims to the entry points, configurations, and revisions examined.

- **Implementation entry point.** Confirm the intended behavior, applicable contract, and potentially affected paths. After editing, hand off the commit, behavior changes, actual verification results, and unverified scope. Link each consequential claim to inspectable source, a specification, a trace, or a test. Runtime evidence includes a rerun command or an accessible artifact, plus the environment and inputs relevant to the result.
- **Review entry point.** Read the handoff for the target commit and check how the evidence relates to the actual diff. Independently propose counterexamples and prioritize gaps that could change the merge decision. Recheck evidence from a different revision or with changed assumptions before raising the verification status. For PRs without a handoff, establish the necessary evidence during review.
- **Handoff and reuse.** Both agents use a common evidence format. Review can cite evidence that still applies and add independent checks. When a human correction identifies a repeatable behavior gap, record the scenario and add a regression case where appropriate.

## Agent-to-web data contract

Use the existing structured output mechanism. The table defines the minimum contract for the first version. Adapt field names to project conventions.

| Object | Required fields and conventions |
| --- | --- |
| Review | `schemaVersion`, PR identifier, target commit, and findings. Previous-round reference and changes in this round are optional. |
| Implementation handoff | `schemaVersion`, PR identifier, target commit, behavior changes, key dependencies, evidence references, coverage, and unverified scope. |
| Finding | Stable `id`, `summary`, `status`, recommended review action, and `steps`. The summary is one sentence covering the trigger and user-visible consequence. For a single-step finding, the summary can open the evidence directly. |
| Step | `id`, `text`, `status`, and `evidence`. Each step states one verifiable claim. Step order follows the causal chain. |
| Source reference | `label`, commit SHA, repository-relative path, `startLine`, and `endLine`. Line numbers are one-based and inclusive. Resolve repository identity from the current PR context. |
| Verification status | `observed`, `inferred`, and `unverified`. Display **Observed**, **Inferred**, and **Needs verification**, respectively. |
| Runtime evidence | Optional reference to an existing test or artifact and its observed result. Populate only when the Agent has obtained the result. |

The Skill breaks findings into verifiable steps and attaches evidence to individual claims. A source location can support a claim about a branch condition. Label an observed runtime outcome and an inferred root cause separately. Claims about observed runtime results require inspectable runtime evidence. If evidence is missing, retain the claim with the appropriate inferred or unverified status.

## Evidence and level of detail

Provide inspectable evidence for each consequential claim and explain in one sentence what it supports. Distinguish direct observations from conclusions drawn from them. Mark a claim as needing verification when a decisive premise lacks evidence.

Before writing the summary, check what would change if a detail were false. Include the detail briefly in the default view if it would change the trigger, impact, consequence, confidence, or review action. Put source and runtime details used for verification behind the relevant claim. Omit unrelated details and keep all evidence required to verify the claim accessible.

For example, “Omitting A triggers the fallback” belongs in the short causal chain if the finding depends on it. A wrapper that forwards arguments unchanged can be omitted. If the wrapper supplies a default for A, include that behavior and link to its source because it can overturn the finding.

## Module and dependency boundaries

For cross-module or cross-project calls introduced or changed by a PR, identify the semantics the caller relies on and their source. For internal modules, inspect interface comments, design documents, and type constraints. For external dependencies, consult the public API contract for the version in use. Tests can verify a stated agreement or document observed behavior. Focus on dependencies that affect correctness, compatibility, or the review decision.

Check whether the caller would keep working if the callee were replaced with another implementation that honored the stated contract. If the caller relies on additional implementation behavior, identify that assumption and its impact. Report a contract gap when the required guarantee has no clear basis. Report a contract violation when the applicable contract excludes the behavior and the evidence supports that conclusion.

### Shared contract for implementation and review

Implementation and review use the same existing contract sources. Before changing behavior across a boundary, the Implementation Agent locates the relevant contract, implements against it, and adds applicable tests. If the requested change alters the contract, update the interface documentation and tests with the change. The Review Agent checks whether the implementation honors the contract and cites evidence for discrepancies or gaps. Use type checks, boundary validation, or CI tests for constraints that can be checked automatically. The project maintains the contract. The Skill specifies how to locate, validate, and report against it.

## API contract review and code-to-spec mapping

For a finding that alleges an external API contract violation, identify the API, applicable specification version, and relevant clause. Source or runtime evidence establishes what the path passes to the API. The applicable clause determines whether that call is allowed.

1. Trace from the PR call site to the actual dependency API boundary. Record the trigger, API name, and the final fields, flags, combinations, or call order that determine compliance. Include defaults, overrides, or transformations that change their meaning, with source references pinned to the relevant commit.
2. Support an optional contract mapping in structured findings. Each entry contains the boundary field and value, the corresponding specification term, supporting source references, and verification status. Include the specification name, applicable version, clause name or direct link, and one sentence explaining how the clause applies to the final combination. Multiple source locations can jointly establish a single specification term.
3. Show a short path by default: **Code call → Specification concept or combination at the boundary → Conclusion under the clause**. Each step can open its source or specification reference. Internal function names help locate code. Base the mapping on the value, state, or behavior at the API boundary.
4. Use **Mapping needs verification** when the final value or combination is unknown. Use **Clause needs confirmation** when the applicable version or rule is unclear. Confirm a violation only when both parts have evidence and the applicable clause explicitly prohibits the call. Observed acceptance or rejection by a specific implementation version can be shown separately.

## Contract conformance checks

An interface signature guarantees the constraints the type system expresses and checks. For new or changed paths across an interface, the Review Agent identifies affected behavioral constraints, such as parameter combinations, call order, state, and error handling. It states how each constraint is enforced or verified.

Use types or controlled construction for combinations that can be constrained statically. For values known at runtime, check whether the interface boundary validates them. Reuse or propose focused contract tests for affected valid and invalid paths. State the applicable version, expected result, and whether each test ran. A passing test provides evidence for the scenarios it covers. State the assumptions behind static conclusions and mark paths that cannot be confirmed as needing verification.

## Source retrieval and compatibility

- Read source at the cited commit using the application's existing repository authorization. Validate repository access, path, commit, and line range on the server. Resolve source by repository, commit, and path. Always retrieve the cited revision.
- Fetch snippets on demand. Highlight the cited lines and show up to five lines of context on each side by default. Render source as text. When users switch quickly, an earlier response must never overwrite the currently selected snippet.
- Show loading, error, and retry states. If the commit, file, or line range is unavailable, display a clear error and keep the original comment readable. Keep the existing display for legacy comments and render steps without structured references as readable text.
- Use the project's existing release and permission mechanisms. Keep comment display, review submission, and other PR operations available through their existing entry points.

## Implementation sequence

1. Locate the existing review entry point. Add structured output validation and a cross-file example.
2. Connect step selection to revision-specific source retrieval, highlighting, and restoration of the original reading position on close.
3. Integrate actual Agent output. Complete snippet navigation, error handling, and legacy comment compatibility.
4. Connect the shared Skill to both entry points and add the commit-linked handoff, review-round changes, and comment-scoped follow-ups.
5. Run relevant existing checks and the acceptance cases below. Report changed files, actual results, and open questions.

## Acceptance scope and verification cost

- **Use a small repository to verify the workflow.** Create a quick-running test Git repository with a mock specification and a PR with a known outcome. The normal path goes through a wrapper that adds C. A second path bypasses the wrapper and passes only A+B, which the mock specification prohibits. Run the real Implementation Agent, Review Agent, and web app against it. Check evidence handoff, independent discovery of the violation, and highlighted source at the cited commit. This scenario requires no PyTorch build.
- **Use real PRs to evaluate practical effectiveness.** During the pilot, record human review findings, elapsed time, and build cost. For each claim, choose the lowest-cost check that can support it, such as static tracing, a focused test, or a runtime trace. When the changed code must run, prefer applicable CI artifacts or incremental builds.
- **Reverify affected paths.** Keep the original commit and applicable assumptions with each evidence item. For a new commit, recheck affected paths. When reusing earlier evidence, record why it still applies and retain its original revision. If builds, hardware, or other prerequisites are unavailable, mark the claim as needing verification and state the gap.

## Acceptance criteria

| Scenario | Pass condition |
| --- | --- |
| Default view | Use a real or anonymized long comment. A reader can identify the trigger, concrete consequence, and verification status without clicking. The initial view has no expanded source blocks. |
| Cross-file evidence | In a scenario where A omits an argument, B takes a fallback branch, and C selects the wrong device, clicking B immediately highlights its branch. The user can switch to A and C without another Agent invocation. |
| PR update | After a new commit, old comments still reference the original revision. If that revision is unavailable, show an error and keep the comment readable. |
| Evidence and inference | When the runtime outcome was observed and the root cause still needs verification, display both statuses accurately. The observed status applies to the outcome alone. |
| Reading continuity | After rapid snippet switches, display the last selection. Closing the panel restores the reader's position on the original comment. |
| Relevant details | Use two examples that differ only in wrapper behavior. The default summary can omit a pass-through wrapper. When the wrapper supplies a default, explain how it affects the conclusion and link to the source. |
| Code-to-spec mapping | Use a synthetic specification that allows A, B, C, B+C, and A+B+C, and explicitly prohibits A+B. Use internal helper names unrelated to the specification. One path ultimately passes A+B. A second adds C in a wrapper. For the first path, show boundary values, mapping evidence, and the prohibition. For the second, show how C changes the assessment. Add a path with unknown boundary values and expect **Mapping needs verification**. |
| Contract conformance | Use one signature for both a valid parameter combination and a combination that compiles but violates the synthetic specification. The Agent explains what the signature enforces, where the invalid combination should be rejected, which test verifies rejection, and which paths still need verification. |
| Module boundary | An internal module returns a collection without promising an order. A caller relies on the order produced by the current implementation and fails when it is replaced with another conforming implementation. The Agent identifies the ordering assumption, contract gap, and impact. |
| General dependency investigation | Use one case where two flags jointly control an outcome and another where the first call sets cache state that controls the outcome. Both entry points identify the decisive dependencies, supply evidence, and state coverage. |
| Evidence handoff and independent review | At commit X, the Implementation Agent proves the wrapper path adds C and marks the bypass path as needing verification. The Review Agent reuses the applicable evidence and independently checks the bypass. If it finds A+B, it recommends an action based on the applicable clause. The web summary shows the decisive difference and opens the relevant evidence on click. |
| Round changes and follow-ups | Commit Y fixes the bypass. Review marks the original finding resolved once current-revision evidence supports it, and the summary shows the change. A follow-up from the old comment retains the original commit. Switching to Y displays the new target. |
| Compatibility and permissions | Legacy comments display normally. Without repository access, source retrieval is denied and comments continue to follow existing authorization rules. |

The first version is complete when the user can scan a finding to decide whether to investigate and open the evidence for the selected claim with one click.

