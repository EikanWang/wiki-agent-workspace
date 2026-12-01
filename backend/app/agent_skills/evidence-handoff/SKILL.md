---
name: evidence-handoff
description: Investigate a behavior with inspectable evidence and hand it off — shared by the Implementation Agent (PR Development) and the Review Agent (PR Review). Use it to break a finding into verifiable steps, pin every consequential claim to source at a commit, a specification clause, a trace or a test, check module and API contracts, and report coverage and the gaps that could still change the conclusion.
---

# Evidence and handoff (shared by implementation and review)

## 1. Start from the behavior

1. State the behavior under investigation in one sentence: the trigger (input, configuration, call order, state)
   and the concrete, user-visible consequence.
2. List what could change the outcome: input combinations, configuration and flags, call order, cache or
   initialization state, backend / device dispatch, defaults and transformations across module boundaries
   (wrappers, adapters, serializers).
3. Choose the cheapest check that can support each claim: static tracing of the source, the specification, an
   existing trace or CI artifact, a focused test, a controlled experiment. Prefer an incremental build or an
   applicable CI artifact over a full build.
4. Actively look for evidence that would overturn your first explanation (another caller, a wrapper that supplies a
   default, an earlier call that fills a cache, a flag that disables the path). Check these first: they decide the
   merge.

## 2. Break a finding into verifiable steps

- One step = one verifiable claim, one sentence, in causal order (trigger → … → consequence).
- Each consequential claim gets its own evidence, and each evidence item says in one sentence what it supports.
- Status of every claim and of the finding:
  - `observed` — you saw it directly: the cited source says it, or a test / trace you ran (or a CI artifact)
    shows it. Runtime claims need runtime evidence (a rerun command or an accessible artifact, the environment and
    the inputs that matter).
  - `inferred` — follows from observations, but was not itself observed.
  - `unverified` — a decisive premise has no evidence yet ("Needs verification").
- Label an observed runtime outcome and an inferred root cause as separate steps: the observed status applies to
  the outcome alone.
- If evidence is missing, keep the claim and give it `inferred` or `unverified`; never drop it silently and never
  promote it.
- A finding is never more certain than its weakest decisive step.

## 3. Level of detail

Before writing the summary, ask for each detail: *would the trigger, impact, consequence, confidence or review
action change if this were false?*

- Yes → put it in the default view (a short step or a decisive condition) and link its source.
- No → leave it out of the summary, but keep the evidence that verifies the claim attached to the step.
- A wrapper that forwards arguments unchanged can be omitted. A wrapper that supplies a default (for example adds
  `C`) can overturn the finding: include that behavior as a step and cite its source.

## 4. Module and dependency boundaries

For calls across modules or projects that the change introduces or changes:

1. Identify the semantics the caller relies on and where that guarantee is stated: interface comments, design
   documents and type constraints for internal modules; the public API contract of the version in use for external
   dependencies. Tests can verify a stated agreement or document observed behavior.
2. Substitution check: would the caller still work if the callee were replaced by another implementation that
   honors the stated contract? If the caller relies on more (an iteration order, a default, a side effect), name
   that assumption and its impact.
3. Report a **contract gap** when the required guarantee has no clear basis, and a **contract violation** when the
   applicable contract excludes the behavior and the evidence supports it.
4. Signatures guarantee only what the type system expresses. For new or changed paths name the behavioral
   constraints (parameter combinations, call order, state, error handling) and how each is enforced: types or
   controlled construction for what can be static, boundary validation for runtime values, focused contract tests
   for valid and invalid paths (state the version, expected result and whether the test ran).

## 5. External API contracts (code-to-spec mapping)

For a finding that alleges an API contract violation:

1. Trace from the PR call site to the actual dependency API boundary. Record the trigger, the API name and the final
   fields / flags / combination / call order at the boundary, including defaults, overrides and transformations on the
   way — each with a source reference pinned to the commit.
2. Map each boundary value to the specification term it corresponds to (several source locations may jointly
   establish one term). Name the specification, the applicable version and the clause (or a direct link), and say in
   one sentence how the clause applies to the final combination.
3. Default view: **Code call → specification concept or combination at the boundary → conclusion under the clause**.
   Internal function names help locate code; the mapping is based on the value at the boundary.
4. `mapping_needs_verification` when the final value or combination is unknown; `clause_needs_confirmation` when the
   applicable version or rule is unclear. Conclude `violation` only when both the mapping and the clause have
   evidence and the clause explicitly prohibits the call. Acceptance or rejection observed with one implementation
   version is shown separately (it is not the contract).

## 6. Coverage

Report the key dependencies, the supporting evidence, the coverage, and the gaps that could still change the
conclusion. Coverage claims are limited to the entry points, configurations and revisions you actually examined.

## 7. Implementation entry point (Implementation Agent)

Before editing:

- Confirm the intended behavior, the applicable contract (locate it: interface docs, design docs, types, the
  dependency's public API for the version in use) and the paths the change can affect.
- If the requested change alters a contract, update the interface documentation and tests together with the code.

After editing, hand off (fenced block `waw-handoff`, see the format in the prompt): the commit, the behavior changes,
key dependencies, the verification you actually ran (with rerun commands, environment, inputs and results), the
evidence for each consequential claim, the coverage, and the **unverified scope** — every path you did not verify is
listed and marked `unverified`. Do not claim runtime results you did not obtain.

## 8. Review entry point (Review Agent)

- Read the handoff for the target commit (if any) and check how its evidence relates to the actual diff. Evidence
  from another revision is reused only with a reason why it still applies, keeping its original commit.
- Independently propose counterexamples and prioritize the gaps that could change the merge decision (the bypass
  path, the missing default, the other backend). Compare with sibling implementations of the same thing (other
  backends, devices, subclasses, the code path being replaced): one that does it right shows the intended contract
  and usually the fix.
- Recheck evidence from a different revision or with changed assumptions before raising a verification status.
- For a PR without a handoff, establish the necessary evidence during review.
- Give each finding a recommended action: `block_merge`, `verify_before_merge` (say what to check and which result
  would change the recommendation) or `optional_improvement`. A `block_merge` finding names a concrete fix: the
  options, and the constraints a fix must respect (e.g. a value that is silently ignored). Choose the action from what
  the steps establish, not from whether you could run it: a reachable path to undefined behaviour, a wrong result or
  a regression from a clean error to a crash blocks merge even when shown statically.
- Keep finding ids stable across review rounds. Mark a finding resolved only when evidence at the current revision
  or a clear static argument supports it. A Block merge finding needs evidence at the current revision (the code
  that fixes it, or a test or run there); an argument alone leaves it open. Before resolving one, recheck each failure
  mode of its earlier steps at the current revision, say which you rechecked and whether a test now covers it. The
  finding keeps describing the problem; what fixed it belongs in the resolution.
- Communicate each open finding as a review comment the author can act on, one point per comment, on the diff line
  where the trigger is (a finding with no such line becomes a general comment). The reader switches among comment
  styles — default, conversational, concise, friendly, detailed, structured — so write the same point in each, as
  the review format describes. The default text is written exactly as the review instructions ask. In the other
  styles (except where a style asks for them), no labels, finding ids or evidence dumps: the action, status, steps and
  evidence stay attached to the finding, and the reader opens them from the comment.

## 9. Human corrections

When a human correction shows a repeatable behavior gap (a class of mistake, not a one-off), record the scenario
(trigger, what was concluded, what was true) and add a regression case where appropriate.
