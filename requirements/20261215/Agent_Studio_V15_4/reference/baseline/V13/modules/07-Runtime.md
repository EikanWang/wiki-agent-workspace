# 07 · Execution and recovery

The executor consumes validated definitions and durable work records. The same scheduler runs authored graphs, the two domain fixtures, the editor probe and child invocations. Keep models, profiler jobs, source reads and PR writes behind typed adapters.

## Implementation boundaries

| Responsibility | Behavior to implement | Contract |
|---|---|---|
| Resolve and compile | Strict per-schema loaders, pinned dependency closure, policy and typed port validation, save executable plan | [Shared](../contracts/Shared.md) and [Core §2](../contracts/Core.md) |
| Schedule | Check control and data readiness together. Bind once per logical operation at T02. Allocate a distinct fenced attempt per dispatch at T03 and accept only one terminal result. Apply the result, versions, route and work item in one durable transaction. | [Native B](../contracts/Native.md) and [Core §3](../contracts/Core.md) |
| Compose | Suspend the calling activation, run the child on the same queue, consume a sealed return once and enforce root budgets | [Composition J](../contracts/Composition.md) |
| Isolate | Rebuild each role's projection, authorize actual operations and keep private data outside public traces | [Core §4](../contracts/Core.md) |
| Recover | Persist inbox records, operation intents, sequence checks and deadlines. Resume waits and committed arms. Reconcile uncertain effects. | [Core §3.1](../contracts/Core.md) |
| Report | Seal result, terminal reason, last verified state and evidence. Expose authorized records to the inspector. | [Core §§3.2 and 7.3](../contracts/Core.md) |

The host owns the execution plan. Registry handlers derive typed outcomes from measurements or reviewed records. The scheduler evaluates graph routes. A user-supplied action cannot change graph identity, iteration budgets, active scope or the next work item. Every effect gate checks the authoritative record at dispatch.

## First executable tests

Start with one worker and durable local state. Run the profile demonstration, the arithmetic routing edit, then the three-level composition project. Kill and restart the worker before a wait resumes, during a staged handoff and after child completion. Run duplicate-delivery scenarios with two competing workers. A lost acknowledgment must produce neither a second promotion nor a second charge for the same reservation. Record actual provider usage separately per attempt. A caller waiting on a child releases its worker.

Implement [Wiki](../contracts/Wiki.md) and [performance](../contracts/Performance.md) as registry handlers with distinct contracts and shared execution semantics. Route evidence errors back to research, overreach to writing, changed heads back to validation and failed candidates back to profiling. Preserve exact prior versions. Run domain decisions from the raw fixture facts.

**Verify** [RUN-01 to RUN-03](../acceptance/Product.md), [Engine](../acceptance/Engine.md), CAN and CMP. Missing live adapters require an explicit integration status. The offline suite is a core deliverable.

## Trace publication

Implement [module 08 §4](08-Inspection.md) at the durable transition boundary, including every Loop entry, commit, wait, retry, child call, consumed return, carry mapping and effective exit. Existing commit and authorization rules continue to apply. Index authorized views with stable snapshot pagination. Cover [the inspection suite](../acceptance/Inspection.md) across restart and duplicate delivery.

## V13.0 integration | Scheduling

Implement T01–T15 in one scheduler. Cover NLP-01 through NLP-06 and TXN-01 through TXN-07. Test each publication set before and after commit. Separate business repeats, transport retries and new runs.

Apply [Workbench](../contracts/Workbench.md) and [Execution](../contracts/Execution.md) at the host boundary. Verify the affected [integration cases](../acceptance/Integration.md).

## Implementation order · V13.0

M1 builds a graph scheduler and durable outbox. M2 adds nested activations. M3 completes recovery. M4 installs both domain workflows through that scheduler.

Use [the repository plan](../Greenfield.md) for file ownership, migration dependencies and exit checks.

## V13.0 · Composite contract

Lower the common invocation contract to existing leaf or schema 4 child operations. Validate the active path and enforce one continuation per activation.

Follow [Conversion](../contracts/Conversion.md) and [its release checks](../acceptance/Conversion.md).
