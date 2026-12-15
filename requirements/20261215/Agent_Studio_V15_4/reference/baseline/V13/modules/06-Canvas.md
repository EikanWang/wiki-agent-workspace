# 06 · Workflow canvas

**Goal.** From the palette, an author builds, runs and revises a workflow without adding scheduler code. Read [Native A–D](../contracts/Native.md), [Composition H–I](../contracts/Composition.md) and the schema 2 mapping in [Core §2](../contracts/Core.md). The canvas is the single authoring surface for all three representations.

## First usable flow

1. Choose **New workflow**. Display permitted components and stencils in a searchable palette. Place a data input and an Agent. Select a compatible definition, bind two inputs and verify that each public output creates its own data node.
2. Drag an existing value to a second consumer. Highlight its producer and both consumers. Connect a Decision to typed operands, expose the Boolean and bind the Branch. Label each route. Use Merge for alternatives, Fork and Join for all required arms.
3. Group a region into a Loop. Map initial values, current slots, feedback, repeat destinations, limits and final outputs. Show missing bindings on the diagram. Save incomplete drafts. Validate all routes before execution and let a diagnostic focus the offending node, port or link.
4. Select a valid region and choose **Extract as Agent**. Preview its public interface and any effects. Reopen the child, add it at another site and trace a run from either call site. Grouping as a Loop and extracting a callable child have separate commands.
5. Save, reopen, duplicate, export and re-import. Keep a layout-only edit separate from the executable revision. Expose Combined, Data and Control views, consistent multi-selection, keyboard wiring and undo. Include a text list of connectors and their status so route selection does not depend on color or dragging.

## Validation

Use one host validator for UI, imported graphs and programmatic launch. Detect unreachable work, duplicate producers, unknown outcomes, wrong units, missing mappings on repeats, cycles, missing effect grants, incompatible child returns and hidden information flows. A rerouted decision can never manufacture an approval. Inspect derived schema 2 switches without adding executable steps. When no compatible host is present, preserve the draft and the precise unsupported feature.

**Verify** [VIS-01 to VIS-03](../acceptance/Product.md), [CFG-02](../acceptance/Engine.md), CAN-01 to CAN-14 and CMP-01. Test a graph created in the editor and a separately imported graph. Run the saved revision through the same executor.

## Inspection mode

In run mode add Computation focus to the three authoring views. Use [the inspection record](08-Inspection.md) for one synchronized overlay, result list and timeline. Keep upstream and downstream navigation, skipped paths, current selection, as-of position and nested return navigation available by keyboard. Inspection cannot edit the definition.

## V13.0 integration | Workspace

Build the single workspace and apply UIX-01 through UIX-04. A nested Loop is an editable region that must preserve its interface during lowering. Keep the inspector and history in the parent shell.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 extends the single HTML shell with stencils, graph edits and shared validation. M2 adds nested editing. M3 binds debugging to the same canvas.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Enter the child canvas on conversion and select Step 1. Add existing, new and nested Agents, paired control regions and approval waits. Restore caller focus on return.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
