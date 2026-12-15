# Agent Studio V15.4 · Review record

**General-Purpose Visual Programming Environment for Agent Systems**  
14 December 2026 · English implementation handoff

**Decision for the implementer.** Begin MS1 in an empty application repository. The offline designer, the evidence tools and the diagnostic scaffold can be exercised now. All installed-product results are unverified. MS1, MS2 and MS3 owner decisions remain **PENDING**.

## Corrections and regression targets

| Finding | Corrected contract or behavior | How to catch a recurrence |
|---|---|---|
| A new repository and an upgraded store had incompatible success criteria. | F01 separates the 15-file M0 diagnostic at 002 from the candidate at 007 or 008. Graph schema 4 is separate. F02 retains the diagnostic path. | Compare two initializations, restart the worker and inspect one queue result. Require separate browser and service evidence on the installed build. |
| UI editors and metering could be scheduled before their inputs were available. | K01 and T01 wait for both A02 and A03. K02 and T01 meet at A04. | Reject removed prerequisites, changed task cards and missing task receipts. |
| Selecting or converting a component could mask a loss of version behavior. | C02 includes one-site rollback with a new parent, a sibling and an existing invocation. C04 covers native same-store transfer. L01 and L03 extend portability. | Require WFA-12 and an atomic failed import alongside the successful round trip. |
| A historical branch could repeat intake or hide usage. | H01 includes a completed clarification under a flat caller, missing frames, private simulated values, one new return and separate inherited and new charges. | Require DAT-05 at H01. Compare parent and child dispatch ledgers. Test seven-Round cuts separately from the optimization lab. |
| An admitted reply could retain authority after revocation. | RT-14 fences a reply revoked between admission and resolution. No usable binding or business dispatch follows. | Assert T13b and T15 ordering with a protected denial receipt. |
| An old feature link could be valid but unrelated. | 43 of 212 source entries have revised feature links. Earlier IDs are retained. | Check direct card-to-case routes, including both WIKI-02 and PERF-01 from R20-05. Reject a plausible unrelated mapping. |
| A digest could identify an arbitrary attachment. | Each submitted row now has a matching entry in a local JSON receipt index, scoped to the milestone, build and catalog. Supporting bytes are hashed separately. Shared content needs a locator for each observation. | Reject unrelated bytes, mismatched observations, missing artifacts, copied files without locators and incomplete human references. Check the underlying facts independently. |
| A technical submission could be confused with acceptance. | U01 accepts only 228 technical trace receipts and four untouched human rows in candidate-only mode. Complete review uses all 232. No checker signs a decision. | Reject a prematurely filled human row, an omitted row, a candidate checked as final and use of candidate mode on a later milestone. |
| Frozen inputs could bar a legitimate author edit or disclose an unseen task. | Freeze executables and the base catalog. Version author work separately. Commit privately to the blind exercise before freezing. Reveal the task after the manual regression and the expected results after both trials. | Verify trial manifests, the private commitment, original outcomes, changed wire and cross-store behavior. |
| An introductory message appeared only as prose. | Guide → Try input uses the open graph, a one-run override, an explicit draft preview, Undo and shared debugging. | Confirm 17 with default 1, then apply and undo 17. On a real local graph with a breakpoint, the expression `value * 3 + 2` yields 53. Reject stale confirmations. |

The two native walkthroughs also separate questions from approval, independent searches from citations, an active claim from its history, retries from Rounds, and verified measurements from hypotheses. The normal performance target of 70 µs and the separate PERF-01 recovery target of 76 µs use different trials. The remeasurement input for h1b is injected explicitly. The local Wiki exercise and the native Wiki service have separate data and no interchangeable receipts.

## Reproduce the handoff checks

Use an unchanged extraction and the documented CPython and Node runtimes. Keep test output and the future application outside this folder. Run from the directory containing START_AGENT.md.

```sh
python3 -B checks/verify.py --full
```

The full command includes the plan, trace, evidence, rehearsal and cold-start checks. To reproduce one issue, use the focused command below. The HTML files already contain their data and scripts. Regenerating them is unnecessary for verification.

| Area | Checks performed on this handoff | Result |
|---|---|---|
| Scheduling | `python3 -B checks/check_milestones.py` | 40 task cards, 30 through U01, 27 groups and 30 negative plan and template checks passed. |
| Coverage | `python3 -B checks/check_coverage.py` | 212 source entries, 60 feature entries and 372 dispositions reconciled. 22 negative cases passed. |
| Receipts | `python3 -B checks/test_review_evidence.py` | 16 tests passed with disposable synthetic evidence, including candidate and completed review paths. |
| Graph behavior | Node test suites for the two projects and the reference engine | 20 project tests and 80 reference tests passed. No skipped tests. |
| Interaction | `node checks/test_input.cjs` and `node checks/test_rehearsal.cjs` | Embedded graph logic, message handling, seven component choices, scoped adoption, four forks, usage and reset passed with simulated UI controls. |
| Compatibility | Preserved handoff verifier and cold-start scaffold | 16 legacy groups and eight scaffold tests passed. The two sets can overlap. |
| Recovery | Separate worker processes on one disposable store | Enqueue 7, observe result 8 and two events. Three process ticks report 1, 0 and 0. Replaying the same key preserves the ID. A changed payload conflicts. |
| Publication checks | Reopen the ZIP, compare every member, verify the older sources, render the PDF and compare guide text with HTML | All 20 pages have matching numbered HTML topics. The reader contains 47 topics including the exercise and searchable map. All 733 V14 members including the embedded 701 V13.7 members are byte-identical to the earlier distributions. |

The final 369 in-scope observations include the earlier 232 and 357. Three research rows remain outside release scope. Four conditional rows need a pass or an authorized, evidenced exclusion. Blank registers are intentional. Do not add these counts as independent product tests.

## What still requires an installed environment

The local checks used Linux, CPython 3.12.16, SQLite 3.53.1 and Node.js 24.24.0. A Chromium executable was unavailable. Browser rendering, clicks, keyboard focus and viewport behavior remain unverified. The optional [browser test](../checks/browser_smoke.py) uses an installed Playwright and Chromium to exercise the offline page in a new browser context. Set CHROMIUM_BIN only when an explicit path is needed. Run `python3 -B checks/browser_smoke.py` separately. Its success cannot substitute for the independent trials.

The worker-process test does not establish HTTP service restart or browser persistence. Repeat both on the target host. Windows, production access control, an enterprise Wiki, a live model, real hardware measurements and external writes were not exercised. The offline demo uses bounded phrases and local synthetic inputs. The package cannot verify identity, factual support, authorship or consent by itself. See [Evidence Review](Evidence_Review.md), [Milestones](Milestones.md) and [the owner walkthrough](MVP_Walkthrough.md) before recording any product decision.
