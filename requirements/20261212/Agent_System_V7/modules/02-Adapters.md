# 02 · Model and Tool configuration

Provide two independent definition editors and reuse the same [catalog and adoption path](01-Library.md). A Model profile describes inference. A Tool describes one callable operation. A Skill describes behavior. The Agent Editor binds these definitions to a role.

## Model profile

Display name, adapter ID, provider model identifier, pinned settings, required input modalities, tool-call support, structured output support, time and output limits, and a host-managed connection reference where required. Render options from the adapter contract. Unsupported settings produce a field-level error. Keep secret values out of graph exports, example files, prompts and logs.

Offer a clearly labeled scripted profile that works offline. Allow a permitted isolated check with a small input. Report requested and observed model identity, settings, validation and errors independently of workflow acceptance. When the provider cannot supply an immutable model build, record the exact observed identifier and label that reproducibility limitation. Deterministic replay uses recorded responses or scripted adapters.

## Tool definition

Select a registered adapter and operation. Inspect input and result types, resource scope, required capabilities, timeout, retry class and whether the operation reads or causes an external effect. Configure a permitted subset. Use an explicit registered adapter for a new operation. An imported description cannot register executable code or grant a credential.

A read-only fixture may return a scripted result. Test a write only with an isolated sink. A real effect requires the engine's effect grant, durable intent and reconciliation path. Never let an Agent choose a substitute execution identity, additional Skill, unrestricted path or arbitrary job definition.

## Load and verify

1. When selecting a Model or Tool, compare the profile and Tool schemas with the leaf's pinned handler and Skill. Reject missing required capabilities. Show optional tools separately.
2. Assemble the authorized tool manifest for this specific invocation. Verify permissions again at each call. Include permitted descriptors only. Validate the result before returning it to the model as data.
3. Store a receipt with resolved identities, settings, permitted actions, operation ID, decision and redacted outcome. Recompute access after revocation and isolate fixture resources from live resources.

**Verify** [ADP-01 through ADP-03](../acceptance/Product.md), ISO-01 and ISO-03 in [the engine suite](../acceptance/Engine.md). Missing live credentials may block a live check. Offline authoring and fixture execution remain available.
