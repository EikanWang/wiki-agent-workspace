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

The store `author-perf` has the `core` pack only: Integer, Text and Boolean records, arithmetic tasks, Ends,
Approval and Clarification Waits, the isolated local write, the expression test provider and the Skill, Model,
Tool and Policy editors.

**Limitation of this candidate.** The performance capability pack is not implemented: there are no profile,
measure, rank, guard or merge-verification capabilities, no target or guard workloads, and no observation service.
The P-A to P-E scenarios therefore cannot be run on this build. See `receipts/known-gaps.md`, section
"Performance pack".

The author can still:

- build the control structure (a bounded Loop with a goal Decision, an Approval Wait before promotion, and an End
  with completed and partial results) from core capabilities and Agents whose Skills compute with expressions
- run it on typed values
- debug it

Record this as a partial trial. It does not satisfy U02.

## Scenarios (for a later candidate with the performance pack)

| ID | Scenario |
|---|---|
| P-A | 100 → 76 → 69 µs, two promotions, 31% latency reduction. |
| P-B | Candidate 99, incorrect output, guard 204 and guard above 204. |
| P-C | Hold, reject, retarget or replace a head; replay a confirmed merge after restart. |
| P-D | Goal 80, goal 100, Round limit one. |
| P-E | Swapped estimates; empty inventory. |
