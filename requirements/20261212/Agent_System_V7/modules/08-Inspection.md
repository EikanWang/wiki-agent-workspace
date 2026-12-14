# 08 · Run inspection and comparison

A reviewer must be able to answer four questions from a selected invocation. Which component ran? Which versions did it read? Why was this route selected? Which results and effects were committed?

## User-facing behavior

- Open a run from its project or an immutable revision. Filter by run, invocation, loop iteration, fork arm and node. Show run status and exit reason separately from each test verdict. Identify the mode as simulated or live. Display the pinned graph even when a newer head exists.
- Synchronize the selected activation in the canvas and the ordered trace. Distinguish dormant, waiting, eligible, running, skipped, retried and committed work. Show the actual missing input or pending event and its original deadline. A retry is an attempt under an existing operation.
- Inspect a named data version. Show source and permitted lineage, the effective projection, omitted optional fields if visible, unit, activation, value identity and consumer list. Hide unauthorized fields, restricted names and branch information. Metadata access never implies access to raw content.
- Compare two authorized runs using relative paths, iterations and arm coordinates. Report the first differing input, binding, outcome, route, effect or observation. Show changes in measured values separately from values overridden in a simulation. A live result without matching settings or workload identity is not a controlled comparison.
- Replay recorded output without external writes. A simulation from a historical value creates a new run with origin and overrides. A live rerun is a new request with current policy and fresh checks. Permission revocation also applies to old traces and exports.

## Required event information

Persist ordered sequence, run and invocation IDs, node path, loop and arm coordinates, logical operation, attempt, effective component identities, authorized input/output version references, observed outcome, requested route, actual destination, budget changes, effect receipt references and terminal reason. Retain protected authorization and loader details separately from the public projection. Expose raw assembled messages only to authorized test instrumentation under the applicable fixture policy.

**Verify** [OBS-01 through OBS-03](../acceptance/Product.md). Compare the simulated profile case and the [nested fixture](../contracts/Composition.md). An engineer must be able to explain the two outer iterations, three inner attempts and exclusion of the rejected 99 µs result.
