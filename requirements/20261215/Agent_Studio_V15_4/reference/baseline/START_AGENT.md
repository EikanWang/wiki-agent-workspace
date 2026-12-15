# Agent Systems · implementation assignment

**Reader edition V13.7 · Product contract V13.0 · 14 December 2026**

## Start here

Implement the visual programming environment for Agent Systems in a new application repository. Keep the complete extracted handoff available as a read-only reference. Read [the engineering entry point](V13/START_HERE.md), [first boot and authority](V13/Greenfield.md) and [the ordered stage list](V13/Build_Order.json). Execute M0 through M6 in order, rerunning earlier gates. Continue through the stages within the authorized environment. If blocked, record the exact failing command, observable result and remaining scope. Never mark a stage complete solely because an illustration or reference test passes.

### Reproduce the handoff

From the extracted ZIP root, use a disposable local copy, CPython 3.12 with SQLite 3.37 or newer and Node.js 20 or newer on PATH. These tools need no package installation. Use the [check guide](checks/README.md) for troubleshooting.

```sh
python3 -B checks/verify_handoff.py
```

On Windows use `py -3.12 -B checks/verify_handoff.py`. Add `--json` for a machine-readable result. A successful exit confirms this distribution and its local examples. Product evidence starts empty.

### Create the application once

Use an absent target or an empty directory. This example creates a sibling of the extracted folder. Keep unrelated work intact. From the ZIP root run the following on a POSIX shell.

```sh
unset STUDIO_DB
cd V13
python3 bootstrap.py ../../agent-app
cd ../../agent-app
git init
python3 manage.py doctor
python3 manage.py init
python3 manage.py status
python3 -m unittest discover -s tests -v
python3 manage.py enqueue --key first --value 7
python3 manage.py serve --port 8765
```

Record the run ID. In another terminal in the application directory, with the same database selection, use `python3 manage.py read RUN_ID` with the actual ID. Require output 8 and two events. Stop and restart the service, read the same ID, then retry that key with value 7. Verify that no second job or result appears. Follow Greenfield section 2 for PowerShell, optional worker mode and recovery. For an existing generated project, resume there after confirming its repository and database. Do not bootstrap over it.

## What the application must do

- Keep authoring, run control and inspection on one canvas with an inspector and history. Show explicit Data Nodes, typed multi-input and multi-output bindings, decisions, parallel joins, bounded Loops, independent retries and approvals. Use modal dialogs only when the normal panels cannot fit the task.
- Offer one invocation interface for Single and Workflow Agents. Convert without losing configuration. Preserve the original leaf at step one. Enter the Workflow Editor with Add Node ready. Allow existing, new and nested Agents. Pin revisions, validate references and reject cycles before dispatch.
- Enforce scope on every invocation. Keep Skill packages and authorized data separate. Record source review for each required claim and route evidence defects back to research. Re-run dependent reviews on revised evidence. Re-measure the kernel bottleneck after each accepted change.
- Persist run, invocation, Loop, Round, operation, attempt, port versions and control decisions. Recover the same committed history across interruption. Demonstrate a breakpoint, an assertion failure, a fork, per-Round comparisons and a return through a nested caller. Keep the original run immutable.

## Deliver and prove each increment

Use [the acceptance plan](V13/acceptance/Plan.md) to choose required scope. [Execution_Matrix.csv](V13/acceptance/Execution_Matrix.csv) links 266 exercises and six joint gates to their procedures and sources. Read the full referenced section, including its setup, exception and capability rules. The explanatory pages are useful for reproducing examples. Authority follows Greenfield section 1. The stage list assigns work, and a scope label alone cannot approve a release.

For each stage, deliver code, migration and recovery steps, exact launch and test commands, changed paths, evidence paths and a concise list of unverified claims. Record the candidate revision, fixture, environment, run and relevant operation IDs, expected and observed results, verdict and redacted artifacts. Keep the original matrix unchanged. Maintain results in the application repository. For Pilot-42 use the supplied evidence templates, two independent stores and all six joint checks. Preserve later integration and optional capability gates.

The M0 diagnostic, local Studio, scripted examples and SQLite reference are separate test aids. The production editor, engine, adapters and M1–M6 integrations remain implementation work. See [the review report](V13/REPORT.md) for the checks behind this edition.
