# Investment decisions | V13.0

[The Pilot-42 manifest](acceptance/M1.txt) governs pilot delivery. The priority list below is an investment ranking, not a dependency chain. See [parallel development](Parallel_Delivery.md) for work allocation.

Use [the build sequence](Greenfield.md) from M0 to M6. Gate Pilot-42 at M5. The product scope includes all baseline contracts. Use the ranking below to prioritize discretionary work. No deployment date or staffing assumption is implied.

Value covers expected frequency and impact. Effort is incremental after listed prerequisites. S means a local change, M spans multiple existing components, L requires new state or isolation, XL changes execution semantics. Confidence describes design evidence, not measured ROI. Mandatory gates precede discretionary investments. Within a stage, prefer a smaller testable improvement that unlocks a later feature. Work sharing no prerequisites can proceed independently.

| Order | Stage | Capability | Value / effort / confidence | Prerequisite | Reason and proof |
|---|---|---|---|---|---|
| 1 | P0a | Visual wiring, validation and version pins | High / M / High | Registry, one worker | CFG-02 proves a user edit controls execution. |
| 2 | P0a | Trace, dependency and resource envelopes | High / M / High | Stable run IDs | Needed before any history can be trusted. Test an opaque adapter immediately. |
| 3 | P0b | Combined inspection with three focused views and read-only navigation | High / M / High | 2 | Trace a rejected 99 and an accepted 76 without calling a provider. |
| 4 | P0b | Sealed boundaries, isolation, round fork and patch | High / L / High | 1-3 | Primary debugging use case. Prove zero prefix dispatch and fresh suffix IDs. |
| 5 | P0c | Three typed assertions and case capture | High / S / Medium | 2-3 | Define correctness before multiplying trials. Detect a deliberately bad promotion. |
| 6 | P0c | Minimal offline regression runner | High / M / Medium | 4-5 | Use the existing executor. Block invalid writes, show unknown evidence. |
| 7 | P1 | Mock PR gate and inbox | High for PR workflows / M / High | 4 | Implement the durable inbox by M2 and the scripted PR pair and merge gate by M4. A patch-only run cannot claim merge evidence. |
| 8 | P1 | Paired baseline and candidate experiments | High / M / Medium | 4-6 | Compare two fresh suffixes with a common budget and capture failures. |
| 9 | P1 | First-difference comparison | High / S / Medium | 3-4 | Reuse trace IDs. Can ship before 8. Measure time to isolate a change. |
| 10 | P1 | CI regression automation | High / M / Medium | 6, stable fixtures | Start with deterministic checks. Track escaped defects and false alerts. |
| 11 | P2 | Propagation overlay | Medium / M / Medium | 9, reliable edges | Promote if reviews repeatedly require manual walks of long dependency chains. |
| 12 | P2 | Cost profiler and critical path | Medium / L / Low | 2, compatible spans | Promote only for actionable, comparable measurements. Opaque providers can use time and attempt views. |
| 13 | P3 | External approval automation | Conditional / L / Low | 3-4 | Evaluate separately. Local watches and live debugging are required at the V13.0 integration gate. |
| 14 | P3 | Read-only diagnosis Agent | Conditional / M / Low | 6,9 | Compare against manual triage on unseen failures. No automatic remediation. |
| 15 | P3 | Node-level reuse | Uncertain / XL / Low | 2,4,8 | Shadow-test potential reuse and invalidation first. No production reuse in this release. |

## First implementation assignment

After the M0 cold-start and restart checks pass, build the M1 profile and an author-created arithmetic Loop. Introduce composition at M2. Complete the first four ranked capabilities and live assertions across M2–M3 before expanding experiments. Use a local worker, durable store and scripted external observations. Start the seven-round case with no provider usage fields. Record an independent call ledger. Demonstrate that round 6 can change while source history stays unchanged. At M5 restore the selected prior binding through a new revision while retaining unrelated edits. Treat launch duplication, unauthorized disclosure or real publication as stop-ship defects.

## Reviewing the investment

The product owner records problem frequency, workflow family and baseline time. The runtime owner records incremental maintenance, new jobs and storage. The reviewer checks outcome quality, false alarms and comparable measurement scope. Calculate monthly net labor hours as investigations times observed minutes saved divided by 60 less support hours. If positive, divide implementation hours by that number for payback in months. Separately report usage-based charges and hardware hours. Do not add cost estimates to actual invoices for the same work. Reorder optional work using the measured evidence. Do not reduce safety controls to meet a cost target.

## Required integration track

Treat conversion and reusable child references as required M2 functionality. Use [the conversion decisions](contracts/Conversion.md) for dependency order, same-site adoption and the additional M6 evidence.

Preserve the [pilot](acceptance/M1.txt). Implement nested scheduling, durable gates, typed assertions, stepping and single-workspace inspection across build stages M2 and M3. Verify [the integrated behavior](acceptance/Integration.md) before claiming V13.0 support. This track takes precedence over effort rankings. A debugger cannot approve an external action.
