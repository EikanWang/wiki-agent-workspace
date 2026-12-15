# Practise in the same editor

**V15.4 scope.** Guide topics 1–4 describe the milestone decisions. Topics 8–10 and 16 explain the product language contract. The workbench supports the typed exercises and an optional small message exercise that shares the open project, execution history and Undo. Its parser accepts a few explicit phrases only. Durable clarification, full model interpretation and general draft proposals remain open product work.

Choose **Guide → MS1 rehearsal** for a separate local exercise. Change one Skill version, keep the second site pinned, launch a historical fork and expand the usage records. Switching topics rebuilds this small exercise. Choose **Coverage** to search by feature, case or milestone. These controls neither create a product run nor alter the main practice graph.

Open [Agent Studio](../index.html) in a desktop browser. The workbench runs locally. Choose **Guide** to open the reading dock. Choose a topic from the list, then enlarge the dock for the full wiring tables. Close it to recover canvas space. Use the project selector to return to earlier work. Every example opens a new editable copy in the same designer.

## Try a fresh graph first

1. Choose **New**, select Input and set the value to the number `17`. Leave the field. Choose **Single Agent** on the left. Set the Skill expression for value to `value * 3 + 2`. Set **Assert after execution** to `value === 53`. Enable **Break before execution**.
2. Choose **Convert to Workflow Agent**. Inspect the first child, Run, Into, Continue. Expect 53. Choose Design, open the child if needed and insert another Single Agent after the first. Give the second output `value + 10`. If necessary reconnect Return to the second output. Continue past the next breakpoint and examine the failed assertion at 63. Continue again to finish.
3. In Design, click the first value output inside the child, then the Return input. Run and continue. Verify that both steps ran, the second still returned 63 and the wrapper returned 53. Reopen the failed run in the trace.

## Use a message on the current canvas

Choose **New** and give the project a name. A new graph has an input called value, with default 1, wired to Result. Select **Guide → Try input**. Use **Shrink** to see the graph at the same time. The local exercise takes one existing numeric root field and an integer from −1,000,000 through 1,000,000.

1. In **Run Time**, enter `Run this graph`, choose **Review message** and answer `17`. Review again. The target and proposed override appear. Nothing runs until you choose **Run once**. Result is 17 on the new graph. Inspect the Run Time input and trace. The execution has a private input snapshot. In **Design**, the default is still 1.
2. Refresh the target, select **Design Time** and enter `Set the default to 17`. Review the change. Choose **Discard** to leave the draft untouched. Repeat and choose **Apply to draft**. No run is added. Inspect Input and choose **Undo**. The earlier run remains 17.
3. Preview another change, close the guide without changing topics and edit the project in the canvas. Reopen Guide. Confirmation of the obsolete proposal must fail. Refresh the target and review a new message. Changing mode or field abandons a pending message.
4. Insert a Single Agent with expression `value * 3 + 2`. In Run Time try `Run with 17` on that same graph. Confirm and inspect 53. Existing breakpoints and assertions use the ordinary debugger. Use the normal canvas controls to continue. The original typed path also works.

Clear the panel by changing topics. The local run retains the submitted message and value in its trace and export. Use only synthetic examples. This exercise offers one reply. It rejects unsupported phrases and never selects a different project from the message. It cannot satisfy any native RT, DT or human case.

## Try the two loops

In **Guide**, choose **Wiki practice** or **Performance practice** for a field-by-field recipe. Build each in a new project, including all the named ports and Stop & carry settings. A form may temporarily show diagnostics while a connection is incomplete. Complete the wiring before Run. For a fast comparison, choose **Examples** and open a copy of the corresponding reference project.

| Project | Observe first | Then change one thing |
|---|---|---|
| Wiki practice | The first final review detects stale evidence. The second pass cites E14@1. | Change the Main input hint to the quoted JSON string `"repair"`. The writer gets a second inner Round. Search still runs only twice. |
| Performance practice | Memory first, then compute. The synthetic target medians are 100, 76 and 69 µs. | In the loop body's Fixture data change only scores.B0.compute to 31. The first selected plan changes to compute. The alternate path ends at 68 µs. |

**Trace the result.** In Debug, pick a Round, then an Agent event. Inspect its named inputs, outputs and producer links. Select an earlier event to compare. Use Return to live before continuing a paused run. Do not enter confidential material. Export keeps the editable project. Trace exports a diagnostic snapshot. Run history does not survive closing this tab.

## Know the boundary

The workbench packages the V14 project model and scheduler with new teaching projects and documentation. The browser supports deterministic expressions and manual Agent handoff. An optional [command-line adapter](../reference/docs/Host.md) can supply a programmatic response. Parallel arms run sequentially. There is no permission boundary, durable recovery, actual document service or hardware measurement. Use synthetic data.

The native product labs in the guide specify features for the new application. Their two-question review, distinct reviewer sessions, governed PR artifacts and restart tests need the service in [the implementation plan](Implementation.md). The practice format `graph-lab/1` is intentionally separate from schema 4. Never count a worked example as a successful blank-canvas trial.
