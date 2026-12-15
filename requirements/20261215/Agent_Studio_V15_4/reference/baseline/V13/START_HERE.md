# Agent Systems engineering handoff

Read [the implementation assignment](../START_AGENT.md) for verification, project location and evidence requirements.

The guide edition is V13.7. The product contract is V13.0. New graphs use schema 4 and M0 applies 001 then 002 on a fresh database. These versions track separate artifacts.

1. Read [Greenfield](Greenfield.md). From this directory, run `python3 tools/check_greenfield.py` with Python 3.12. It creates disposable stores. For a lasting project, use the first-boot procedure in section 2.
2. Read [Product requirements](Product_Requirements.md), the [binding and runtime rules](contracts/Shared.md), [conversion](contracts/Conversion.md), [execution](contracts/Execution.md) and [workbench](contracts/Workbench.md).
3. Implement in the order in [Build_Order.json](Build_Order.json). Keep one engine across all workflow templates. The [Studio illustration](../pages/Studio.html) has its own browser-local data. Its snapshots are unsuitable as native graph input.
4. Use the [acceptance plan](acceptance/Plan.md), [readiness checks](Parallel_Delivery.md) and [results](REPORT.md). Only M0 and isolated demonstration logic have executable evidence here. Later product acceptance remains open.

Start at [the interactive guide](../index.html) to read or teach the examples. The separate [coverage index](../Coverage.csv) maps IDs to local files. Every path in the machine-readable plan is relative to this directory.

Historical case tags M1 and M2 in source fixtures refer to Pilot-42 and extended integration, due at build stages M5 and M6. They are separate from implementation stages M1 and M2.
