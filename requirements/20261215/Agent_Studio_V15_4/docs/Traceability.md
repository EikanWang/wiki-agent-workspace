# Requirements, implementation and proof

**V15.4 · Normative delivery contract**  
Use one chain from a source requirement to a reusable capability, an implementing task, a milestone demonstration and a receipt on the submitted application. Retain the inherited behavior even where the new task card is shorter. Preserve the three owner decisions and all earlier source IDs.

## What changed

| Gap exposed in V15.2 | Binding resolution | Proof |
|---|---|---|
| Replay was available before branching | [Historical Fork](Historical_Fork.md) moves an isolated fork from a committed Round to MS1. Later patch and multi-generation scenarios stay in MS2. | H01, MS1-A14, V13/DBG-03 and V13/USG-07 |
| Selecting a component could substitute for editing it | [Component Editors](Component_Editors.md) requires seven independent creation, edit, save, reopen and verification paths in one workspace. | A02, K01, K02, C01 and C02. MS1-A02, A03, A11 and A12 |
| Provider usage could disappear before evaluation existed | [Usage](Usage.md) captures facts at dispatch in the original 004 design. Later reporting uses those records. | T01, MS1-A13 and H01. Q02 verifies comparison and delayed reporting. |
| Historical tests had no per-row owner | Every old case, joint check, V14 demonstration and language case now has an explicit disposition. [Evaluation](Evaluation.md) assigns earlier compressed work to Q01–Q03. | The three stage folders contain task, demonstration and cumulative receipt templates. |

## How to trace a requirement

1. Find the source ID in [Requirements.csv](../trace/Requirements.csv). It indexes 188 V13 guide cards, 12 V14 §6 demonstrations and 12 natural-language requirements. The guide includes planning advice and rationale. A link identifies the capability responsible for the subject. Examples and investment estimates do not become mandatory numerical targets.
2. Follow the capability IDs to [Features.csv](../trace/Features.csv). Each entry names the contract, observable criterion, owner, first full evidence deadline, task, acceptance group and checks. The 60 entries comprise 58 product capabilities, one conditional P2 family and one research family. A broad historical group remains subject to every underlying subcase.
3. Look up a check in [Verification.csv](../trace/Verification.csv). Follow its exact action, expected result and cited source, including applicable variations. A source suffix such as #L17 identifies a one-based line in the preserved version. The implemented feature must pass its executable test as well as the applicable inherited checks.
4. Locate the exact group and its **cases** column in the milestone’s Acceptance.csv. Those lists allocate every due check once, at first full proof. A task names the accountable work package. Other modules may be needed for integration. Run unit and component checks at their own earlier boundaries, then repeat the combined check on the integrated candidate. Full historical gates can require later proof even after a native feature passes.
5. Record the observation in a working copy of that milestone’s TraceEvidence.csv. Follow [Evidence Review](Evidence_Review.md). Keep the original row key and metadata. Attach each field-level result or intervention to the receipt. One artifact can serve several rows only if it identifies and supports each assertion independently. Reuse the existing task, trial and language records as supporting artifacts. Do not hand-run the same scenario merely to fill a second form.

**Example.** V13/R32-02 leads to F-FORK. The untouched R6 branch exercises V13/DBG-03 under H01 and MS1-A14. Record the source and child digests and suffix calls. F-LEDGER adds V13/USG-07 in the same group. Show the inherited prefix and new usage separately. Both IDs remain due on MS2 and MS3 builds.

## Exact reconciliation

| Source | MS1 first due | MS2 first due | MS3 first due | Outside release |
|---|---:|---:|---:|---:|
| V13 original cases | 159 | 99 | 5 | 3 LAB |
| Pilot joint checks | 0 | 6 | 0 | 0 |
| V14 integrated demonstrations | 10 | 1 | 1 | 0 |
| Natural-language cases | 22 | 7 | 1 | 0 |
| Native feature demonstrations | 41 | 12 | 5 | 0 |
| **New receipt rows** | **232** | **125** | **12** | **3** |
| **Cumulative rows to reconcile** | **232** | **357** | **369** | |

The 372 dispositions include three research records. These are tracking rows with overlapping demonstrations, not a count of independent tests or implementation results. Pilot-42, the 16 conversion and the 25 integration cases are already inside the original 266. At L02 reconcile the pilot, six joint checks, integration and conversion using the original validators and receipts. At L04 repeat applicable checks on the release digest. Maintain the [historical crosswalk](Legacy_Map.md).

When the V13 sources specify schema 2 or 3, execute that loader at L01 even if the native equivalent already ran at MS1. For example, perform the source and guard checks on the mandatory schema 4 labs first. Retain the exact legacy engine, configuration and fixture checks as separate compatibility work. A new profile-specific case cannot be counted as an old importer test.

The V14 identifiers use the order in [Unified Product §6](../reference/docs/Unified_Product.md). A1–A4 cover the four authoring steps. B1–B3 cover Loop behavior, failure and retry. C1–C5 cover nested calls, parallel approval, isolation, recovery and the unseen project. Conversion itself is due at MS1. A4 additionally requires the second-store exercise at L01. C5 requires a different withheld problem at L03. The exact legacy execution remains due even when a similar native exercise exists.

## Evidence rules and stop conditions

- **Required.** Run the full applicable procedure. A failing or missing required observation blocks acceptance. A correctly refused operation can be a passing negative test. Scope exceptions inside a required case apply only as its source specifically permits. Record the excluded variation, source rule and proof of the unsupported capability with the other results.
- **Human.** Require observed actions by the specified people. At U01 leave exactly four human rows unverified and untouched. Validate all 228 technical rows using --candidate-only in [Evidence Review](Evidence_Review.md). A full review must reject this incomplete attempt. They comprise NATIVE/AUTHOR, NATIVE/REVIEW, NL/HU-01 and NL/HU-02. U02 and U03 must close these rows before the owner decision. Other required observations may involve manual UI checks or authorized actors. A service identity cannot substitute for an independent human.
- **Conditional.** Only V13/DBG-24 may be excluded when the frozen profile offers no authorized hardware benchmark. Only V13/DIF-03 and V13/CST-01–02 may be excluded outside the corresponding P2 claims. A full P2 claim requires all three. Require the declared profile, rule and independent evidence. A missing test or failed supported capability is never a scope exclusion. Keep quota checks, deterministic guards, ordinary comparison and attempt metering active.
- **Research.** V13/LAB-01–03 belong in the inventory, outside the approval denominator. They cannot replace required local controls. No new live integration is authorized by this package.

Use task identifiers such as V15.4/MS1/S1/T01 for metering and Execution/T01 for the launch transition. Use V13/E12 for an editor case and E12@2 for a Wiki source. PILOT/G1 identifies a joint check. The G1 delivery slice belongs to MS2. A receipt retains its original task and firstDue during later regression.

## Change control

The top-level [build order](../plans/Build_Order.json) controls dependencies. The feature and check registers control proof allocation. Module contracts specify behavior. Keep their IDs stable across versions. Add a dedicated disposition before removing or deferring a feature. Require review of every affected caller, source, dependency, stage plan and regression record. Never remove an inherited check to make totals match.

From the package root run `python3 -B checks/verify.py --full`. For scope alone run `python3 -B checks/check_coverage.py`. These commands check the handoff. For actual submissions use the separate [candidate receipt check](Evidence_Review.md) and the [owner decision](Milestones.md). No program may mark the owner’s decision ACCEPT.

## Timing and interpretation

A source card can concern several capabilities. The receipt index must give each ID an observation locator for every shared report. The mapping is a navigation aid. For example, R08-03 concerns recovery and adoption boundaries. R09-02 changes a Skill binding and also exercises evaluation. R20-05 connects repair and performance checks. Earlier advice on prioritization has no independent pass status. The acceptance register and cited contracts define observable tests.

DAT-05 edits a simulated copy of an observed value and closes under H01. WFA-12 covers a single-site rollback under C02. H01 closes the post-clarification integration variant at U01. Keep the seven-Round fixture separate from the shorter performance lab. F01 always pairs disposable M0 evidence with installed-candidate evidence at a submitted gate.
