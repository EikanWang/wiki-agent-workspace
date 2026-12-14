# Verification plan

Read [Cases.csv](Cases.csv) by module or stage. The CSV identifies each case and the file containing the expectation. For a disputed behavior defer to that file. A case ID is distinct from an evidence ID or graph revision. Test results belong to the implementation repository.

## Release coverage

| Claim | Required checks |
|---|---|
| First end-to-end change | Exercise all five rows of [the profile demonstration](../fixtures/profile/README.md). Check the actual Agent envelope, persistence across restart and earlier binding. |
| Standalone Skill editor | Use [module 03 §3](../modules/03-Skills.md) and the original byte files. Honor its conditional checks for optional integrations. |
| Engine V4 | All 40 [engine cases](Engine.md), including the author-created routing edit, and both domain fixtures. |
| Native V5 | V4 coverage plus [CAN-01 through CAN-14](../contracts/Native.md) and the negative and positive Skill entry points. |
| Composition V6 | Earlier engine coverage plus [CMP-01 through CMP-12](../contracts/Composition.md). Verify old snapshots and child scope after restart. |
| Complete V7 environment | All [product cases](Product.md), the three engine levels and applicable package-editor tests. Distinguish a supported live adapter from a scripted fixture. |

Package-only changes use focused checks under module 03. Re-run shared scheduling, permission, persistence and compatibility cases when changing those boundaries. Keep the same fixtures in UI and automation.

## Fixture map

- [Wiki graph](../fixtures/graphs/wiki-evidence-review.json) and [source records](../contracts/Wiki.md). A stale summary invalidates two claims. Inspect both replacements, original source read receipts and the blocked stale result.
- [Performance graph](../fixtures/graphs/kernel-performance-optimization.json) and [raw measurements and events](../contracts/Performance.md). Compare two PR pairs, two verified promotions and one deduplicated advancement per merge. The extra failed 99 µs attempt belongs to the separate nested fixture.
- [Native latency](../fixtures/graphs/latency-canvas.json) and [native Skill probe](../fixtures/graphs/skill-editor-probe.json). They have zero and one bound Skill action respectively. Compare a two-iteration run and inspect actual historical port versions.
- Nested project. Load [candidate](../fixtures/graphs/candidate.json), [round-cycle](../fixtures/graphs/round-cycle.json) and [optimize](../fixtures/graphs/optimize.json) together. Use the composition contract's handler table. The observation sequence 99, 76, 69 produces two verified parent measurements and three child attempts.
- [Skill vector](../fixtures/skill/edit-vector.json). Keep this expectation file outside the sample package. Compare raw UTF-8 bytes, including CRLF, and both bytes of the binary file. On transports without executable attributes record which mode checks remain unverified.

## Recording results

For each case report case ID, mode, actual revision and environment, exact command or steps, expected observation, observed result, verdict, first divergence and an authorized evidence reference. Record a specific reason for an unavailable or out-of-scope check. Do not convert missing evidence into a pass. A domain exit of partial or blocked can be the required observation. Do not infer performance improvement from a scripted run.

## Change control

Each module owns its commands and acceptance evidence. The central contract owns shared identities and state transitions. When component interfaces change, identify affected consumers, update the owning contract and tests together, then regenerate the index with `python3 tools/check_bundle.py --write-index` from the package root. A new module merits its own brief when it has an independent public interface, failure modes and acceptance boundary. A new icon, control node or instance generally belongs in its existing module.
