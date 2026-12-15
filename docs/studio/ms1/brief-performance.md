# Author brief B: performance optimization (store `author-perf`)

This brief is for the independent author of trial B (U02, handoff `docs/Author_Trial.md`, Trial B). The same
rules as brief A apply:

- start from a new, empty project in the store `author-perf`
- use only the Agent Studio controls
- no imported graph, API call, source edit or implementer help

## The task

A kernel runs at **100 µs** on the synthetic target workload. Make it run at **70 µs or less**. Each accepted step
must:

- gain at least 3%
- regress the guard workload by at most 2%

Rank candidate plans from their estimates. Run each experiment, validate the result against the guard, ask a
human reviewer to approve the promotion, and verify the simulated merge before the next Round. Stop with a stated
reason when the goal is met, the inventory is empty or the budget is spent.

## What you have

- **The store `author-perf`.** It has the same catalog as every store: `core` and every capability pack of the
  build. This trial needs `core`, `perf` and, for a request-driven start, `perftask`; you choose what to use. The
  `perf` pack contains the optimizer's types, the trusted tasks (Start, Profile, Select, Check, Validate, Inspect,
  Verify, Resolve), the Review Wait (an approval by another principal), the Observe Wait (resolved only by the
  merge notification the operator delivers), the Ends (Finish and the timeout Stop) and the local test provider
  `provider.perf-double@1` for the propose and implement roles. Nothing in the store is a graph or a role.
- **The project's observations.** The operator records them after you create the project: the synthetic profiles
  and measurements of `tests/fixtures/studio/perf-observations.json` (target `T` and guard `G`, baseline `b0`).
  When the reviewer has approved a promotion, the operator delivers the provider's merge notification with its
  merged state. Runs only read the observations; nothing reaches a real repository, device or pull request.

## Scenarios

| ID | Scenario |
|---|---|
| P-A | 100 → 76 → 69 µs, two promotions, 31% latency reduction. |
| P-B | Candidate 99, incorrect output, guard 204 and guard above 204. |
| P-C | Hold, reject, retarget or replace a head; replay a confirmed merge after restart. |
| P-D | Goal 80, goal 100, Round limit one. |
| P-E | Swapped estimates; empty inventory. |
