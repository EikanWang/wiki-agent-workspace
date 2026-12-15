# Nested execution reference

Run from this directory using the Python and SQLite environment in [Greenfield](../Greenfield.md).

```sh
python3 -B -m unittest -v test_model test_recovery test_join test_regression17 test_regression18 test_regression19 test_regression20
python3 -B example.py
```

The example builds a synthetic in-memory trace. The tests cover selection, immutable versions, transaction recovery, retries and parallel joins. The local samples and SQL describe reference behavior. The product must integrate the same guarantees with its own scheduler and persistence.

## 1. Reading a specific commit

For a trusted synthetic recording, a selection carries an owner run and an authorized commit number. Map the saved selection explicitly to the Q7 arguments. Then query the returned operation and Round at the same cut.

```python
from contextlib import closing
from example import fixture, query

with closing(fixture()) as db:
    scope = dict(run="A", cut=50)
    event, = query(db, 7, event="e50.1", **scope)
    path = query(db, 1, round=event["round_id"], **scope)
    ports = query(db, 6, op=event["op_id"], **scope)
    assert [r["local_no"] for r in path] == [6, 5]
    assert {p["attempt_no"] for p in ports if p["direction"] == "out"} == {2}
```

Q6 names the winning attempt on each published output. Its input rows use SQL NULL for the attempt because binding is shared by retries. Q7 recovers the invocation and branch from the Loop when an event belongs solely to a Round. For run-only events the Round remains absent. The Python query helper rejects invalid coordinates, invalid query numbers and malformed cuts. A future cut is rejected because it would reveal additional data on later reads. Omitting the cut requests the entire synthetic history. Direct SQL, query(), export(), head() and recovery_plan() are internal fixture tools and require trusted access.

### Reading a resumable store

Use inspect_at() with the authenticated fixture actor, exact owner run and explicit cut. Each call checks the current grant and reads the result in a single fresh database snapshot. Pin all panes to the same cut. Open a new snapshot for the next request so a revocation takes effect.

```python
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from recovery import seed, connect, apply, history, inspect_at, Conflict

with TemporaryDirectory() as folder:
    path = Path(folder) / "sample.db"
    seed(path)
    with closing(connect(path)) as db:
        for cmd in history()[:5]:
            apply(db, cmd)
        scope = dict(actor="debugger", run="A", op="check:R6.5")
        assert len(inspect_at(db, 6, cut=49, **scope)) == 2
        assert len(inspect_at(db, 6, cut=50, **scope)) == 4
        db.execute("UPDATE fixture_access SET through_seq=49 WHERE actor='debugger'")
        try:
            inspect_at(db, 6, cut=50, **scope)
        except Conflict:
            pass
        else:
            raise AssertionError("the grant exposed a later commit")
```

The trusted test harness controls fixture_access. Both seeded roles begin with read and control rights, subject to their action restrictions. A through_seq cap permits historical reads only. Removing read access also prevents replay of saved responses. Each new command and each receipt replay requires current read and control rights in the writer transaction. Historical cursor fields are invalid on live commands. A successful receipt retains its committed generation, status and cursor even if the head moves later. Use a separate authorized read to refresh the display.

These grants cover an entire fixture trace for run A, including child observations. They do not implement user authentication, per-field redaction or inherited views across runs. A host must derive identity and permissions from its own trusted context and separately protect every read, export and mutation.

The generated trace supports one to seven outer Rounds. With a 76 µs goal it completes at R6. With 68 µs it keeps 69 µs at R7 and records the denied repeat as budget_exhausted. Shorter runs skip the R6 assertion if they never reach it. The resumable adapter starts at the R6.5 sample and stops after the R7 handoff or a terminal R6. It does not execute arbitrary graphs.

## 2 Acceptance map

| Tests in test_recovery.py | Required observation |
|---|---|
| 01–03 | Equality with the original prefix through R7 entry, atomic publication and safe receipt replay |
| 04–07 | Once-only child consumption, seal replay, no gap at a repeat and no phantom extra Round |
| 08–10 | Two competing connections produce one winner, superseded lease rejected, backoff and retry limits survive restart |
| 11–14 | Expiry, authorization fixture, preserved after gate, cancellation and definite output failure |
| 15–16 | Immutable partial result and explicit success at the final limit |
| 17–18 | Separate provider store retains the write after a lost acknowledgement. Unprovable results block |
| 19–22 | Deduplicated early delivery, wrong scope, deadline ties in both orders and fixed deadline |
| 23–24 | Process exit during resume leaves a usable gate. Cancel with ambiguous write blocks |
| 25–28 | Non-mutating recovery decisions, timing, reconciliation dispatch and competing resume commands |

### Additional boundary checks

The 14 tests in test_regression17.py cover early exit, denied repeat, malformed selections, exact event coordinates, attempt scope, causal order, immutable rows, transaction ownership, invalid worker tokens, receipt replay, virtual time, inconsistent heads, provider references and delivery deadlines.

The 15 tests in test_regression18.py exercise historical insertions, invocation ancestry, resume replay, consumption boundaries, clock ordering, wait decisions and Join evidence. The seed cut and command receipts close the latest committed sequence in each resumable store. The synthetic trace builder separately enforces write order. Only trusted fixture code should own database write access.

The 19 tests in test_regression19.py cover fixed cuts, child lifetimes, legal call arguments, sealed return scope, adjacent feedback, current grants, immutable receipt cursors, stop and resume races, virtual deadlines and startup recovery. The SQL models this fixture's direct call and return adapters. It permits local reads within a Round, invariant inputs from outside a Round and explicit carry from the previous Round of the same Loop.

The 33 tests in test_regression20.py cover caller settlement through intermediate helpers, exact child consumption, attempt start and outcome identity, active work ownership, registration boundaries, delivery encoding, receipt shape, clock limits and rollback. The full suite contains 126 tests. Recreate the test database to apply the added constraints.

Each live continuation must match its pinned fixture plan, work ID, operation, Round and allowed state. The nested example pairs each child step with its suspended caller. A held fork arm needs a release event. Wait and effect jobs must agree with their registration records. Recovery and fresh commands reject inconsistent state. An exact authorized replay still returns its original receipt. A provider confirmation contains exactly the five fields returned by lookup().

If a proposed bind, timeout or retry cannot reserve enough virtual time, recovery reports `clock_exhausted:<work ID>`. The fixture leaves the job unchanged. An authorized caller can cancel at the same tick. No timestamp wraps around.

Initialization builds a new store privately, closes it and publishes it with a same-filesystem hard link. Run the samples on a local filesystem supporting hard links and SQLite WAL. A failed initialization leaves the destination free for retry. Reopening a missing path fails without creating an empty file. An abrupt process exit may leave a private staging directory for cleanup.

During a pause the debugger supplies the matching token. During backoff only a host may claim the next attempt, without a token. An old request replay returns its saved response without starting another attempt. For a Join, Q3 on join.arms shows both named inputs. A false Boolean still records a completed arm. Arrival order cannot reorder the output list.

The local adapter stores the most recent accepted command tick in rt_head.last_tick. New commands and recovery advice must respect both this tick and the latest accepted inbox timestamp. An exact replay still retrieves its original receipt before checking sequence or time. Deliveries use the same virtual clock and retain their original acceptance timestamp. These checks apply to freshly seeded reference databases. Recreate the fixture for this edition. Keep older stores read-only for historical review. The independent M0 application migrations are unchanged.

## 3 Integration boundary

The SQL enforces key uniqueness, selected immutability constraints, cross-record references, sequence-linked round closure and typed storage. The sample adapter interprets a fixed, known graph. Its single-run constants, local token strings, deterministic virtual clock and fixture roles must stay in test code. Live identity, policy, source validation, accounting, durable distributed queues, actual provider idempotency and production-grade credential handling remain host responsibilities.

The tests cover process termination and competing local connections. They do not prove power-loss durability, multi-host failover, arbitrary graph execution, live provider semantics, access revocation during real I/O or a full parallel Join scheduler. The parallel fixture covers two arms in a single root using the shared receipt transaction. Multi-level concurrent groups and distributed scheduling still require host tests. Before integration, run the [integration suite](../acceptance/Integration.md), including real parallel abort and Join races, stale provider responses, outbox redelivery, permission changes, storage corruption and budget reconciliation.

## 4 Implementation order

1. Migrate new runs to the durable authority and receipt protocol. Keep old traces read-only unless an independently verified scheduler checkpoint exists.
2. Integrate all node, call, seal, return and Loop transitions into the existing scheduler. Test T08 and T09 under competing writers first.
3. Attach current policy and budgets, scoped pause gates, real inbox admission, external intent reconciliation and terminal fencing.
4. Drive the existing single-canvas inspector from the authorized commit cut. Expose the awaiting child, current attempt, held successor, recovery reason and first safe action without allowing the inspector to mutate execution.
