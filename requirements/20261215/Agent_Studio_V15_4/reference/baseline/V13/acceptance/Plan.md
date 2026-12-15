# Verification plan

The [capability map](../Coverage.md) separates recorded examples from host evidence. Pilot-42 scope follows [Pilot-42](M1.txt), [architecture scenarios](Architecture.md) and [joint integration checks](../Parallel_Delivery.md). The release candidate must pass all mandatory cases and G1-G6. Broader suites below cover later feature claims.
Use [build stages](../Greenfield.md) for delivery order and [investment priorities](../Roadmap.md) for ranking and [evaluation cases](Evaluation.md) for incremental gates. Full P2 coverage includes the inherited baseline and applicable P0 through P2 rows. LAB rows are future pilots.
Filter [Cases.csv](Cases.csv) by module or suite. Use [Coverage.csv](Coverage.csv) for guide exercises. [Execution_Matrix.csv](Execution_Matrix.csv) preserves the original procedure, source position, required behavior and scope across all 266 cases and six joint gates. Skill checks with a two-column source row use the applicable boundary in section 8.1 of module 03 and the guide expectation. The scenario labels M1 and M2 in Architecture.md refer to an earlier pilot. Use [Build_Order.json](../Build_Order.json) for delivery order and evaluate the applicable suites below. The CSV identifies each case and the file containing the expectation. For a disputed behavior defer to that file. A case ID is distinct from an evidence ID or graph revision. Test results belong to the implementation repository.

## Release coverage

| Claim | Required checks |
|---|---|
| First end-to-end change | Exercise all five rows of [the profile demonstration](../fixtures/profile/README.md). Check the actual Agent envelope, persistence across restart and earlier binding. |
| Standalone Skill editor | Use [module 03 §§3 and 8.1](../modules/03-Skills.md) and the original byte files. Honor its conditional checks for optional integrations. |
| Engine V4 | All 40 [engine cases](Engine.md), including the author-created routing edit, and both domain fixtures. |
| Native V5 | V4 coverage plus [CAN-01 through CAN-14](../contracts/Native.md) and the negative and positive Skill entry points. |
| Composition V6 | Earlier engine coverage plus [CMP-01 through CMP-12](../contracts/Composition.md). Verify old snapshots and child scope after restart. |
| Iteration history | [TRC-01 through TRC-14](Inspection.md) with [independent views](../fixtures/inspection/expected.json) for three synthetic runs. Inspect an active run as well as completed history. |
| Inherited editor and runtime baseline | All [product cases](Product.md), the [debugger suite](Debugger.md), the inspection suite, the three engine levels and applicable package-editor tests. Distinguish a supported live adapter from a scripted fixture. |

Package-only changes use focused checks under module 03. Re-run shared scheduling, permission, persistence and compatibility cases when changing those boundaries. Keep the same fixtures in UI and automation.

## Workflow Agent gate

Apply [Conversion](Conversion.md) to the actual product. Fill a copy of [Conversion_Evidence.csv](Conversion_Evidence.csv) for the same M6 build used by the integrated suites. Run `python3 tools/check_conversion.py results.csv`. For the combined M6 check, also fill a copy of [V11_Evidence.csv](V11_Evidence.csv) and run `python3 tools/check_conversion.py results.csv integration.csv`. This checks the 16 and 25 required records against their scenarios and one shared build ID. Verify the underlying receipts independently. Include all 16 new cases and preserve the previous 250 IDs. The master inventory now has 266 cases.

## Fixture map

- [Wiki graph](../fixtures/graphs/wiki-evidence-review.json) and [source records](../contracts/Wiki.md). A stale summary invalidates two claims. Inspect both replacements, original source read receipts and the blocked stale result.
- [Performance graph](../fixtures/graphs/kernel-performance-optimization.json) and [raw measurements and events](../contracts/Performance.md). Compare two PR pairs, two verified promotions and one deduplicated advancement per merge. The extra failed 99 µs attempt belongs to the separate nested fixture.
- [Native latency](../fixtures/graphs/latency-canvas.json) and [native Skill probe](../fixtures/graphs/skill-editor-probe.json). They have zero and one bound Skill action respectively. Compare a two-iteration run and inspect actual historical port versions.
- Nested project. Load [candidate](../fixtures/graphs/candidate.json), [round-cycle](../fixtures/graphs/round-cycle.json) and [optimize](../fixtures/graphs/optimize.json) together. Use the composition contract's handler table. The observation sequence 99, 76, 69 produces two verified parent measurements and three local Rounds.
- [Skill vector](../fixtures/skill/edit-vector.json). Keep this expectation file outside the sample package. Compare raw UTF-8 bytes, including CRLF, and both bytes of the binary file. On transports without executable attributes record which mode checks remain unverified.

## Recording results

For each case report case ID, mode, actual revision and environment, exact command or steps, expected observation, observed result, verdict, first divergence and an authorized evidence reference. Record a specific reason for an unavailable or out-of-scope check. Do not convert missing evidence into a pass. A domain exit of partial or blocked can be the required observation. Do not infer performance improvement from a scripted run.

## Change control

Each module owns its evidence. For a contract change, review its consumers and update the relevant source, tests, case index and linked examples as one change.

## V13.0 integration decision

Apply [Integration](Integration.md) alongside each applicable inherited suite. Preserve all mandatory Pilot-42 and joint checks. A successful pilot alone leaves the full release unverified. The three LAB rows remain research. The approval experiment in LAB-03 never makes the local breakpoint requirements optional.

## Compatibility proof for WFA-16 and E11

1. Import [the schema 1 source](../fixtures/conversion/legacy-source.json) in an isolated project. The test host explicitly approves [the fixture manifest](../fixtures/conversion/legacy-manifest.json). Verify the original file digest and every path before resolving. Keep the original bytes. Export schema 2 and compare the parsed result to [the canonical Wiki definition](../fixtures/graphs/wiki-evidence-review.json), including omitted maps. Try an absent row, two rows for one site and an altered source. All must fail before dispatch. Keep the old run pinned.
2. Open the schema 2 definition and [the schema 3 Agent probe](../fixtures/graphs/skill-editor-probe.json) through their own loaders. On a host without composition, refuse executable conversion without modifying either definition. Use the native probe for a positive migration. Freeze a separate schema 4 revision with the same Loop and typed ports, `returns` of `completed` and `partial` and the existing finish policy. Compare both original outcomes before wrapping the Agent.
3. Convert `tune/measure` in that new draft. Register a pure End that seals both `verified: LatencyUs` and `saved: DeltaUs` on fresh child IDs. Map child `completed` to `done` and preserve the caller's `compare` destination. With start 100 µs, a goal of 70 yields completed at 69 and a goal of 68 yields partial at 69. In both cases the measurement child completes twice. The caller owns the final business status. Verify that the old probe still runs unchanged.
4. Run `python3 tools/check_conversion.py` from the handoff directory to check supplied fixture metadata and negative mutations. Record actual importer, migration and execution evidence separately in the product test run.
