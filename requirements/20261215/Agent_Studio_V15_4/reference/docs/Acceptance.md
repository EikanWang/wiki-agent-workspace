# Proving that one designer and debugger can handle new work

A developer can make a single demonstration pass by hard-coding a path. A better test changes an edge in a user-created graph, keeps the executable unchanged and asks the debugger to explain the changed outcome. The next test replaces every business concept, then uses the same editor, runner and inspector again.

## What the local suite establishes

Run the following commands from the directory containing `app` and `tests`. Use Node.js 20 or newer. No packages, keys or provider access are required. Choose a fresh output directory for the JSON examples to avoid overwriting earlier work.

```sh
node --test tests/composition.test.cjs
node tests/composition.test.cjs --export eligibility > eligibility.json
node tests/composition.test.cjs --export rewired > rewired.json
node tests/composition.test.cjs --export moderation > moderation.json
node tests/composition.test.cjs --export nested > nested.json
```

The [suite](../tests/composition.test.cjs) builds the projects from plain records and uses the shared expression, authoring and execution modules. Each export contains a self-contained `graph-lab/1` project that can be opened in the local workbench. Save any changes to your current draft before importing. The examples require no data from an earlier project. The expression syntax is described in [the language reference](Expression_Language.md).

For the **product acceptance** pass, first have a tester reproduce the exercise from a blank canvas, then compare that graph with the expected behavior below. The local JSON files support inspection and reproduction. Production graphs use their own schema, identity, validation and permission contracts. Record separate results for the local suite and every UI or integration test.

**Port the behavior through the native compiler.** Local examples A and B have separate terminal Result nodes. In schema 4, use a Decision and named Branch routes, merge the selected values explicitly and reach one End. Merge the approval outcomes inside the flagged path before merging with the ordinary path. Keep the decision and chosen data observable. Treat the expressions as test oracles and use registered typed handlers in the product.

## A. Change a single dependency

Start with an input record of four volunteers on duty, one local reserve and three regional reserves. Set the minimum to six in a separate Data Node. Add a Skill with inputs `staff`, `reserve` and `required`.

| Output | Expression |
|---|---|
| `people` | `staff + reserve` |
| `remaining` | `max(0, required - staff - reserve)` |

Bind the Skill to one Agent and expose both results through a reusable Workflow Agent. Place two calls to that definition in sequence. The local call uses one reserve and the regional call uses three. Both use the same minimum. Bind `gap` on a Branch to the local call's `remaining` port. Test `gap === 0`. The yes path publishes Ready and the no path publishes Recruit. Return both counts with either decision.

| Run | Change from the original | Local count | Regional count | Gap | Decision |
|---|---|---:|---:|---:|---|
| A1 | Original bindings | 5 | 7 | 1 | Recruit |
| A2 | Reconnect only `gap` to `regional.remaining` | 5 | 7 | 0 | Ready |
| A3 | Include one additional substitute in both calculations of the shared Skill | 6 | 8 | 0 | Ready |
| A4 | Add the substitute only in a fork of the local plan | 6 | 7 | 0 | Ready |

A2, A3 and A4 each start from A1. In A2 compare the two graph definitions. The only changed executable setting is the producer of the Branch input. Click the decision in each trace. Each read must resolve to that run's correct invocation and port. Both calls execute. The inactive terminal path has no operation. Previously recorded values remain unchanged.

**Prove the editor operations compose in A4.** Fork the local call site. Convert its inner Single Agent to a Workflow Agent. The original configuration must remain on the first executable step. Run once before adding a second step and reproduce A1. Then add a new Agent taking both previous outputs. Return `people + 1` and `max(0, remaining - 1)` under the original port names. Extract the two plan calls into one Workflow Agent. A4 must remain unchanged after extraction, with the extra operation occurring in the local invocation only. Open the nested output and trace both sides of every crossed boundary.

## B. Replace numbers with text and a human decision

Create an independent message workflow. Use the literal text `Urgent: room change` and a policy keyword of `urgent`. A Skill receives `text` and `needle` and produces `normalized = lower(text)` and `review = contains(lower(text), needle)`. Branch on the Boolean. Send the flagged path to a Human Approval node with the normalized text bound to it. The ordinary path delivers immediately.

- Set a breakpoint before the screening Agent. The text is bound and no screening result exists yet.
- Resume. The execution waits for approval with `urgent: room change`. Approve in one run and reject in another. Require Deliver and Hold respectively.
- Change the draft message to `Ordinary meeting` after the first run has started. The captured run still sees its original message. The next run skips the approval operation and delivers `ordinary meeting`.
- On a separate run with the original message, disable the breakpoint and assert `review === false` after screening. The assertion must fail after the output is recorded. Resume and approve. Execution completes with a failed quality result. Screening must appear once.

The local approval exercise records a Boolean choice. The production test must independently verify reviewer identity, authorization, the pending request, duplicate actions and recovery.

## C. Identify a particular Round inside a reused workflow

Pack an order of 11 items in cartons of four. Each local packing step adds two. The outer Loop starts a new carton with the carried count. A Workflow Agent owns an inner Loop that stops when it reaches the current carton target. The goal is to fill whole cartons, so the final count is 12.

| Outer Round | Starting count | Target | First local result | Second local result | Outer decision |
|---|---:|---:|---:|---:|---|
| 1 | 0 | 4 | 2 | 4 | Repeat |
| 2 | 4 | 8 | 6 | 8 | Repeat |
| 3 | 8 | 12 | 10 | 12 | Exit |

1. Set a before breakpoint on Add items for local Round 2 and step over the outer Loop. The breakpoint still stops execution. Expect three stops with input values 2, 6 and 10, each in its own invocation.
2. Select outer Round 2, local Round 2. Inspect the input 6, increment 2 and result 8. Follow the input to the prior local receipt. Compare the same node in outer Round 1, local Round 2. Its input is 2 and its result is 4.
3. Follow outer Round 3's starting count of 8 back to outer Round 2's receipt. The goal stays bound to the initial order of 11. Compare the exact source event and port as well as the payload.
4. Run the unmodified project freely and again with repeated Step Into commands. Require identical outputs, Round coordinates and quality. A recorded trace cannot issue live execution commands.
5. In the local runner, reduce the inner limit to one. The order must fail without publishing a successful root result. For a separate failure, restore the limit and change the increment expression to `amount / number`. With two retries, the initial zero causes three failed attempts in the same first local Round. Their input versions remain identical.

For schema 4, declare the inner Loop's `budget_exhausted` publication, including the last verified count. Return a partial outcome to the outer caller, route it explicitly to a partial exit and expose the reason. Never turn a partial carton into a successful order. To test production retries, inject a classified transient provider error through the test adapter. A permanent input error must fail without automatic retry.

## D. Challenge implementation shortcuts

| Challenge | Pass condition |
|---|---|
| Change every project, graph, node, Agent and Skill label. Rename all graph, node, Agent and Skill IDs consistently and shift the layout. | Public results and the sequence of phases, port values, Round positions and checks stay equal. Port names retain their public meanings. |
| Invoke the same plan on both arms of a Parallel node. | Each arm has its own invocation path. Both named records survive the join even when the numeric values match. The local scheduler serializes the arms. Concurrent execution requires separate host testing. |
| Reference a missing output, a producer on a later step or an unbound variable. Add a recursive call or an ordinary backward route. | Validation rejects each independent edit before dispatch. Keep the draft available for repair. |
| Remove all bundled examples. Ask an independent tester to design a third domain using the existing node vocabulary. | The implementation team makes no changes to the runner, inspector, lowering or UI code for that domain. One exported project is enough to repeat the run on a clean host with the required authorized dependencies. |

## Release evidence

The final row requires a new human-authored task. Keep the challenge private from the developers until the build has been frozen. Record the executable digest, project revision, changed binding, selected invocation path, source versions, actual outcome and a replayable trace. Include a screen recording or a browser test proving that each edit and stop occurred on the same project. Mark unavailable capabilities as unverified. Treat the [product contract](Unified_Product.md) and the retained implementation gates as cumulative. The local tests exercise the shared core without the browser, external providers or a persistent production scheduler.
