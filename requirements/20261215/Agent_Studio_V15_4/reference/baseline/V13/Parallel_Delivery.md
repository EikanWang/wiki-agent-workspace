# Parallel delivery | V13.0

**Integration order.** Follow [the empty-repository plan](Greenfield.md) for the stage and owner of every card. Independent contract tests may begin immediately. The shared store, policy, editor and scheduler must be built in the new app before integrated checks can pass.

**Conversion.** W01 handles the same-canvas transition. W02 and W03 own compatibility and dependency checks. W04–W07 exercise invoke, return and history. W18–W20 review, adopt and revert a pinned call. W22 includes the 16 additional conversion cases at M6. Preserve Pilot-42 membership.

**Start independently.** Assign one accountable engineer per card. Role labels are suggested responsibilities, not staffing assumptions. Each of the 22 isolated contract tests can start without another completed card. Each owner can begin today with its numbered JSON file. Publish local test instructions, adapter, positive and negative evidence and a versioned example. No team must deploy a service for another team to start.

**Contract scope.** Examples are minimal request and response projections for isolated tests. IDs are fixture aliases. They omit the trusted host context, including actor, permissions, tenant, immutable pins, run and invocation IDs, operation key, current policy and applicable expected versions. They never authorize a write. Use the shared and domain contracts for real execution. No generic JSON routing service or shared private database is required.

| Card | Area | Accountable role | Independent result | Probe | Local check |
|---|---|---|---|---|---|
| W01 | Canvas | Author | Edit one repeat edge without changing pins | graph.edit | Check saved mapping and undo |
| W02 | Graph | Validator | Validate a draft against a fixed catalog | graph.validate | Reject bad limits before dispatch |
| W03 | Catalog | Resolver | Resolve one immutable Skill | pin.resolve | No fallback to latest |
| W04 | Runtime | Dispatcher | Dispatch one operation with a durable key | work.dispatch | Duplicate request returns existing job |
| W05 | Runtime | Committer | Commit event, state and next job together | transition.commit | Interrupt commit and check atomicity |
| W06 | Storage | Snapshot | Read one sealed boundary | boundary.read | Missing snapshot causes zero calls |
| W07 | Inspector | History | Show authorized history at a cursor | history.read | No later value or dispatch |
| W08 | Debugger | Fork | Plan a prefix-only fork | branch.plan | No inherited suffix work |
| W09 | Effects | Workspace | Create an isolated diff | patch.create | No provider writes |
| W10 | Adapters | Meter | Normalize a missing usage field | usage.normalize | Preserve explicit zero separately |
| W11 | Feedback | Capture | Attach feedback to one event | feedback.append | Reject unauthorized evidence |
| W12 | QA | CaseStore | Save one reviewed expectation | case.save | Protect previous expected result |
| W13 | Skills | Revision | Create a separate Skill revision | skill.revise | No automatic adoption |
| W14 | Adapters | Analyst | Read the pinned fixture Skill | skill.invoke | Original pin returns slow at 80 |
| W15 | Adapters | Profiler | Return an external observation only | sample.measure | Never return a verdict |
| W16 | Evaluation | Checks | Evaluate the reviewed condition | case.evaluate | A failed case cannot pass |
| W17 | Comparison | Diff | Align two suffix paths | diff.align | Show missing work explicitly |
| W18 | Policy | Approval | Bind reviewer approval to exact scope | review.authorize | Reject stale or widened authority |
| W19 | Catalog | Adoption | Adopt a reviewed binding atomically | binding.commit | Retry a lost receipt without another revision |
| W20 | Catalog | Rollback | Restore one site as a new revision | binding.restore | Preserve unrelated edits |
| W21 | Feedback | Verification | Resolve feedback from a fresh run | feedback.verify | A failed fresh check reopens the issue |
| W22 | QA | Gate | Evaluate a release manifest | release.evaluate | Unknown or absent results block release |

## Integration checkpoints

| Joint check | Real cards | Why the connection is necessary | Evidence |
|---|---|---|---|
| G1 / Edit | W01 W02 W03 | Only a validated, pinned graph is executable | Change the count loop edge. Re-import both revisions and observe 6 and 7. |
| G2 / Record | W04 W05 W06 W07 W10 | The historical cursor must match the durable state | Crash at commit. Prove one event and one job with no future state exposed. |
| G3 / Branch | W06 W08 W04 W09 W14 W15 W17 | Prove the runtime uses the correct snapshot and fresh plan | Zero prefix calls. Both arms have fresh suffix IDs. No production writes. |
| G4 / Improve | W07 W11 W12 W13 W14 W16 | The test must exercise the revised Skill | One selected defect, reviewed expectation and an independently failing control. |
| G5 / Adopt | W16 W18 W19 W20 W21 W03 | Approval, evidence and binding scope must match | One receipt. Restart, fresh verification, scoped rollback and unchanged sibling. |
| G6 / Pilot | W22 plus evidence from G1-G5 | Only the complete path establishes readiness | Execute the full Pilot-42 demonstration twice with separate stores on one candidate build. |

For early G1–G5 tests, isolate each group and use stubs only outside its listed participants. Run each integrated check once its listed cards meet the [stage dependencies](Build_Order.json). A successful stub test cannot advance a release gate. Each joint test owns a separate store and input. G6 is the full Pilot-42 integration barrier. M6 separately requires integrated product evidence. No mock internal path qualifies at G6. The external model and profiler remain explicitly scripted.

## Coordination rules

- The provider posts an example and version. A consumer submits its expectations against that version. Freeze the pair for integration only. Unrelated cards continue on the previous compatible version.
- Record a blocking dependency only when an invariant cannot be established locally. Name the affected joint check, missing guarantee, substitute, owner and exit evidence. Waiting for another UI, database or deployment is insufficient justification.
- Use in-process interfaces by default. Runtime owns atomic state, event and outbox commits. A revision owner commits head, adoption receipt and audit intent atomically. Other modules receive projections. Do not spread transactions across services to mirror team boundaries.
- The one-way business flow may include a new feedback cycle. Build dependencies must remain acyclic. A consumer targets an interface and examples, never a producer's private implementation.
- Use the frozen probe command from the extracted bundle, for example python3 tools/card_probe.py W08. A consumer can import reply from tools.card_probe for a local double. A provider runs the same examples against its own adapter and compares projected responses. Replace the double only during integration. The double rejects any unscripted request.

## V13.0 integration gate at M6

Keep the 22 cards and G1–G6 unchanged for Pilot-42. Extend W01–W03 for the single workspace and typed mappings, W04–W07 for durable nested transitions, W08 and W21 for branch lineage and fresh execution, W09–W13 for evidence and role isolation, W14–W17 for scripted measurements and typed checks, W18–W20 for authority and version changes. W22 verifies every [integration case](acceptance/Integration.md) against the real boundaries. See [interface ownership](contracts/Workbench.md) for the handoff between implementers.
