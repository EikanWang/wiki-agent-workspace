# Agent Studio V14

Open [the workbench](index.html) in a desktop browser. Choose **New** to make a project. The starting graph forwards its input to its result. Every project, including those under Examples, opens in this editor. You can remove all example definitions and still design and run a system.

Use [the illustrated walkthrough](Agent_Studio_V14.pdf) for the first run. For application development start with [START_AGENT.md](START_AGENT.md). The older reader in the baseline directory is reference material.

## One experiment on your own canvas

1. Select **Input**. In the right inspector change the value of `value` to the number `17`. Click outside the field or press Tab. Select **Single Agent** in the left palette. Edit the Skill expression for output `value` to `value * 3 + 2`.
2. In **Debug rules**, enable **Break before execution** and enter `value === 53` under **Assert after execution**. Choose **Convert to Workflow Agent**. The editor opens the child. The original Agent is its first operation. The assertion stays at the call boundary.
3. Choose **Run**, then **Into** at the breakpoint. Inspect the call input. **Continue** to get 53 with a passing assertion.
4. Return to **Design**. In the child, select the original Agent. Insert a second **Single Agent** after it. Give its output `value` the expression `value + 10`. Confirm that **Return** reads the second output. Run and continue past the breakpoint. The assertion pauses after the call returns 63. Continue again. The graph finishes and the failed check stays visible.
5. In **Design**, inside the child, click the first Agent's output `value` and then the Return input `value`. Alternatively, select Return and change its source under **Return bindings**. Keep both control arrows between the three operations. Run and continue. The check passes. Select the second Agent's event to see that it still produced 63.
6. Switch between the three runs in the history. The second run still has its old wire and failed check. Follow the Return input to its source. Use **Return to live** before issuing a command from history. A finished run has no continuation.

| Run | Computed values | Return reads | Result | Check |
|---|---|---|---:|---|
| Original child | 53 | First | 53 | Pass |
| Added step | 53, 63 | Second | 63 | Fail |
| Rewired | 53, 63 | First | 53 | Pass |

For a different input, update the expected result yourself. For example, choosing 19 and leaving the check unchanged should expose 59 in the rewired version. The [regression test](tests/vertical.test.cjs) recreates the three runs using editor operations and the shared scheduler.

## Compose your own system

- **Reuse a definition.** Select a predecessor and choose an existing Agent in **Reusable agents**. Bind named inputs at each site. A shared edit affects all sites. Choose **Make independent** before a site-specific change. Shift-select a connected linear chain to extract it as a Workflow Agent.
- **Carry data.** Add a Data node for a constant, or add a field to Input. Use JSON numbers, objects, arrays or quoted text. Add named parameters and output expressions to the Skill. A control arrow determines what runs next. A data connection determines which value it reads.
- **Inspect a loop.** In **Examples**, choose **Batch processing**. Open the Process pairs loop body and select Second batch. Enable the breakpoint, then set its local round to 2. The second call receives 5 in that Round. Continue, select the second call's output in Round 2 and compare 3 with 7 in Round 1. For a nested case, open the carton example and locate R2.2. See [the acceptance exercises](docs/Acceptance.md).
- **Use a custom implementation.** Switch a leaf Skill from **Local expression** to **Agent handoff**. Enter instructions, keep named outputs, then supply a JSON object at the pause. For a programmatic provider, export the project and follow [the host instructions](docs/Host.md). Only the explicitly supplied local adapter invokes an external implementation.
- **Keep a copy.** Export the project before leaving. Drafts use browser storage when available. Run history lives in the tab. **Trace** exports a diagnostic snapshot. Import accepts project JSON, not a saved live continuation. Project and trace files may contain private data. Use synthetic inputs for evaluation.

## What runs here

The local prototype shares one graph model and one execution module between the browser and command line. The browser uses local expressions or manual responses. Parallel arms run in sequence and then join. The local engine stops at 20,000 events. It has no durable server, user authorization, enforced Skill isolation or production recovery. A browser approval is a test input. It cannot grant permission for a real-world action.

The project file is `graph-lab/1`. Product schema 4 and its recovery, safety and revision rules are specified in [the product contract](docs/Unified_Product.md). There is no automatic conversion between the two file formats. Keep the [language reference](docs/Expression_Language.md) with the prototype.
